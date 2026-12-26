//! How many sequences lie at each distance from a pasted one, out to where the next cluster shows.
//!
//! A search lists what is within a few percent. This only counts, so it can look farther, and it counts every match where a search
//! lists the closest ones.

use super::*;
use std::collections::VecDeque;

/// How far it looks at most, as a share of the scored places, by adjusted identity.
pub const FARTHEST: f64 = 0.1;
/// Most differences between two sequences that are quick to count (`Pattern::distance`).
const QUICK: usize = 31;
/// How far one region of a specimen may differ when the other makes up for it.
const FARTHEST_REGION: f64 = 0.2;
/// Most names told for the next cluster.
const MOST_CLUSTER_NAMES: usize = 3;

/// The first and last bar of the next cluster. The bars have to fall to a tenth of the tallest before it, and then rise to three times
/// the lowest since, and to three sequences at least.
pub fn next_cluster(counts: &[usize]) -> Option<(usize, usize)> {
    let (mut tallest, mut lowest) = (*counts.first()?, None::<usize>);
    for (i, &n) in counts.iter().enumerate().skip(1) {
        if lowest.is_some_and(|low| n >= 3.max(3 * low)) {
            // A bar or two past the top, so that it looks like one. A dip of two bars is still the same cluster.
            let mut top = i;
            while let Some(higher) = (top + 1..counts.len().min(top + 4)).find(|x| counts[*x] > counts[top]) {
                top = higher;
            }
            return Some((i, (top + 2).min(i + 6).min(counts.len() - 1)));
        }
        if n * 10 <= tallest {
            lowest = Some(lowest.map_or(n, |low| low.min(n)));
        } else if lowest.is_none() {
            tallest = tallest.max(n);
        }
    }
    None
}

/// Whether a record is flagged as something else's: not the specimen's own fungus, or another specimen's sequence.
pub(crate) fn flagged(flags: &str) -> bool {
    flags.split(',').any(|f| {
        let f = f.trim().to_lowercase().replace([' ', '_', '-'], "");
        ["contaminant", "nontarget", "wrong", "wrongspecimen"].contains(&f.as_str())
    })
}

/// Whether the modern view of the search page shows a record: it is validated, or not from MycoMap, and not flagged as something else's.
fn shown(r: &Value) -> bool {
    r["source"] != "mycomap" || marks(r) & VALIDATED != 0 && !flagged(r["flags"].as_str().unwrap_or(""))
}

/// One sequence near the pasted one.
struct Near {
    edits: usize,
    /// Near enough for the list of a search.
    listed: bool,
    in_samples: bool,
    /// Numbers of the records that have it.
    records: Vec<i64>,
}

/// How far to look among specimens and among public samples, and how far a search lists, each a share of the bases.
struct Limits {
    vouchers: f64,
    samples: f64,
    listed: f64,
}

/// What was compared: a region, the shelves, the pasted bases of it, its open ends, how far it looked and how far a search lists.
type Compared = (usize, Wanted, Vec<u8>, u8, u64, u64);

/// The comparisons already made for one pasted sequence. They take nearly all the time, and hiding likely errors or looking farther
/// for the next cluster repeats some of them.
#[derive(Default)]
pub struct Looked {
    /// How many differences each specimen sequence has, its number, and whether a search lists it.
    vouchers: Mutex<HashMap<Compared, Arc<Vec<(usize, usize, bool)>>>>,
    /// The same for public sequences, without the last.
    samples: Mutex<HashMap<Compared, Arc<Vec<(usize, usize)>>>>,
}

/// The differences and numbers of the public sequences that the latest searches of ITS found, so that the chart that follows a search needn't
/// compare everything again. A common species has hundreds of thousands, so they are limited by how many there are in all.
#[derive(Default)]
pub struct Recent(Mutex<VecDeque<(Search, Arc<Vec<(usize, usize)>>)>>);

/// A region, the shelves looked at, the bases of it, its open ends and how far a search looked.
type Search = (usize, Wanted, Vec<u8>, u8, u64);

/// Most searches kept, and most matches of them all: 64 MB.
const MOST_RECENT: usize = 200;
const MOST_RECENT_MATCHES: usize = 4_000_000;

