//! Which sequences go into a tree with a pasted one: a set small enough to build a tree from, and what each of them stands for.
//!
//! A tree builder can take a few hundred sequences, and a common species has far more matches than that. So a choice is made here, by a
//! rule that is the same each time: specimens and public samples share the places, and within each the matches are taken in turn from
//! every distance, so that the tree also holds the relatives and not only the closest variants.
//!
//! A specimen's record can hold both ITS1 and ITS2, and then stands in the tree with the two joined. A public read holds one of them.

use super::questions::fold;
use super::*;
use std::collections::BTreeSet;

/// Most sequences in one tree, and how many when nobody says.
pub const MOST_TIPS: usize = 1000;
pub const TIPS: usize = 200;
/// Matches within one step, a share of the bases, count as equally far.
const STEP: f64 = 0.005;
/// Most names, records and places told of one tip.
const MOST_TOLD: usize = 5;
const MOST_RECORDS: usize = 20;

#[derive(Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Debug)]
pub enum Kind {
    Specimens,
    Types,
    Samples,
}

impl Kind {
    pub const ALL: [(&'static str, Kind); 3] = [("specimens", Kind::Specimens), ("types", Kind::Types), ("samples", Kind::Samples)];

    fn name(self) -> &'static str {
        Kind::ALL.iter().find(|k| k.1 == self).expect("every kind has a name").0
    }
}

/// What the tree is to hold.
pub struct Wish {
    pub difference: f64,
    /// ITS1, ITS2 or both. Empty: the one with more sequences for the tree.
    pub regions: Vec<usize>,
    pub kinds: Vec<Kind>,
    /// Also MycoMap records that are not validated, or are flagged.
    pub unvalidated: bool,
    pub likely_errors: bool,
    /// Whether to look among what is likely not a fungus. None: as the server's settings say.
    pub non_fungi: Option<bool>,
    /// Only sequences cut at both boundaries.
    pub complete: bool,
    pub min_samples: usize,
    pub min_studies: usize,
    /// Only samples, and for country and state also specimens, from there. By the names in SAMPLE_FIELDS, and "study".
    pub only: Vec<(String, String)>,
    pub most: usize,
    /// The closest ones only, instead of some from every distance.
    pub closest: bool,
}

/// One sequence near the pasted one.
struct Candidate {
    region: usize,
    id: [u8; 32],
    bases: String,
    edits: usize,
    vouchers: Vec<usize>,
    sample: Option<usize>,
    counts: Counts,
}

#[derive(Default, Clone)]
pub(super) struct Counts {
    pub(super) samples: usize,
    pub(super) studies: usize,
    pub(super) reads: i64,
}

/// Whether enough public samples and studies have it.
fn enough(c: &Counts, wish: &Wish) -> bool {
    c.samples >= wish.min_samples.max(1) && c.studies >= wish.min_studies
}

/// Fewest sequences worth a thread of their own.
const AT_ONCE: usize = 2_000;

struct Tip {
    /// Places in the list of candidates, one for each region it holds.
    parts: Vec<usize>,
    records: Vec<Value>,
    kinds: BTreeSet<Kind>,
    share: f64,
}

/// The conditions on samples, by the numbers the samples in memory use.
pub(super) struct Only {
    fields: Vec<(Vec<usize>, HashSet<(usize, u32)>)>,
    study: Option<Option<usize>>,
}

impl Only {
    pub(super) fn holds(&self, s: &Sample) -> bool {
        self.study.is_none_or(|n| n == Some(s.study)) && self.fields.iter().all(|(at, values)| at.iter().any(|i| s.fields[*i].is_some_and(|v| values.contains(&(*i, v)))))
    }
}

impl Edition {
    pub(super) fn only(&self, wanted: &[(String, String)]) -> Only {
        let at = |field: &str| SAMPLE_FIELDS.iter().position(|f| *f == field).expect("it is a field");
        let mut only = Only { fields: Vec::new(), study: None };
        for (field, wanted) in wanted {
            if field == "study" {
                only.study = Some(self.studied.iter().position(|s| s.eq_ignore_ascii_case(wanted)));
                continue;
            }
            // A kind of material can be asked for by its own name or by its group's, as in the list of samples.
            let fields: Vec<usize> = if field == "material" { vec![at("material"), at("material_group")] } else { vec![at(field)] };
            let values = fields.iter().flat_map(|i| self.values[*i].iter().enumerate()
                .filter(|(_, v)| v.as_str().is_some_and(|v| fold(v) == fold(wanted))).map(|(n, _)| (*i, n as u32))).collect();
            only.fields.push((fields, values));
        }
        only
    }

