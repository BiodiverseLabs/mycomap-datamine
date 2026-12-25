//! What each NEON sample holds, for the page /neon: counts by site, plot, soil layer, season and year, and comparisons of two groups of samples.
//!
//! `neon/` of an edition is written by site/edition/neon.py, which says what the files hold.
//!
//! NEON did not take as many samples in each season or layer, at each site or in each year. So a comparison sets samples side by side only where they differ
//! in nothing else that is known (`strata`), counts what each group would hold if the two were alike, and swaps the two labels at random for each visit
//! to a site, to see how many differences as clear as those found would turn up by chance.

use super::{Edition, Failure, Refusal};
use memmap2::Mmap;
use serde_json::{json, Value};
use std::collections::{BTreeMap, BTreeSet, HashMap};
use std::fs::File;
use std::path::Path;

pub const SEASONS: [&str; 4] = ["winter", "spring", "summer", "fall"];
/// The facets of a sample, by their names in the API.
pub const FACETS: [&str; 7] = ["kind", "site", "plot", "layer", "surface", "season", "year"];
const KIND: usize = 0;
const SITE: usize = 1;
const PLOT: usize = 2;
const SEASON: usize = 5;
const YEAR: usize = 6;
/// Which of them can be compared.
pub const COMPARED: [&str; 4] = ["layer", "surface", "season", "year"];
/// What a comparison calls every other value.
pub const OTHERS: &str = "others";

/// Fewer ITS reads than this, and 0.1% of them is less than 5: such samples are left out of comparisons.
pub const LEAST_READS: u64 = 5000;
/// When a difference counts as clear. In tests on all sites (2026-12-25), swapped labels gave under a tenth as many as the real ones did, or about one.
/// Found only in one group: the other would hold this many if they were alike.
pub const ONLY: f64 = 5.0;
/// More often in one group: this many times as often, in this many samples, and leaning the same way at this share of the sites that hold it.
pub const TIMES: f64 = 3.0;
pub const SAMPLES: u32 = 40;
pub const LEANING: f64 = 0.75;
/// Either way, at this many sites.
pub const SITES: u32 = 3;
const SWAPS: usize = 20;

struct Sample {
    /// In the order of FACETS. What a sample doesn't say is empty.
    facets: [String; 7],
    /// Where in a lake or stream its water was taken, which only comparisons look at.
    spot: String,
    reads: u64,
}

struct Thing {
    id: String,
    region: u64,
    names: Vec<String>,
    plain: Vec<String>,
    source: Value,
    identity: Value,
    unsure: u64,
}

/// The names, or the sequences, that each sample holds.
struct Held {
    things: Vec<Thing>,
    starts: Vec<u32>,
    what: Mmap,
    share: Mmap,
}

pub struct Neon {
    sites: Value,
    samples: Vec<Sample>,
    names: Held,
    sequences: Held,
}

#[derive(Clone, Copy, PartialEq)]
pub enum Sort { Samples, Sites, Name }

#[derive(Clone, Copy, PartialEq)]
pub enum Show { All, A, B }

pub struct Asked {
    pub facets: [Option<String>; 7],
    pub sequences: bool,
    /// 0 for any reads, 1 for 0.1% of a sample's, 2 for 1%.
    pub least: u8,
    pub words: Vec<String>,
    pub id: Option<String>,
    /// Only what has a species name, or only what has none.
    pub named: Option<bool>,
    /// The facet compared, the first value, and the second one or OTHERS.
    pub compare: Option<(usize, String, String)>,
    pub show: Show,
    pub sort: Sort,
    pub offset: usize,
    pub limit: usize,
}

/// What one thing amounts to in a comparison.
#[derive(Clone, Copy, Default)]
struct Count {
    a: u32,
    b: u32,
    /// How many of its samples would be in the second group if the groups were alike.
    expected_b: f64,
    sites: u32,
    more_a: u32,
    more_b: u32,
}