impl Recent {
    pub fn keep(&self, region: usize, wanted: Wanted, q: &[u8], ends: u8, limit: f64, found: impl FnOnce() -> Vec<(usize, usize)>) {
        let search = (region, wanted, q.to_vec(), ends, limit.to_bits());
        if self.find(&search).is_some() {
            return;
        }
        let found = found();
        let mut kept = self.0.lock().expect("no thread stops while holding it");
        kept.push_back((search, Arc::new(found)));
        let mut matches: usize = kept.iter().map(|k| k.1.len()).sum();
        while kept.len() > MOST_RECENT || matches > MOST_RECENT_MATCHES {
            matches -= kept.pop_front().map_or(0, |k| k.1.len());
        }
    }

    fn find(&self, search: &Search) -> Option<Arc<Vec<(usize, usize)>>> {
        self.0.lock().expect("no thread stops while holding it").iter().rev().find(|k| k.0 == *search).map(|k| k.1.clone())
    }
}

fn once<T>(kept: &Mutex<HashMap<Compared, Arc<T>>>, what: Compared, look: impl FnOnce() -> T) -> Arc<T> {
    if let Some(had) = kept.lock().expect("no thread stops while holding it").get(&what) {
        return had.clone();
    }
    let new = Arc::new(look());
    kept.lock().expect("no thread stops while holding it").insert(what, new.clone());
    new
}

impl Edition {
    /// What is near one region. The same bases in both collections, or whole in one record and cut short in another, count once.
    fn around(&self, region: usize, q: &[u8], ends: u8, limits: &Limits, hide_errors: bool, looked: &Looked) -> Result<Vec<Near>, Refusal> {
        let own = identify(&dna::to_string(q));
        let (mut at, mut list, mut t): (HashMap<[u8; 32], usize>, Vec<Near>, _) = (HashMap::new(), Vec::new(), Vec::new());
        let wanted = self.wanted(hide_errors);
        let compared = |limit: f64| (region, wanted, q.to_vec(), ends, limit.to_bits(), limits.listed.to_bits());
        let (vouchers, samples) = std::thread::scope(|scope| {
            // Only the number of differences is needed here, so for 18S and 28S none is lined up (see `samples_close`).
            let samples = scope.spawn(|| self.recent.find(&(region, wanted, q.to_vec(), ends, limits.samples.to_bits())).unwrap_or_else(|| once(&looked.samples, compared(limits.samples), || {
                let (close, rest) = self.samples_close(region, wanted, q, ends, limits.samples, 0);
                close.iter().map(|c| (c.score.edits, c.hit.id)).chain(rest).collect::<Vec<_>>()
            })));
            let vouchers = once(&looked.vouchers, compared(limits.vouchers), || {
                self.specimens_close(region, q, ends, limits.vouchers).iter().map(|c| (c.score.edits, c.hit.id, c.score.within(limits.listed))).collect::<Vec<_>>()
            });
            (vouchers, samples.join().expect("a search does not fail"))
        });
        for &(edits, number, near) in vouchers.iter() {
            self.read(region, VOUCHERS, number, &mut t);
            let i = *at.entry(identify(&dna::to_string(&t))).or_insert_with(|| {
                list.push(Near { edits, listed: false, in_samples: false, records: Vec::new() });
                list.len() - 1
            });
            list[i].edits = list[i].edits.min(edits);
            list[i].listed |= near;
            let records: Vec<i64> = self.with(|db| db.prepare_cached("select record from link where region = ? and number = ?")?
                .query_map(params![region + 1, number], |r| r.get(0))?.collect())?;
            list[i].records.extend(records);
        }
        // Whether a public sequence is one of those is told by its number, which takes less time than reading them all.
        let (mut known, mut unseen): (HashMap<usize, usize>, _) = (HashMap::new(), Vec::new());
        for (id, i) in at.iter().filter(|(_, i)| limits.samples > limits.listed || list[**i].listed) {
            let numbers = self.public_numbers(region, id)?;
            // One on a shelf that wasn't looked at is found by its specimen.
            unseen.extend(numbers.iter().filter(|n| wanted >> self.samples[region].shelf_of(**n) & 1 == 0).map(|_| *i));
            known.extend(numbers.into_iter().map(|n| (n, *i)));
        }
        unseen.into_iter().for_each(|i| list[i].in_samples = true);
        // What was pasted is a match too, if a sample has it and no shelf or specimen gave it.
        if !at.contains_key(&own) && !self.unseen(region, wanted, &own)?.is_empty() {
            list.push(Near { edits: 0, listed: true, in_samples: true, records: Vec::new() });
        }
        // The pasted sequence itself stays too, but not another one that only differs in repeats, which don't count.
        let pasted = if hide_errors { self.public_numbers(region, &own)? } else { Vec::new() };
        // A common species has hundreds of thousands to look up.
        let is_error = in_parts(&samples, 2_000, |part| {
            part.iter().map(|&(_, number)| {
                // Those of specimens stay, as they do in the list of matches.
                Ok(hide_errors && !pasted.contains(&number) && !known.contains_key(&number) && self.flagged(region, Some(number))? == true)
            }).collect::<Result<Vec<bool>, Refusal>>()
        }).into_iter().collect::<Result<Vec<_>, _>>()?.concat();
        for (&(edits, number), is_error) in samples.iter().zip(is_error) {
            if is_error {
                continue;
            }
            if let Some(&i) = known.get(&number) {
                list[i].in_samples = true;
                list[i].edits = list[i].edits.min(edits);
            } else {
                list.push(Near { edits, listed: true, in_samples: true, records: Vec::new() });
            }
        }
        Ok(list)
    }