    pub(super) fn count(&self, region: usize, number: usize, only: &Only, narrowed: bool) -> Result<Counts, Refusal> {
        if !narrowed {
            return Ok(self.with(|db| db.prepare_cached("select samples, studies, reads from summary where region = ? and number = ?")?
                .query_row(params![region + 1, number], |r| Ok(Counts { samples: r.get(0)?, studies: r.get(1)?, reads: r.get(2)? })))?);
        }
        let (mut studies, mut counts) = (HashSet::new(), Counts::default());
        for (n, reads) in self.samples_with(region, number)? {
            let s = &self.sampled[n];
            if only.holds(s) {
                counts.samples += 1;
                counts.reads += reads;
                studies.insert(s.group);
            }
        }
        counts.studies = studies.len();
        Ok(counts)
    }

    /// Everything near one region of the pasted sequence. The same bases in both collections are one candidate.
    fn candidates(&self, region: usize, q: &[u8], ends: u8, wish: &Wish) -> Result<Vec<Candidate>, Refusal> {
        // A tree is built from the bases themselves, so every difference counts here.
        let vouchers = self.specimens_near(region, q, ends, wish.difference);
        let wanted = self.wanted(self.leaves(Omit { errors: Some(!wish.likely_errors), others: wish.non_fungi.map(|n| !n), ..Omit::default() }));
        let samples = search_shelves(&self.samples[region], wanted, q, ends, wish.difference, 0).rest;
        let mut at: HashMap<[u8; 32], usize> = HashMap::new();
        let mut list: Vec<Candidate> = Vec::new();
        let found: Vec<(usize, usize, usize)> = vouchers.iter().map(|h| (VOUCHERS, h.id, h.alignment.edits)).chain(samples.into_iter().map(|(edits, id)| (SAMPLES, id, edits))).collect();
        let read = in_parts(&found, AT_ONCE, |part| {
            let mut t = Vec::new();
            part.iter().map(|(collection, number, _)| {
                self.read(region, *collection, *number, &mut t);
                let bases = dna::to_string(&t);
                (identify(&bases), bases)
            }).collect::<Vec<_>>()
        });
        for ((collection, number, edits), (id, bases)) in found.into_iter().zip(read.into_iter().flatten()) {
            let i = *at.entry(id).or_insert_with(|| {
                list.push(Candidate { region, id, bases, edits, vouchers: Vec::new(), sample: None, counts: Counts::default() });
                list.len() - 1
            });
            list[i].edits = list[i].edits.min(edits);
            if collection == VOUCHERS { list[i].vouchers.push(number) } else { list[i].sample.get_or_insert(number); }
        }
        // A specimen's sequence can be on a shelf that wasn't looked at. Its samples are counted all the same.
        for c in list.iter_mut().filter(|c| c.sample.is_none()) {
            c.sample = self.unseen(region, wanted, &c.id)?.first().copied();
        }
        Ok(list)
    }

    fn wanted_record(&self, r: &Value, wish: &Wish) -> Option<Kind> {
        let m = marks(r);
        let kind = if m & TYPE != 0 { Kind::Types } else { Kind::Specimens };
        let trusted = r["source"] != "mycomap" || m & VALIDATED != 0 && r["flags"].as_str().unwrap_or("").is_empty();
        let is = |field: &str, wanted: &str| r[field].as_str().is_some_and(|v| v.eq_ignore_ascii_case(wanted) || field == "country" && country(v) == country(wanted));
        // A specimen has a country and a state. What a sample was taken from, and its study, say nothing about specimens.
        let there = wish.only.iter().all(|(field, wanted)| !["country", "state"].contains(&field.as_str()) || is(field, wanted));
        (wish.kinds.contains(&kind) && (trusted || wish.unvalidated) && there).then_some(kind)
    }