impl Count {
    fn all(&self) -> f64 {
        f64::from(self.a + self.b)
    }

    /// 1 if it is clearly more often in the first group, 2 in the second, 0 if neither.
    fn clear(&self) -> u8 {
        let (a, b, eb) = (f64::from(self.a), f64::from(self.b), self.expected_b);
        let ea = self.all() - eb;
        let leaning = f64::from(self.more_a + self.more_b) * LEANING;
        let more = |here: f64, there: f64, expected_here: f64, expected_there: f64, sites: u32| {
            here > 0.0 && self.sites >= SITES && (there == 0.0 && expected_there >= ONLY
                || self.a + self.b >= SAMPLES && here * expected_there >= TIMES * there * expected_here && sites >= SITES && f64::from(sites) >= leaning)
        };
        if more(a, b, ea, eb, self.more_a) { 1 } else if more(b, a, eb, ea, self.more_b) { 2 } else { 0 }
    }
}

fn text(v: &Value) -> Result<String, Failure> {
    Ok(v.as_str().ok_or("not a text")?.to_owned())
}

impl Held {
    fn open(folder: &Path, kind: &str, samples: usize, things: Vec<Thing>) -> Result<Held, Failure> {
        let starts: Vec<u32> = std::fs::read(folder.join(format!("{kind}.at.u32")))?.chunks_exact(4).map(|b| u32::from_le_bytes([b[0], b[1], b[2], b[3]])).collect();
        // SAFETY: the files of an edition never change.
        let map = |name: String| -> Result<Mmap, Failure> { Ok(unsafe { Mmap::map(&File::open(folder.join(name))?)? }) };
        let (what, share) = (map(format!("{kind}.what.u32"))?, map(format!("{kind}.share.u8"))?);
        let rows = starts.last().copied().unwrap_or(0) as usize;
        if starts.len() != samples + 1 || !starts.is_sorted() || what.len() != 4 * rows || share.len() != rows {
            return Err(format!("the columns of the {kind} don't fit together").into());
        }
        let held = Held { things, starts, what, share };
        if (0..rows).any(|i| held.what(i) >= held.things.len()) {
            return Err(format!("the {kind} name something that isn't listed").into());
        }
        Ok(held)
    }

    fn what(&self, i: usize) -> usize {
        u32::from_le_bytes(self.what[4 * i..4 * i + 4].try_into().expect("four bytes")) as usize
    }

    /// What a sample holds, with at least that share of its reads.
    fn of(&self, sample: usize, least: u8) -> impl Iterator<Item = usize> + '_ {
        (self.starts[sample] as usize..self.starts[sample + 1] as usize).filter(move |i| self.share[*i] >= least).map(|i| self.what(i))
    }
}

/// A fixed row of random bits, so that the same question always gets the same answer.
struct Random(u64);

impl Random {
    fn flip(&mut self) -> bool {
        self.0 ^= self.0 << 13;
        self.0 ^= self.0 >> 7;
        self.0 ^= self.0 << 17;
        self.0.wrapping_mul(0x2545_F491_4F6C_DD1D) >> 63 == 1
    }
}

/// Two groups of samples that are alike in everything else.
struct Pair {
    /// Sample, whether it is in the second group, its stratum, its visit and its site. In the order of the sites.
    members: Vec<(usize, bool, usize, usize, usize)>,
    strata: usize,
    visits: usize,
}