    /// A record if the search page's modern view shows it.
    fn shown_record(&self, number: i64) -> Result<Option<Value>, Refusal> {
        let facts: String = self.with(|db| db.prepare_cached("select facts from record where number = ?")?.query_row([number], |r| r.get(0)))?;
        Ok(Some(serde_json::from_str(&facts).expect("facts are JSON")).filter(shown))
    }

    /// `region` is ITS1, ITS2 or none for both. For both, what a specimen has is one sequence. A public read holds one of them, which says
    /// how far it is at least, so reads count only as far as a search within `listed` shows them.
    pub fn distances(&self, bases: &str, region: Option<usize>, listed: f64, hide_errors: Option<bool>, looked: &Looked) -> Result<Value, Refusal> {
        let hide_errors = self.hides_errors(hide_errors);
        let s = Self::parse(bases)?;
        let placed = self.placed(&s);
        let turned = dna::reverse_complement(&s);
        let mut pieces: Vec<(usize, &[u8], u8)> = {
            let s = if placed.reversed { &turned } else { &s };
            placed.pieces.iter().map(|p| (number_of(p), &s[p.start..p.end], open_ends(p.left, p.right))).collect()
        };
        if let Some(region) = region {
            if pieces.is_empty() {
                // No boundary found, so it is the whole sequence, the way round that a search within `listed` finds more.
                let ends = (LEFT_OPEN | RIGHT_OPEN) * (1 + OVERRUNS);
                // Only one way round finds much, so the other is searched first, and this one only if that found anything.
                let fits = |q: &[u8]| { let near = self.find_in(region, self.wanted(hide_errors), q, ends, listed, None)?; Ok::<_, Refusal>(near.found.len() + near.rest.len()) };
                let other = fits(&turned)?;
                pieces.push((region, if other > 0 && other > fits(&s)? { &turned } else { &s }, ends));
            }
            pieces.retain(|p| p.0 == region);
        } else {
            pieces.retain(|p| p.0 < ITS);
        }
        if pieces.len() != if region.is_some() { 1 } else { 2 } {
            return Err(Refusal::Bad("the sequence does not hold the region asked for".into()));
        }
        let length: usize = pieces.iter().map(|p| p.1.len()).sum();
        let farthest = (length as f64 * FARTHEST + 1e-9) as usize;
        // Comparing is many times slower past QUICK differences, which both regions together can reach. So look that far first, and
        // farther only if the next cluster does not show.
        let shortest = pieces.iter().map(|p| p.1.len()).min().unwrap_or(0);
        let near = QUICK * shortest / (shortest + QUICK);
        let steps = if pieces.len() > 1 && near < farthest { vec![near, farthest] } else { vec![farthest] };
        let mut answer = Value::Null;
        for farthest in steps {
            let found = self.matches_within(&pieces, farthest, listed, hide_errors, looked)?;
            let counted = Self::bars(&found, farthest);
            answer = json!({"edition": self.name(), "region": region.map_or("both", |r| REGIONS[r]), "length": length, "counts": counted.0, "next_cluster": counted.1});
            if !answer["next_cluster"].is_null() {
                break;
            }
        }
        Ok(answer)
    }

