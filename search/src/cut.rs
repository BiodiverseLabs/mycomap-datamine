//! Finds the ITS1 and ITS2 pieces of a pasted sequence with the same flank list that cuts the reads.
//! A port of sequences/boundaries.py: the two must give the same cuts, or exact matches are lost.

use crate::dna::{reverse_complement, word};
use std::collections::{BTreeMap, HashMap, HashSet};

const K: usize = 16;
const ORDER: [&str; 4] = ["ssu_end", "s58_start", "s58_end", "lsu_start"];
const S58_LENGTH: (i64, i64) = (130, 230); // mostly 158, and 199 to 208 in chanterelles
const MIN_REGION: usize = 40;
const REPEAT_GAP: i64 = 50;

type Hits = HashMap<u32, Vec<(usize, i64, i64)>>;

pub struct Flanks {
    known: Hits,
    /// Known flanks by their first and by their last 8 bases: a flank one base away still shares one of the halves.
    halves: [Vec<Vec<u32>>; 2],
    anchors: Hits,
    /// Flanks learned later (rows with a date in the "added" column), the earliest first. They only fill in boundaries that the others leave missing.
    /// With a + after the date they are tried on pieces with an open edge too, and may cut those shorter.
    added: Vec<(Hits, bool)>,
    /// Pieces from inside SSU, 5.8S and LSU, compared letter by letter: some hold an N, which must meet an N.
    genes: [HashSet<Vec<u8>>; 3],
}

#[derive(Clone, Copy, PartialEq, Eq, Debug)]
pub enum Edge {
    Closed,
    Open,
    Missed,
}

#[derive(Clone, PartialEq, Debug)]
pub struct Piece {
    pub region: &'static str,
    pub start: usize,
    pub end: usize,
    pub left: Edge,
    pub right: Edge,
}

pub struct Placement {
    pub status: &'static str,
    pub reversed: bool,
    pub pieces: Vec<Piece>,
}

type Cuts = [Option<i64>; 4];

const NO_CUTS: Cuts = [None; 4];

struct Scan {
    cuts: Cuts,
    known: bool,    // an exact flank is present
    repeated: bool, // the same one turns up again further on, as in two ITS copies joined end to end
}

fn ends_gene(boundary: usize) -> bool {
    boundary == 0 || boundary == 2
}

impl Flanks {
    /// Reads the tab-separated flank list: boundary, flank, reach, shift, support, and in newer lists the date a row was added.
    pub fn parse(text: &str) -> Result<Flanks, String> {
        let mut lines = text.lines();
        let header: Vec<&str> = lines.next().ok_or("empty flank list")?.split('\t').collect();
        let column = |name: &str| header.iter().position(|h| *h == name).ok_or(format!("flank list has no column {name}"));
        let (b, f, r, s, n) = (column("boundary")?, column("flank")?, column("reach")?, column("shift")?, column("support")?);
        let later = column("added").ok();
        let mut out = Flanks { known: Hits::new(), halves: [vec![Vec::new(); 1 << 16], vec![Vec::new(); 1 << 16]], anchors: Hits::new(), added: Vec::new(), genes: Default::default() };
        let mut added: BTreeMap<String, Hits> = BTreeMap::new();
        for line in lines {
            let v: Vec<&str> = line.split('\t').collect();
            let flank = crate::dna::parse(v[f].as_bytes()).ok().filter(|x| x.len() == K).ok_or_else(|| format!("bad flank {}", v[f]))?;
            if let Some(boundary) = ORDER.iter().position(|x| *x == v[b]) {
                let number = |i: usize| v[i].parse::<i64>().map_err(|e| format!("{}: {e}", v[i]));
                let reach = number(r)?;
                let shift = number(s)? + if ends_gene(boundary) { reach } else { -reach };
                let table = if reach != 0 {
                    &mut out.anchors
                } else if let Some(date) = later.and_then(|i| v.get(i)).filter(|date| !date.is_empty()) {
                    added.entry((*date).to_owned()).or_default()
                } else {
                    &mut out.known
                };
                table.entry(word(&flank).ok_or_else(|| format!("boundary flank {} holds an ambiguity code", v[f]))?).or_default().push((boundary, shift, number(n)?));
            } else if let Some(gene) = ["SSU", "5.8S", "LSU"].iter().position(|x| *x == v[b]) {
                out.genes[gene].insert(flank);
            }
        }
        out.added = added.into_iter().map(|(date, hits)| (hits, date.ends_with('+'))).collect();
        for &flank in out.known.keys() {
            out.halves[0][flank as usize >> 16].push(flank);
            out.halves[1][flank as usize & 0xFFFF].push(flank);
        }
        Ok(out)
    }