impl Pair {
    /// Counts everything in `rows`, which has what each member holds. With `swapped`, the labels of those visits change places.
    fn count(&self, rows: &[Vec<u32>], things: usize, swapped: Option<&[bool]>) -> Vec<Count> {
        let second = |m: &(usize, bool, usize, usize, usize)| m.1 != swapped.is_some_and(|s| s[m.3]);
        let mut sizes = vec![(0u32, 0u32); self.strata];
        for m in &self.members {
            let n = &mut sizes[m.2];
            if second(m) { n.1 += 1 } else { n.0 += 1 }
        }
        let mut counts = vec![Count::default(); things];
        // What a thing has at the site that is being read, and which things that site holds.
        let (mut here, mut touched) = (vec![(0u32, 0u32, 0f64); things], Vec::new());
        for (i, m) in self.members.iter().enumerate() {
            let (a, b) = sizes[m.2];
            let (second, share) = (second(m), f64::from(b) / f64::from(a + b));
            for &w in &rows[i] {
                let h = &mut here[w as usize];
                if h.0 + h.1 == 0 { touched.push(w); }
                if second { h.1 += 1 } else { h.0 += 1 }
                h.2 += share;
            }
            if self.members.get(i + 1).is_none_or(|next| next.4 != m.4) {
                for w in touched.drain(..) {
                    let (a, b, expected) = std::mem::take(&mut here[w as usize]);
                    let c = &mut counts[w as usize];
                    c.a += a;
                    c.b += b;
                    c.expected_b += expected;
                    c.sites += 1;
                    c.more_b += u32::from(f64::from(b) > expected + 1e-6);
                    c.more_a += u32::from(f64::from(b) < expected - 1e-6);
                }
            }
        }
        counts
    }
}

impl Neon {
    pub fn open(folder: &Path) -> Result<Neon, Failure> {
        let mut index: Value = serde_json::from_slice(&std::fs::read(folder.join("index.json"))?)?;
        if index["format"] != 1 {
            return Err("it has another format".into());
        }
        let list = |v: &Value| v.as_array().cloned().ok_or("no list");
        let samples = list(&index["samples"])?.iter().map(|s| {
            let day = text(&s[7])?;
            let (year, month) = (day.get(..4).ok_or("no year")?.to_owned(), day.get(5..7).and_then(|m| m.parse::<usize>().ok()).filter(|m| (1..=12).contains(m)).ok_or("no month")?);
            Ok(Sample { facets: [text(&s[1])?, text(&s[2])?, text(&s[3])?, text(&s[4])?, text(&s[5])?, SEASONS[month % 12 / 3].into(), year], spot: text(&s[6])?, reads: s[8].as_u64().ok_or("no reads")? })
        }).collect::<Result<Vec<_>, Failure>>()?;
        let thing = |id: String, region: &Value, names: Vec<String>, source: Value, identity: Value, unsure: u64| Thing { id, region: region.as_u64().unwrap_or(1), plain: names.iter().map(|n| n.to_lowercase()).collect(), names, source, identity, unsure };
        // The last source is a nearest relative that is too far for a species name.
        let source = |v: &Value| v.as_u64().and_then(|n| super::lists::SOURCES.get(n as usize)).map_or(Value::Null, |s| json!(s));
        let names = list(&index["names"])?.iter().map(|n| Ok(thing(text(&n[3])?, &n[4], vec![text(&n[0])?], source(&n[1]), Value::Null, n[2].as_u64().unwrap_or(0)))).collect::<Result<_, Failure>>()?;
        let sequences = list(&index["sequences"])?.iter().map(|s| {
            Ok(thing(text(&s[0])?, &s[1], list(&s[2])?.iter().map(text).collect::<Result<_, _>>()?, source(&s[4]), s[3].clone(), 0))
        }).collect::<Result<_, Failure>>()?;
        let n = samples.len();
        Ok(Neon { sites: index["sites"].take(), samples, names: Held::open(folder, "names", n, names)?, sequences: Held::open(folder, "sequences", n, sequences)? })
    }

    /// Whether a sample fits, leaving one facet out of the question.
    fn fits(&self, s: &Sample, asked: &Asked, but: Option<usize>) -> bool {
        asked.facets.iter().zip(&s.facets).enumerate().all(|(f, (wanted, has))| Some(f) == but || wanted.as_ref().is_none_or(|w| w == has))
    }

