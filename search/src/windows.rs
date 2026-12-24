//! Finds the 18S and 28S windows of a pasted sequence with the same flank list that cuts the reads.
//! A port of sequences/windows.py: the two must give the same cuts, or exact matches are lost.

use crate::cut::{Edge, Piece, Placement};
use crate::dna::{reverse_complement, word};
use std::collections::HashMap;

const K: usize = 16;
const MIN_REGION: usize = 40;
const REPEAT_GAP: i64 = 50;
const COUNT: usize = 9;

/// The windows in the order of windows.py, and the window that each lies inside, if any.
pub const WINDOWS: [(&str, Option<&str>); COUNT] = [
    ("18S_V2", None), ("18S_V4", None), ("18S_V5", None), ("18S_V5S", Some("18S_V5")), ("18S_V7V8", None), ("18S_V9", None),
    ("28S_D1", None), ("28S_D2", None), ("28S_AGF", Some("28S_D2")),
];
/// Every start (0) and end (1) along the two genes. V5S ends where V5 does.
const ORDER: [(usize, usize); 2 * COUNT] = [
    (0, 0), (0, 1), (1, 0), (1, 1), (2, 0), (3, 0), (2, 1), (3, 1), (4, 0), (4, 1), (5, 0), (5, 1),
    (6, 0), (6, 1), (7, 0), (8, 0), (8, 1), (7, 1),
];
const D2: usize = 7;
const AGF: usize = 8;

type Cuts = [Option<i64>; 2 * COUNT];

pub struct Windows {
    known: HashMap<u32, Vec<(usize, i64, i64)>>,
    halves: [Vec<Vec<u32>>; 2],
}

struct Scan {
    cuts: Cuts,
    known: bool,
    repeated: bool,
}

fn place_of(window: usize, end: usize) -> usize {
    ORDER.iter().position(|b| *b == (window, end)).expect("every window has both")
}

impl Windows {
    /// Reads the tab-separated list: boundary ("18S_V4 start"), flank, shift, support.
    pub fn parse(text: &str) -> Result<Windows, String> {
        let mut lines = text.lines();
        let header: Vec<&str> = lines.next().ok_or("empty list of windows")?.split('\t').collect();
        let column = |name: &str| header.iter().position(|h| *h == name).ok_or(format!("the list of windows has no column {name}"));
        let (b, f, s, n) = (column("boundary")?, column("flank")?, column("shift")?, column("support")?);
        let mut out = Windows { known: HashMap::new(), halves: [vec![Vec::new(); 1 << 16], vec![Vec::new(); 1 << 16]] };
        for line in lines {
            let v: Vec<&str> = line.split('\t').collect();
            let named = v[b].split_once(' ').and_then(|(w, end)| Some((WINDOWS.iter().position(|x| x.0 == w)?, ["start", "end"].iter().position(|x| *x == end)?)));
            let (window, end) = named.ok_or_else(|| format!("{} is not a boundary known here", v[b]))?;
            let flank = crate::dna::parse(v[f].as_bytes()).ok().filter(|x| x.len() == K).and_then(|x| word(&x)).ok_or_else(|| format!("bad flank {}", v[f]))?;
            let number = |i: usize| v[i].parse::<i64>().map_err(|e| format!("{}: {e}", v[i]));
            out.known.entry(flank).or_default().push((place_of(window, end), number(s)?, number(n)?));
        }
        for &flank in out.known.keys() {
            out.halves[0][flank as usize >> 16].push(flank);
            out.halves[1][flank as usize & 0xFFFF].push(flank);
        }
        Ok(out)
    }

    fn scan(&self, s: &[u8]) -> Scan {
        let mut best: [Option<(i64, i64, i64)>; 2 * COUNT] = [None; 2 * COUNT];
        let mut seen: [Option<(i64, i64)>; 2 * COUNT] = [None; 2 * COUNT]; // first and last cut from an exact flank
        let mut offer = |hits: &[(usize, i64, i64)], rank: i64, i: usize| {
            for &(boundary, shift, support) in hits {
                let cut = i as i64 + shift;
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

    /// Cuts refer to the reverse complement when `reversed` is true.
    pub fn place(&self, s: &[u8]) -> Placement {
        let nothing = |status, reversed| Placement { status, reversed, pieces: Vec::new() };
        let back = reverse_complement(s);
        let (forward, backward) = (self.scan(s), self.scan(&back));
        if forward.repeated || backward.repeated || (forward.known && backward.known) {
            return nothing("joined", false);
        }
        let count = |c: &Cuts| c.iter().flatten().count();
        let (ahead, behind) = (count(&forward.cuts), count(&backward.cuts));
        if ahead == behind {
            return nothing(if ahead > 0 { "conflict" } else { "unplaced" }, false);
        }
        let reversed = behind > ahead;
        let (cuts, length) = (if reversed { backward.cuts } else { forward.cuts }, s.len());
        let found: Vec<i64> = cuts.iter().flatten().copied().collect();
        if found.windows(2).any(|w| w[0] > w[1]) {
            return nothing("conflict", reversed);
        }
        let pieces = pieces(length, &cuts);
        Placement { status: if pieces.is_empty() { "unplaced" } else { "placed" }, reversed, pieces }
    }
}

fn pieces(length: usize, cuts: &Cuts) -> Vec<Piece> {
    let mut out = Vec::new();
    for (window, (name, _)) in WINDOWS.iter().enumerate() {
        let (i, j) = (place_of(window, 0), place_of(window, 1));
        let (start, end) = (cuts[i], cuts[j]);
        if start.is_none() && end.is_none() {
            continue;
        }
        // A boundary found further out means that the missing one is in the read too.
        if start.is_none() && cuts[..i].iter().any(Option::is_some) || end.is_none() && cuts[j + 1..].iter().any(Option::is_some) {
            continue;
        }
        if window == D2 && (start.is_none() || end.is_none()) && (cuts[place_of(AGF, 0)].is_some() || cuts[place_of(AGF, 1)].is_some()) {
            continue;
        }
        let (a, b) = (start.unwrap_or(0) as usize, end.map_or(length, |e| e as usize));
        if b >= a + MIN_REGION {
            let edge = |found: Option<i64>| if found.is_some() { Edge::Closed } else { Edge::Open };
            out.push(Piece { region: name, start: a, end: b, left: edge(start), right: edge(end) });
        }
    }
    out
}