    /// again: leave out ends of 5.8S just before its start, where ITS1 happens to end like 5.8S, as in Leotia.
    fn scan(&self, s: &[u8], again: bool) -> Scan {
        let start = if again { self.scan(s, false).cuts[1] } else { None };
        let mut best: [Option<(i64, i64, i64)>; 4] = [None; 4];
        let mut seen: [Option<(i64, i64)>; 4] = [None; 4]; // first and last cut from an exact flank
        let mut offer = |hits: &[(usize, i64, i64)], rank: i64, i: usize| {
            for &(boundary, shift, support) in hits {
                let cut = i as i64 + if ends_gene(boundary) { K as i64 } else { 0 } + shift;
                if boundary == 2 && start.is_some_and(|start| (start - REPEAT_GAP..start).contains(&cut)) {
                    continue;
                }
                if rank == 2 {
                    seen[boundary] = Some(seen[boundary].map_or((cut, cut), |(a, b)| (a.min(cut), b.max(cut))));
                }
                if (0..=s.len() as i64).contains(&cut) {
                    best[boundary] = best[boundary].max(Some((rank, support, -cut)));
                }
            }
        };
        for i in 0..(s.len() + 1).saturating_sub(K) {
            let Some(w) = word(&s[i..i + K]) else { continue };
            if let Some(hits) = self.anchors.get(&w) {
                offer(hits, 0, i);
            }
            if let Some(hits) = self.known.get(&w) {
                offer(hits, 2, i);
                continue;
            }
            for &flank in self.halves[0][w as usize >> 16].iter().chain(&self.halves[1][w as usize & 0xFFFF]) {
                let changed = w ^ flank;
                if ((changed | changed >> 1) & 0x5555_5555).count_ones() == 1 {
                    offer(&self.known[&flank], 1, i);
                }
            }
        }
        let found = seen.iter().flatten();
        Scan { cuts: best.map(|b| b.map(|x| -x.2)), known: found.clone().count() > 0, repeated: found.clone().any(|(a, b)| b - a > REPEAT_GAP) }
    }

    fn holds_gene(&self, piece: &[u8], gene: usize) -> bool {
        piece.windows(K).any(|w| self.genes[gene].contains(w))
    }