    /// Each match up to `farthest` bases away: how far, and the records that have it.
    fn matches_within(&self, pieces: &[(usize, &[u8], u8)], farthest: usize, listed: f64, hide_errors: bool, looked: &Looked) -> Result<Vec<(usize, Vec<Value>)>, Refusal> {
        let mut found: Vec<(usize, Vec<Value>)> = Vec::new();
        if let [(region, q, ends)] = *pieces {
            for x in self.around(region, q, ends, &Limits { vouchers: FARTHEST, samples: FARTHEST, listed }, hide_errors, looked)? {
                let records: Vec<Value> = x.records.iter().filter_map(|n| self.shown_record(*n).transpose()).collect::<Result<_, _>>()?;
                if x.in_samples || !records.is_empty() {
                    found.push((x.edits, records));
                }
            }
        } else {
            let near: Vec<Vec<Near>> = pieces.iter().map(|(region, q, ends)| {
                // One region can hold all the differences, up to a fifth of its bases.
                let vouchers = (farthest as f64 / q.len() as f64).min(FARTHEST_REGION).max(listed);
                self.around(*region, q, *ends, &Limits { vouchers, samples: listed, listed }, hide_errors, looked)
            }).collect::<Result<_, _>>()?;
            // For each record, the closest sequence it has of each region.
            let mut ties: BTreeMap<i64, [Option<usize>; 2]> = BTreeMap::new();
            for (side, list) in near.iter().enumerate() {
                for (i, x) in list.iter().enumerate() {
                    for r in &x.records {
                        let has = &mut ties.entry(*r).or_default()[side];
                        if has.is_none_or(|was| x.edits < list[was].edits) { *has = Some(i) }
                    }
                }
            }
            // As in the list of a search: records with the same two sequences are one match, and a sequence is one of its own if a record
            // has it without a listed partner, or if only public samples have it.
            let mut pairs: BTreeMap<(usize, usize), Vec<Value>> = BTreeMap::new();
            let mut alone: BTreeMap<(usize, usize), Vec<Value>> = BTreeMap::new();
            let mut on_records = HashSet::new();
            for (number, has) in ties {
                let is_listed = |side: usize| has[side].filter(|i| near[side][*i].listed);
                let pair = has[0].zip(has[1]).filter(|(a, b)| near[0][*a].edits + near[1][*b].edits <= farthest);
                if pair.is_none() && is_listed(0).or(is_listed(1)).is_none() {
                    continue;
                }
                let Some(record) = self.shown_record(number)? else { continue };
                if is_listed(0).is_some() != is_listed(1).is_some() {
                    let side = usize::from(is_listed(1).is_some());
                    alone.entry((side, has[side].expect("it is listed"))).or_default().push(record.clone());
                }
                on_records.extend((0..2).filter_map(|side| Some((side, is_listed(side)?))));
                if let Some(pair) = pair {
                    pairs.entry(pair).or_default().push(record);
                }
            }
            for (side, list) in near.iter().enumerate() {
                for (i, _) in list.iter().enumerate().filter(|(i, x)| x.listed && x.in_samples && !on_records.contains(&(side, *i))) {
                    alone.insert((side, i), Vec::new());
                }
            }
            found.extend(pairs.into_iter().map(|((a, b), records)| (near[0][a].edits + near[1][b].edits, records)));
            found.extend(alone.into_iter().map(|((side, i), records)| (near[side][i].edits, records)));
        }
        Ok(found)
    }