    /// The sequences for a tree with the pasted one, which comes first in "fasta" and is named QUERY there. "regions" says how many fit
    /// for each region that was looked at.
    pub fn for_tree(&self, bases: &str, wish: &mut Wish) -> Result<Value, Refusal> {
        if !wish.regions.is_empty() {
            return self.tree_of(bases, wish);
        }
        let (mut best, mut fits, mut why): (Option<Value>, _, _) = (None, json!({}), None);
        for region in [1, 0].into_iter().chain((ITS..ALL).filter(|r| self.has(*r))) {
            wish.regions = vec![region];
            match self.tree_of(bases, wish) {
                Ok(found) => {
                    fits[REGIONS[region]] = found["fitting"].clone();
                    if best.as_ref().is_none_or(|b| found["fitting"].as_u64() > b["fitting"].as_u64()) {
                        best = Some(found);
                    }
                }
                Err(e) => why = Some(e),
            }
        }
        let mut best = best.ok_or_else(|| why.expect("at least two were tried"))?;
        best["regions"] = fits;
        Ok(best)
    }

    fn tree_of(&self, bases: &str, wish: &Wish) -> Result<Value, Refusal> {
        let s = Self::parse(bases)?;
        let placed = self.placed(&s);
        let turned = dna::reverse_complement(&s);
        // The pieces of the pasted sequence that are compared: (region, bases, open ends, start).
        let mut pieces: Vec<(usize, &[u8], u8, usize)> = Vec::new();
        let mut reversed = placed.reversed;
        let mut candidates = Vec::new();
        if placed.pieces.is_empty() {
            // No boundary was found, so it is one region, whichever has more like it. Joining both would put the same bases in twice.
            let ends = (LEFT_OPEN | RIGHT_OPEN) * (1 + OVERRUNS);
            let tries = wish.regions.iter().flat_map(|r| [(*r, false), (*r, true)]).map(|(r, back)| Ok((r, back, self.candidates(r, if back { &turned } else { &s }, ends, wish)?))).collect::<Result<Vec<_>, Refusal>>()?;
            if let Some((region, back, found)) = tries.into_iter().max_by_key(|t| (t.2.len(), std::cmp::Reverse((t.0, t.1)))) {
                (candidates, reversed) = (found, back);
                pieces.push((region, if back { &turned } else { &s }, ends, 0));
            }
        } else {
            let s = if placed.reversed { &turned } else { &s };
            for p in &placed.pieces {
                let region = number_of(p);
                if wish.regions.contains(&region) {
                    pieces.push((region, &s[p.start..p.end], open_ends(p.left, p.right), p.start));
                }
            }
            for (region, q, ends, _) in &pieces {
                candidates.extend(self.candidates(*region, q, *ends, wish)?);
            }
        }
        if pieces.is_empty() {
            return Err(Refusal::Bad("the sequence does not hold the region asked for".into()));
        }
        let near = candidates.len();
        let length = |region: usize| pieces.iter().find(|p| p.0 == region).map_or(1, |p| p.1.len());

        // What the public samples and the specimens' records say about each.
        let only = self.only(&wish.only);
        let mut out = json!({"likely_errors": 0, "incomplete": 0});
        let mut ties: BTreeMap<String, (Value, Kind, Vec<usize>)> = BTreeMap::new();
        let public = wish.kinds.contains(&Kind::Samples);
        // A common species has hundreds of thousands, so they are looked up on all cores.
        let known = in_parts(&candidates, AT_ONCE, |part| {
            part.iter().map(|c| {
                if wish.complete && !self.is_complete(c)? {
                    return Ok(None);
                }
                let counts = c.sample.map(|n| self.count(c.region, n, &only, !wish.only.is_empty())).transpose()?.unwrap_or_default();
                let is_error = public && !wish.likely_errors && enough(&counts, wish) && self.flagged(c.region, c.sample)? == true && self.is_complete(c)?;
                Ok(Some((counts, is_error)))
            }).collect::<Result<Vec<_>, Refusal>>()
        }).into_iter().collect::<Result<Vec<_>, _>>()?.concat();
        let mut skipped = vec![false; candidates.len()];
        let mut is_error = vec![false; candidates.len()];
        for (i, (c, known)) in candidates.iter_mut().zip(known).enumerate() {
            let Some((counts, error)) = known else {
                out["incomplete"] = (out["incomplete"].as_i64().unwrap_or(0) + 1).into();
                skipped[i] = true;
                continue;
            };
            (c.counts, is_error[i]) = (counts, error);
            for number in c.vouchers.clone() {
                for r in self.with(|db| records_of(db, c.region, number))? {
                    if let Some(kind) = self.wanted_record(&r, wish) {
                        let id = r["id"].as_str().unwrap_or("").to_owned();
                        let parts = &mut ties.entry(id).or_insert((r, kind, Vec::new())).2;
                        if !parts.contains(&i) { parts.push(i) }
                    }
                }
            }
        }

        // Records with the same sequences are one tip.
        let mut by_parts: BTreeMap<Vec<usize>, Tip> = BTreeMap::new();
        let mut on_specimens = HashSet::new();
        for (record, kind, mut parts) in ties.into_values() {
            // A record can be there with several sequences of one region. The closest one stands for it.
            parts.sort_by_key(|i| (candidates[*i].region, candidates[*i].edits, candidates[*i].id));
            parts.dedup_by_key(|i| candidates[*i].region);
            on_specimens.extend(parts.iter().copied());
            let tip = by_parts.entry(parts.clone()).or_insert_with(|| Tip { parts, records: Vec::new(), kinds: BTreeSet::new(), share: 0.0 });
            tip.records.push(record);
            tip.kinds.insert(kind);
        }
        let in_samples: Vec<bool> = candidates.iter().enumerate().map(|(i, c)| public && !skipped[i] && enough(&c.counts, wish)).collect();
        for t in by_parts.values_mut().filter(|t| t.parts.iter().any(|i| in_samples[*i])) {
            t.kinds.insert(Kind::Samples);
        }
        for i in (0..candidates.len()).filter(|i| in_samples[*i] && !on_specimens.contains(i)) {
            if is_error[i] {
                out["likely_errors"] = (out["likely_errors"].as_i64().unwrap_or(0) + 1).into();
                continue;
            }
            by_parts.insert(vec![i], Tip { parts: vec![i], records: Vec::new(), kinds: BTreeSet::from([Kind::Samples]), share: 0.0 });
        }
        let mut tips: Vec<Tip> = by_parts.into_values().collect();
        for t in &mut tips {
            t.share = t.parts.iter().map(|i| candidates[*i].edits).sum::<usize>() as f64 / t.parts.iter().map(|i| length(candidates[*i].region)).sum::<usize>() as f64;
        }
        let fitting = tips.len();
        let chosen = choose(tips, &candidates, wish);
        if !wish.likely_errors && self.shelf(LIKELY_ERRORS).is_some() {
            out["likely_errors"] = Value::Null; // they weren't looked for
        }
        out["over_limit"] = (fitting - chosen.len()).into();

        let query: String = pieces.iter().map(|p| dna::to_string(p.1)).collect();
        let mut fasta = format!(">QUERY\n{query}\n");
        let mut list = Vec::new();
        for t in &chosen {
            let row = self.tip(t, &candidates, public)?;
            fasta += &format!(">{}\n{}\n", row["label"].as_str().unwrap_or(""), row["bases"].as_str().unwrap_or(""));
            list.push(row);
        }
        Ok(json!({"edition": self.name(), "license": "CC BY 4.0", "difference": wish.difference,
            "query": {"label": "QUERY", "bases": query, "reversed": reversed, "regions": pieces.iter().map(|p| json!({"region": REGIONS[p.0], "start": p.3, "end": p.3 + p.1.len()})).collect::<Vec<_>>()},
            "regions": pieces.iter().map(|p| (REGIONS[p.0].to_owned(), fitting.into())).collect::<Map<String, Value>>(), "near": near, "fitting": fitting, "left_out": out, "sequences": list, "fasta": fasta}))
    }