    /// How many samples there are of each value of a facet, among those that fit the other filters.
    fn totals(&self, asked: &Asked) -> Value {
        (0..FACETS.len()).map(|f| {
            let mut n: BTreeMap<&str, usize> = BTreeMap::new();
            for s in self.samples.iter().filter(|s| !s.facets[f].is_empty() && self.fits(s, asked, Some(f))) {
                *n.entry(&s.facets[f]).or_default() += 1;
            }
            (FACETS[f].to_owned(), json!(n))
        }).collect::<serde_json::Map<_, _>>().into()
    }

    /// Each site with what was sampled there, among the samples that fit the filters other than the site and plot.
    fn by_site(&self, asked: &Asked) -> Vec<Value> {
        struct Site<'a> { samples: usize, seasons: [usize; 4], plots: BTreeSet<&'a str>, years: BTreeSet<&'a str>, kinds: BTreeSet<&'a str> }
        let mut sites: BTreeMap<&str, Site> = BTreeMap::new();
        for s in &self.samples {
            let fits = asked.facets.iter().zip(&s.facets).enumerate().all(|(f, (w, has))| f == SITE || f == PLOT || w.as_ref().is_none_or(|w| w == has));
            if !fits { continue; }
            let at = sites.entry(&s.facets[SITE]).or_insert_with(|| Site { samples: 0, seasons: [0; 4], plots: BTreeSet::new(), years: BTreeSet::new(), kinds: BTreeSet::new() });
            at.samples += 1;
            at.seasons[SEASONS.iter().position(|x| *x == s.facets[SEASON]).expect("a season")] += 1;
            at.years.insert(&s.facets[YEAR]);
            at.kinds.insert(&s.facets[KIND]);
            if !s.facets[PLOT].is_empty() { at.plots.insert(&s.facets[PLOT]); }
        }
        sites.into_iter().map(|(code, s)| {
            let about = &self.sites[code];
            json!({"site": code, "name": about[0], "state": about[1], "latitude": about[2], "longitude": about[3], "map": [about[4], about[5]], "samples": s.samples, "seasons": s.seasons, "plots": s.plots.len(), "years": s.years, "kinds": s.kinds})
        }).collect()
    }

    /// The samples of two groups that have others like them in every other respect.
    fn pair(&self, asked: &Asked, facet: usize, a: &str, b: &str) -> Pair {
        let of = |s: &Sample| match s.facets[facet].as_str() { "" => None, v if v == a => Some(false), v if v == b || b == OTHERS => Some(true), _ => None };
        // The same site, plot, layer, surface, season and year, but for the one compared.
        let like = |s: &Sample| { let mut k = s.facets.clone(); k[facet].clear(); (k, s.spot.clone()) };
        let some: Vec<_> = self.samples.iter().enumerate().filter(|(_, s)| s.reads >= LEAST_READS && self.fits(s, asked, Some(facet))).filter_map(|(i, s)| of(s).map(|second| (i, s, second))).collect();
        let mut held: HashMap<_, [bool; 2]> = HashMap::new();
        for (_, s, second) in &some {
            held.entry(like(s)).or_default()[usize::from(*second)] = true;
        }
        let (mut strata, mut visits, mut sites) = (HashMap::new(), HashMap::new(), HashMap::new());
        fn number<K: std::hash::Hash + Eq>(of: &mut HashMap<K, usize>, k: K) -> usize {
            let next = of.len();
            *of.entry(k).or_insert(next)
        }
        let mut members: Vec<_> = some.into_iter().filter(|(_, s, _)| held[&like(s)] == [true; 2]).map(|(i, s, second)| {
            // Samples taken on one visit are not independent: they change places together. What is compared can't be part of it.
            let visit = [KIND, SITE, SEASON, YEAR].map(|f| if f == facet { "" } else { s.facets[f].as_str() });
            (i, second, number(&mut strata, like(s)), number(&mut visits, visit), number(&mut sites, s.facets[SITE].as_str()))
        }).collect();
        members.sort_by_key(|m| (m.4, m.0));
        Pair { members, strata: strata.len(), visits: visits.len() }
    }

    fn listed(&self, asked: &Asked) -> (&Held, Vec<bool>) {
        let held = if asked.sequences { &self.sequences } else { &self.names };
        let wanted = held.things.iter().map(|t| {
            let near = t.source == super::lists::SOURCES[3];
            asked.id.as_ref().is_none_or(|id| t.id.starts_with(id.as_str()))
                && asked.named.is_none_or(|named| named != (near || t.names.is_empty()))
                && (asked.words.is_empty() || !near && t.plain.iter().any(|p| super::lists::fits(p, &asked.words)))
        }).collect();
        (held, wanted)
    }

    fn row(&self, asked: &Asked, held: &Held, w: usize) -> Value {
        let t = &held.things[w];
        if asked.sequences {
            json!({"id": t.id, "region": super::REGIONS[t.region as usize - 1], "closest_names": if t.names.is_empty() { Value::Null } else { json!(t.names) }, "closest_identity": t.identity, "closest_source": t.source})
        } else {
            json!({"name": t.names[0], "source": t.source, "unsure": t.unsure, "commonest_sequence": t.id})
        }
    }

    pub fn answer(&self, asked: &Asked) -> Value {
        let mut out = json!({"totals": self.totals(asked), "sites": self.by_site(asked)});
        let (held, wanted) = self.listed(asked);
        match &asked.compare {
            None => self.browse(asked, held, &wanted, &mut out),
            Some((facet, a, b)) => self.compare(asked, held, &wanted, (*facet, a, b), &mut out),
        }
        out
    }

    fn browse(&self, asked: &Asked, held: &Held, wanted: &[bool], out: &mut Value) {
        let mut some: Vec<usize> = (0..self.samples.len()).filter(|i| self.fits(&self.samples[*i], asked, None)).collect();
        let place = |i: usize| (&self.samples[i].facets[SITE], &self.samples[i].facets[PLOT]);
        some.sort_by_key(|i| place(*i));
        // (samples, sites, plots, the last place it was met at), with the places numbered from 1.
        let mut counts = vec![(0u32, 0u32, 0u32, 0u32, 0u32); held.things.len()];
        let (mut site, mut plot) = (0, 0);
        for (n, &i) in some.iter().enumerate() {
            if n == 0 || place(i) != place(some[n - 1]) { plot += 1; }
            if n == 0 || place(i).0 != place(some[n - 1]).0 { site += 1; }
            for w in held.of(i, asked.least) {
                let c = &mut counts[w];
                c.0 += 1;
                if c.3 != site { (c.1, c.3) = (c.1 + 1, site); }
                if c.4 != plot && !place(i).1.is_empty() { (c.2, c.4) = (c.2 + 1, plot); }
            }
        }
        let mut list: Vec<usize> = (0..counts.len()).filter(|w| wanted[*w] && counts[*w].0 > 0).collect();
        match asked.sort {
            Sort::Samples => list.sort_by_key(|w| std::cmp::Reverse((counts[*w].0, counts[*w].1))),
            Sort::Sites => list.sort_by_key(|w| std::cmp::Reverse((counts[*w].1, counts[*w].0))),
            Sort::Name => list.sort_by_key(|w| { let t = &held.things[*w]; (t.names.is_empty() || t.source == super::lists::SOURCES[3], t.plain.first()) }),
        }
        out["samples"] = some.len().into();
        out["total"] = list.len().into();
        out["rows"] = list.iter().skip(asked.offset).take(asked.limit).map(|w| {
            let mut row = self.row(asked, held, *w);
            (row["samples"], row["sites"], row["plots"]) = (counts[*w].0.into(), counts[*w].1.into(), counts[*w].2.into());
            row
        }).collect();
    }

    fn compare(&self, asked: &Asked, held: &Held, wanted: &[bool], (facet, a, b): (usize, &str, &str), out: &mut Value) {
        let pair = self.pair(asked, facet, a, b);
        // A trace of something can only be seen in a sample with many reads, and some years have ten times as many as others.
        let least = asked.least.max(1);
        let rows: Vec<Vec<u32>> = pair.members.iter().map(|m| held.of(m.0, least).filter(|w| wanted[*w]).map(|w| w as u32).collect()).collect();
        let counts = pair.count(&rows, held.things.len(), None);
        let clear = |c: &[Count]| { let mut n = [0usize; 3]; c.iter().for_each(|c| n[usize::from(c.clear())] += 1); (n[1], n[2]) };
        let found = clear(&counts);
        let mut random = Random(0x9E37_79B9_7F4A_7C15);
        let mut chance = (0, 0);
        for _ in 0..SWAPS {
            let swapped: Vec<bool> = (0..pair.visits).map(|_| random.flip()).collect();
            let n = clear(&pair.count(&rows, held.things.len(), Some(&swapped)));
            chance = (chance.0 + n.0, chance.1 + n.1);
        }
        let mut list: Vec<usize> = (0..counts.len()).filter(|w| counts[*w].all() > 0.0 && match asked.show { Show::All => true, Show::A => counts[*w].clear() == 1, Show::B => counts[*w].clear() == 2 }).collect();
        let farther = |w: usize| f64::from(counts[w].b) - counts[w].expected_b;
        list.sort_by(|x, y| match (asked.sort, asked.show) {
            (Sort::Name, _) => held.things[*x].plain.first().cmp(&held.things[*y].plain.first()),
            (Sort::Sites, _) => counts[*y].sites.cmp(&counts[*x].sites),
            // The farthest from what would be expected first. Among all, the commonest.
            (_, Show::A) => farther(*x).total_cmp(&farther(*y)),
            (_, Show::B) => farther(*y).total_cmp(&farther(*x)),
            _ => counts[*y].all().total_cmp(&counts[*x].all()),
        });
        let tenth = |x: f64| (x * 10.0).round() / 10.0;
        let second = pair.members.iter().filter(|m| m.1).count();
        let sites = pair.members.iter().map(|m| m.4).collect::<BTreeSet<_>>().len();
        out["comparison"] = json!({"of": FACETS[facet], "a": a, "b": b, "samples_a": pair.members.len() - second, "samples_b": second, "sites": sites, "groups": pair.strata, "visits": pair.visits,
            "clear_a": found.0, "clear_b": found.1, "chance_a": tenth(chance.0 as f64 / SWAPS as f64), "chance_b": tenth(chance.1 as f64 / SWAPS as f64),
            "rule": {"only": ONLY, "times": TIMES, "samples": SAMPLES, "leaning": LEANING, "sites": SITES, "least_reads": LEAST_READS}});
        out["samples"] = pair.members.len().into();
        out["total"] = list.len().into();
        out["rows"] = list.iter().skip(asked.offset).take(asked.limit).map(|w| {
            let c = &counts[*w];
            let mut row = self.row(asked, held, *w);
            (row["samples"], row["sites"]) = ((c.a + c.b).into(), c.sites.into());
            (row["samples_a"], row["samples_b"]) = (c.a.into(), c.b.into());
            (row["expected_a"], row["expected_b"]) = (tenth(c.all() - c.expected_b).into(), tenth(c.expected_b).into());
            row["clear"] = [Value::Null, "a".into(), "b".into()][usize::from(c.clear())].clone();
            row
        }).collect();
    }
}

impl Edition {
    pub fn neon(&self, asked: &Asked) -> Result<Value, Refusal> {
        Ok(self.neon.as_ref().ok_or_else(|| Refusal::Missing("this edition does not say what NEON's samples hold".into()))?.answer(asked))
    }
}