    fn pieces(&self, s: &[u8], cuts: &Cuts) -> Vec<Piece> {
        use Edge::*;
        let n = s.len();
        let [a, b, c, d] = cuts.map(|x| x.map(|x| x as usize));
        let mut out = Vec::new();
        let mut add = |region: &'static str, start: usize, end: usize, mut left: Edge, mut right: Edge| {
            if end < start + MIN_REGION {
                return;
            }
            let (before, after) = if region == "ITS1" { (0, 1) } else { (1, 2) };
            if self.holds_gene(&s[start..end], before) {
                left = Missed;
            }
            if self.holds_gene(&s[start..end], after) {
                right = Missed;
            }
            out.push(Piece { region, start, end, left, right });
        };
        match (a, b) {
            (Some(a), Some(b)) => add("ITS1", a, b, Closed, Closed),
            (None, Some(b)) => add("ITS1", 0, b, Open, Closed),
            (Some(a), None) => match c.or(d) {
                None => add("ITS1", a, n, Closed, Open),
                Some(next) => add("ITS1", a, next, Closed, Missed),
            },
            _ => {}
        }
        match (c, d) {
            (Some(c), Some(d)) => add("ITS2", c, d, Closed, Closed),
            (Some(c), None) => add("ITS2", c, n, Closed, Open),
            (None, Some(d)) => match b.or(a) {
                Some(start) => add("ITS2", start, d, Missed, Closed),
                None => add("ITS2", 0, d, Open, Closed),
            },
            _ => {}
        }
        out
    }

    /// The placement without the added flanks, its cuts, and whether they refer to the reverse complement, if that is known.
    fn place_known(&self, s: &[u8], back: &[u8], again: bool) -> (Placement, Cuts, Option<bool>) {
        let nothing = |status, reversed: Option<bool>| (Placement { status, reversed: reversed == Some(true), pieces: Vec::new() }, NO_CUTS, reversed);
        let (forward, backward) = (self.scan(s, again), self.scan(back, again));
        if forward.repeated || backward.repeated || (forward.known && backward.known) {
            return nothing("joined", None);
        }
        let (forward, backward) = (forward.cuts, backward.cuts);
        if count(&forward) == count(&backward) {
            return nothing(if count(&forward) > 0 { "conflict" } else { "unplaced" }, None);
        }
        let reversed = count(&backward) > count(&forward);
        let (cuts, oriented) = if reversed { (backward, back) } else { (forward, s) };
        if !consistent(&cuts) {
            return nothing("conflict", Some(reversed));
        }
        let pieces = self.pieces(oriented, &cuts);
        let status = if pieces.iter().all(whole) { "placed" } else { "incomplete" };
        (Placement { status, reversed, pieces }, cuts, Some(reversed))
    }

    /// The cuts plus the missing boundaries that an added flank shows. None if one is found twice, as in joined copies.
    fn fill(&self, s: &[u8], cuts: &Cuts, table: &Hits) -> Option<Cuts> {
        let mut seen = cuts.map(|c| c.map(|c| (c, c)));
        let mut best: [Option<(i64, i64)>; 4] = [None; 4];
        for (i, w) in s.windows(K).enumerate().filter_map(|(i, w)| Some((i, word(w)?))) {
            for &(boundary, shift, support) in table.get(&w).into_iter().flatten() {
                let cut = i as i64 + if ends_gene(boundary) { K as i64 } else { 0 } + shift;
                let (a, b) = seen[boundary].unwrap_or((cut, cut));
                seen[boundary] = Some((a.min(cut), b.max(cut)));
                if (0..=s.len() as i64).contains(&cut) {
                    best[boundary] = best[boundary].max(Some((support, -cut)));
                }
            }
        }
        if seen.iter().flatten().any(|(a, b)| b - a > REPEAT_GAP) {
            return None;
        }
        Some(std::array::from_fn(|b| cuts[b].or(best[b].map(|x| -x.1))))
    }

    /// Cuts refer to the reverse complement when `reversed` is true.
    pub fn place(&self, s: &[u8]) -> Placement {
        let back = reverse_complement(s);
        let refused = |p: &Placement| ["joined", "conflict"].contains(&p.status);
        let mut first = self.place_known(s, &back, false);
        if refused(&first.0) {
            let second = self.place_known(s, &back, true);
            if !refused(&second.0) {
                first = second;
            }
        }
        let (mut placement, mut cuts, mut reversed) = first;
        for (table, shorten) in &self.added {
            if ["unplaced", "incomplete"].contains(&placement.status) || *shorten && placement.status == "placed" && count(&cuts) < ORDER.len() {
                if let Some(better) = self.place_added([s, &back], table, *shorten, &placement, &cuts, reversed) {
                    (placement, cuts) = better;
                    reversed = Some(placement.reversed);
                }
            }
        }
        placement
    }

    /// A placement with the missing boundaries that the flanks of this table show, if they fit.
    fn place_added(&self, ways: [&[u8]; 2], table: &Hits, shorten: bool, first: &Placement, cuts: &Cuts, reversed: Option<bool>) -> Option<(Placement, Cuts)> {
        let mut filled = Vec::new();
        for (oriented, way) in [(ways[0], false), (ways[1], true)] {
            if reversed.is_some_and(|r| r != way) {
                continue;
            }
            let more = self.fill(oriented, cuts, table)?;
            if count(&more) > count(cuts) && consistent(&more) {
                filled.push((oriented, way, more));
            }
        }
        let [(oriented, reversed, more)] = filled[..] else { return None };
        let pieces = self.pieces(oriented, &more);
        let open = |p: &Piece| p.left == Edge::Open || p.right == Edge::Open;
        if first.pieces.iter().any(|p| whole(p) && !(shorten && open(p)) && !pieces.contains(p)) {
            return None; // a piece that was already counted would change
        }
        let status = if pieces.iter().all(whole) { "placed" } else { "incomplete" };
        Some((Placement { status, reversed, pieces }, more))
    }

    /// A stored piece with one open edge, cut there if the flanks learned after it was stored show the boundary. The piece is as its read was
    /// turned, and nothing else of the read is needed. Gives where the whole region starts and ends in it.
    pub fn close(&self, s: &[u8], region: &str, open_left: bool) -> Option<(usize, usize)> {
        let known = match (region, open_left) {
            ("ITS1", true) => 1,
            ("ITS1", false) => 0,
            ("ITS2", true) => 3,
            ("ITS2", false) => 2,
            _ => return None,
        };
        let mut cuts = NO_CUTS;
        cuts[known] = Some(if open_left { s.len() as i64 } else { 0 });
        let mut placement = Placement { status: "placed", reversed: false, pieces: self.pieces(s, &cuts) };
        for (table, _) in self.added.iter().filter(|a| a.1) {
            if count(&cuts) < ORDER.len() {
                if let Some(better) = self.place_added([s, s], table, true, &placement, &cuts, Some(false)) {
                    (placement, cuts) = better;
                }
            }
        }
        placement.pieces.iter().find(|p| p.region == region && p.left == Edge::Closed && p.right == Edge::Closed).map(|p| (p.start, p.end))
    }
}

fn count(cuts: &Cuts) -> usize {
    cuts.iter().flatten().count()
}

/// Whether a piece is counted: it does not run into a gene.
fn whole(p: &Piece) -> bool {
    p.left != Edge::Missed && p.right != Edge::Missed
}

fn consistent(cuts: &Cuts) -> bool {
    let found: Vec<i64> = cuts.iter().flatten().copied().collect();
    if found.windows(2).any(|w| w[0] > w[1]) {
        return false;
    }
    match (cuts[1], cuts[2]) {
        (Some(start), Some(end)) => (S58_LENGTH.0..=S58_LENGTH.1).contains(&(end - start)),
        _ => true,
    }
}