    fn is_complete(&self, c: &Candidate) -> Result<bool, Refusal> {
        Ok(self.with(|db| db.prepare_cached("select 1 from sequence where id = ? and region = ? and open_ends = 0")?.exists(params![&c.id[..], c.region + 1]))?)
    }

    fn tip(&self, t: &Tip, candidates: &[Candidate], public: bool) -> Result<Value, Refusal> {
        let trusted = |r: &&Value| r["flags"].as_str().unwrap_or("").is_empty();
        let specimen = |r: &Value| specimen_of(r).to_owned();
        let common = |of: &dyn Fn(&Value) -> Option<String>| {
            let mut found: BTreeMap<String, HashSet<String>> = BTreeMap::new();
            for r in t.records.iter().filter(trusted) {
                if let Some(x) = of(r) { found.entry(x).or_default().insert(specimen(r)); }
            }
            let mut list: Vec<(String, usize)> = found.into_iter().map(|(x, s)| (x, s.len())).collect();
            list.sort_by_key(|x| std::cmp::Reverse(x.1));
            list
        };
        let names = common(&|r| r["name"].as_str().filter(|n| !n.is_empty()).map(str::to_owned));
        let mut parts = Vec::new();
        for i in &t.parts {
            let c = &candidates[*i];
            let mut part = json!({"region": REGIONS[c.region], "id": hex(&c.id), "differences": c.edits, "length": c.bases.len(), "complete": self.is_complete(c)?,
                "samples": 0, "studies": 0, "reads": 0, "negative_controls": 0, "likely_error": null, "places": [], "materials": []});
            if let Some(n) = c.sample.filter(|_| public) {
                let mut sum = Tally::new(self);
                // The places are of all its samples, also when only some of them were asked for.
                self.samples_with(c.region, n)?.iter().for_each(|(n, _)| sum.add(&self.sampled[*n]));
                (part["samples"], part["studies"], part["reads"]) = (c.counts.samples.into(), c.counts.studies.into(), c.counts.reads.into());
                part["negative_controls"] = self.with(|db| db.prepare_cached("select negatives from summary where region = ? and number = ?")?.query_row(params![c.region + 1, n], |r| r.get::<_, i64>(0)))?.into();
                part["likely_error"] = if part["complete"] == true { self.flagged(c.region, Some(n))? } else { Value::Null };
                part["places"] = most_first(&sum.places).into_iter().take(MOST_TOLD).map(|(p, n)| json!([self.places[p].0, self.places[p].1, n])).collect();
                part["materials"] = most_first(&sum.materials).iter().take(MOST_TOLD).map(|(m, n)| json!([self.materials[*m], n])).collect();
            }
            parts.push(part);
        }
        // The first word is the key. A tree file keeps it whatever a tree builder does with the rest.
        let key = t.parts.iter().map(|i| format!("DM{}", hex(&candidates[*i].id[..6]))).collect::<Vec<_>>().join("-");
        let regions = if t.parts.len() == 2 { "both" } else { REGIONS[candidates[t.parts[0]].region] };
        let kind = if t.kinds.contains(&Kind::Types) { " type" } else { "" };
        let label = clean(&format!("{key} {}{kind}", names.first().map_or(if t.records.is_empty() { "public samples" } else { "unnamed specimen" }, |n| n.0.as_str())));
        Ok(json!({"label": label, "region": regions, "bases": t.parts.iter().map(|i| candidates[*i].bases.as_str()).collect::<String>(),
            "differences": t.parts.iter().map(|i| candidates[*i].edits).sum::<usize>(), "kinds": t.kinds.iter().map(|k| k.name()).collect::<Vec<_>>(),
            "names": names.iter().take(MOST_TOLD).collect::<Vec<_>>(), "specimens": t.records.iter().filter(trusted).map(&specimen).collect::<HashSet<_>>().len(),
            "specimen_places": common(&|r| Some(place_of(r)).filter(|p| !p.is_empty())).iter().take(MOST_TOLD).collect::<Vec<_>>(),
            "records": t.records.iter().take(MOST_RECORDS).map(brief).collect::<Vec<_>>(), "record_count": t.records.len(), "parts": parts,
            "url": format!("https://datamine.mycomap.org/sequences/{}", hex(&candidates[t.parts[0]].id))}))
    }
}

/// Samples say "USA" where MycoMap's records say "US".
pub(super) fn country(name: &str) -> String {
    match name.to_ascii_lowercase().as_str() {
        "us" | "usa" | "united states" => "us".into(),
        "ca" | "canada" => "ca".into(),
        "mx" | "mexico" => "mx".into(),
        other => other.to_owned(),
    }
}

/// Without the characters that tree files use.
fn clean(label: &str) -> String {
    let text: String = label.chars().map(|c| if "()[]{}'\":;,_|\\/<>".contains(c) || c.is_control() { ' ' } else { c }).collect();
    text.split_whitespace().collect::<Vec<_>>().join(" ").chars().take(100).collect()
}

/// At most `wish.most` tips, the closest first. Specimens and public samples get half the places each, and what one doesn't need goes to the other.
fn choose(tips: Vec<Tip>, candidates: &[Candidate], wish: &Wish) -> Vec<Tip> {
    let weight = |t: &Tip| {
        let public = t.parts.iter().map(|i| &candidates[*i].counts).map(|c| (c.studies, c.samples)).max().unwrap_or_default();
        (t.kinds.contains(&Kind::Types), t.parts.len(), t.records.len(), public)
    };
    let ids = |t: &Tip| t.parts.iter().map(|i| candidates[*i].id).collect::<Vec<_>>();
    let (specimens, public): (Vec<Tip>, Vec<Tip>) = tips.into_iter().partition(|t| !t.records.is_empty());
    let half = wish.most / 2;
    let room = [wish.most - half.min(public.len()), wish.most - (wish.most - half).min(specimens.len())];
    let mut chosen: Vec<Tip> = Vec::new();
    for (mut group, room) in [specimens, public].into_iter().zip(room) {
        let step = |t: &Tip| if wish.closest { 0 } else { (t.share / STEP) as usize };
        if wish.closest {
            group.sort_by(|a, b| a.share.total_cmp(&b.share).then_with(|| weight(b).cmp(&weight(a))).then_with(|| ids(a).cmp(&ids(b))));
        } else {
            group.sort_by(|a, b| step(a).cmp(&step(b)).then_with(|| weight(b).cmp(&weight(a))).then_with(|| ids(a).cmp(&ids(b))));
            // Its turn: the best of every distance first, then the second best of every distance, and so on.
            let mut seen: HashMap<usize, usize> = HashMap::new();
            let mut turns: Vec<(usize, usize, Tip)> = group.into_iter().map(|t| {
                let turn = seen.entry(step(&t)).or_default();
                *turn += 1;
                (*turn, step(&t), t)
            }).collect();
            turns.sort_by_key(|t| (t.0, t.1));
            group = turns.into_iter().map(|t| t.2).collect();
        }
        chosen.extend(group.into_iter().take(room));
    }
    chosen.sort_by(|a, b| a.share.total_cmp(&b.share).then_with(|| weight(b).cmp(&weight(a))).then_with(|| ids(a).cmp(&ids(b))));
    chosen
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_label_has_nothing_a_tree_file_reads_as_its_own() {
        assert_eq!(clean("DMa1-DMb2 Cortinarius sp. 'IN48' (x;y):1"), "DMa1-DMb2 Cortinarius sp. IN48 x y 1");
    }

    fn wish(most: usize, closest: bool) -> Wish {
        Wish { difference: 0.05, regions: vec![0, 1], kinds: vec![], unvalidated: false, likely_errors: false, non_fungi: None, complete: false, min_samples: 1, min_studies: 1, only: vec![], most, closest }
    }

    #[test]
    fn every_distance_and_both_kinds_get_places() {
        let candidates: Vec<Candidate> = (0..90).map(|i| Candidate { region: 1, id: [i as u8; 32], bases: String::new(), edits: i / 30, vouchers: vec![], sample: None, counts: Counts { samples: i, studies: i, reads: 1 } }).collect();
        let tips = |specimens: usize| (0..90).map(|i| Tip { parts: vec![i], records: if i % 30 < specimens { vec![json!({})] } else { vec![] }, kinds: BTreeSet::new(), share: candidates[i].edits as f64 / 100.0 }).collect::<Vec<_>>();
        let count = |chosen: &[Tip], edits: usize| chosen.iter().filter(|t| candidates[t.parts[0]].edits == edits).count();
        let spread = choose(tips(15), &candidates, &wish(12, false));
        assert_eq!([0, 1, 2].map(|e| count(&spread, e)), [4, 4, 4]);
        assert_eq!(spread.iter().filter(|t| t.records.is_empty()).count(), 6);
        assert!(spread.iter().any(|t| t.parts == [29]), "among equals, the most widespread is taken");
        assert_eq!(count(&choose(tips(15), &candidates, &wish(12, true)), 0), 12);
        let few = choose(tips(1), &candidates, &wish(12, false));
        assert_eq!((few.len(), few.iter().filter(|t| t.records.is_empty()).count()), (12, 9), "places that specimens don't need go to public samples");
        assert_eq!(choose(tips(1), &candidates, &wish(500, false)).len(), 90);
    }
}