    /// How many matches lie at each distance, and the next cluster with the names on its specimens.
    fn bars(found: &[(usize, Vec<Value>)], farthest: usize) -> (Vec<usize>, Option<Value>) {
        let mut counts = vec![0; farthest + 1];
        found.iter().for_each(|(edits, _)| if let Some(n) = counts.get_mut(*edits) { *n += 1 });
        let next = next_cluster(&counts).map(|(from, to)| {
            // A specimen with several records counts once.
            let mut names: BTreeMap<&str, HashSet<&str>> = BTreeMap::new();
            for r in found.iter().filter(|x| (from..=to).contains(&x.0)).flat_map(|x| &x.1) {
                if let Some(name) = r["name"].as_str().filter(|n| !n.is_empty()) {
                    names.entry(name).or_default().insert(specimen_of(r));
                }
            }
            let mut names: Vec<(&str, usize)> = names.into_iter().map(|(name, on)| (name, on.len())).collect();
            names.sort_by_key(|n| std::cmp::Reverse(n.1));
            json!({"from": from, "to": to, "name_count": names.len(), "names": &names[..names.len().min(MOST_CLUSTER_NAMES)]})
        });
        (counts, next)
    }
}

#[cfg(test)]
mod tests {
    use super::{next_cluster, Recent, MOST_RECENT, MOST_RECENT_MATCHES};

    #[test]
    fn the_next_cluster_is_a_rise_after_a_gap() {
        assert_eq!(next_cluster(&[9, 188, 308, 66, 6, 2, 2, 4, 4, 7, 10, 10, 24, 18, 10, 43, 12, 23, 64]), Some((9, 15)));
        assert_eq!(next_cluster(&[58, 450, 174, 875, 299, 390, 38, 20, 21, 11, 12, 29, 98, 43, 7, 7, 4, 5, 2]), Some((12, 14)));
        assert_eq!(next_cluster(&[6, 338, 21, 0, 0, 0, 0, 0, 0, 1, 1, 0, 2, 5, 29, 40, 2, 1, 0]), Some((13, 17)));
        assert_eq!(next_cluster(&[2, 0, 0, 5]), Some((3, 3)), "it can start at the last bar");
    }

    #[test]
    fn without_a_gap_or_a_rise_there_is_no_next_cluster() {
        assert_eq!(next_cluster(&[49, 706, 2488, 480, 772, 525, 815, 1145, 332, 162, 409, 132, 104, 84, 122, 106, 86, 85, 81]), None, "it never falls to a tenth");
        assert_eq!(next_cluster(&[1, 8, 15, 0, 0, 0, 0, 1, 0, 2, 0]), None, "one or two strays are no cluster");
        assert_eq!(next_cluster(&[0, 0, 0]), None);
        assert_eq!(next_cluster(&[]), None);
    }

    #[test]
    fn what_a_search_found_is_kept_for_the_same_question_and_the_oldest_goes_first() {
        let recent = Recent::default();
        recent.keep(0, 1, b"ACGT", 0, 0.1, || vec![(1, 7)]);
        recent.keep(0, 1, b"ACGT", 0, 0.1, || panic!("it is known"));
        let ask = |q: &[u8], region, ends, limit: f64| recent.find(&(region, 1, q.to_vec(), ends, limit.to_bits()));
        assert_eq!(*ask(b"ACGT", 0, 0, 0.1).unwrap(), [(1, 7)]);
        assert!(ask(b"ACGA", 0, 0, 0.1).is_none() && ask(b"ACGT", 1, 0, 0.1).is_none() && ask(b"ACGT", 0, 1, 0.1).is_none() && ask(b"ACGT", 0, 0, 0.05).is_none());
        assert!(recent.find(&(0, 3, b"ACGT".to_vec(), 0, 0.1f64.to_bits())).is_none(), "another shelf was looked at too");
        recent.keep(1, 1, b"A", 0, 0.1, || vec![(0, 0); MOST_RECENT_MATCHES]);
        assert!(ask(b"ACGT", 0, 0, 0.1).is_none() && ask(b"A", 1, 0, 0.1).is_some());
        for n in 0..=MOST_RECENT {
            recent.keep(2, 1, &n.to_le_bytes(), 0, 0.1, Vec::new);
        }
        assert_eq!(recent.0.lock().unwrap().len(), MOST_RECENT);
    }
}
