//! Where the DNA of one species was found, added up over all its MycoMap specimens, for the DataMine tab of MycoMap.org's species pages.
//!
//! MycoMap.org decides which sequences belong to a species' page and sends their numbers. Its page also takes in whatever else is filed under those
//! records, such as a yeast from the same well, so what counts as the species' own DNA is decided here: a whole ITS1 or ITS2, unflagged, whose validated record has one
//! of the species' names, and that is like the species' other sequences. What is left out is said, with the reason. Each public sample and each study counts once,
//! however many of the species' sequences it holds, in one region or both.

use super::linked::{differ, something_else};
use super::questions::{fold, tidy};
use super::*;

/// A sequence this unlike the species' main one is somebody else's DNA, most likely read from the same well or filed under the wrong record.
/// Stephen's line between a specimen's own variants and another organism (2026-12-27).
const UNLIKE: f64 = 0.10;
/// The most common sequences of a region that are tried as its main one.
const TRIED: usize = 6;
/// Another species shares a sequence if at least this many of its specimens have it. One can be a misfiled read.
const SHARED_BY: usize = 2;
const MOST_LISTED: usize = 50;
/// Places are all listed, because a map colors each.
const MOST_PLACES: usize = 1000;
/// Shares of a sample's reads that part the samples into four.
const SHARES: [f64; 3] = [0.001, 0.01, 0.1];
/// Spots on the map are parted by hundredths of a degree, about 1 km.
const SPOT: f32 = 100.0;
const ITS_NAMES: [&str; ITS] = ["ITS1", "ITS2"];

/// One whole sequence of the species.
struct Own {
    region: usize,
    id: [u8; 32],
    bases: Vec<u8>,
    /// Its number among the public sequences, if a public sample has it.
    public: Option<usize>,
    specimens: HashSet<String>,
    records: usize,
}

/// A sample with any of the species' sequences.
struct Held {
    /// Its reads of them, by region.
    reads: [i64; ITS],
    /// Whether one of them is a sequence that no other species shares.
    alone: bool,
}

#[derive(Default)]
struct Sum {
    samples: usize,
    groups: HashSet<usize>,
    searched: usize,
    searched_groups: HashSet<usize>,
}

/// A name as names are compared here: temporary codes are written in more than one way.
fn key(name: &str) -> String {
    genbank::key_of(&tidy(name))
}

/// A name that says which species, unlike "Agaricales" or "Russula sp."
fn is_species(name: &str) -> bool {
    key(name).split_once(' ').is_some_and(|(_, rest)| !["sp", "sp.", "species"].contains(&rest))
}

fn dm(id: &[u8; 32]) -> String {
    format!("DM{}", hex(&id[..6]).to_uppercase())
}

impl Edition {
    /// The name of the validated record that a sequence is on. The sequence itself can still carry an older one, or that of another specimen.
    /// It is the sequence's own where the edition doesn't know the record's.
    fn record_name(&self, r: &Value, known: bool) -> Result<String, Refusal> {
        let named = if known { self.with(|db| db.prepare_cached("select name from own.specimen_name where specimen = ?")?.query_row([specimen_of(r)], |r| r.get::<_, String>(0)).optional())? } else { None };
        Ok(named.filter(|n| !n.is_empty()).unwrap_or_else(|| r["name"].as_str().unwrap_or("").to_owned()))
    }

    /// Whether MycoMap.org changed a record after the edition was made. Then its sequence's name is newer than the one of the validated record here.
    fn is_changed(&self, id: &str) -> Result<bool, Refusal> {
        Ok(self.news.is_some() && self.with(|db| db.prepare_cached("select 1 from news.record where id = ?")?.exists([id]))?)
    }

    /// Where each sample was taken: its latitude and longitude, or not numbers.
    fn spots(&self) -> &[[f32; 2]] {
        self.spots.get_or_init(|| {
            self.with(|db| db.prepare("select json_extract(facts, '$.latitude'), json_extract(facts, '$.longitude') from sample order by number")?
                .query_map([], |r| Ok([r.get::<_, Option<f64>>(0)?, r.get(1)?].map(|v| v.map_or(f32::NAN, |v| v as f32))))?.collect())
                .expect("the edition's database answers")
        })
    }

    /// `records` are MycoMap's sequence numbers, such as "MM104234", and `names` those that the species' own records can have.
    /// `without_shared` leaves out the samples that hold only sequences another species has too.
    pub fn species_dna(&self, name: &str, names: &[String], records: &[String], without_shared: bool) -> Result<Value, Refusal> {
        let names: HashSet<String> = names.iter().map(|n| key(n)).collect();
        let known = self.has_verified()?;
        let mut left: BTreeMap<&str, usize> = BTreeMap::new();
        let mut other_names: HashMap<String, usize> = HashMap::new();
        let mut found: HashMap<(usize, usize), (HashSet<String>, usize)> = HashMap::new(); // by region and number among the specimens' sequences
        let (mut counted, mut specimens) = (0, HashSet::new());
        let asked: std::collections::BTreeSet<String> = records.iter().map(|r| r.trim().to_ascii_uppercase()).collect();
        for id in &asked {
            let mut leave = |why| *left.entry(why).or_default() += 1;
            let row = self.with(|db| db.prepare_cached("select number, facts from record where id = ?")?.query_row([id], |r| Ok((r.get::<_, i64>(0)?, r.get::<_, String>(1)?))).optional())?;
            let Some((number, facts)) = row else {
                leave("not_here");
                continue;
            };
            let r: Value = serde_json::from_str(&facts).expect("facts are JSON");
            if something_else(&r) {
                leave("flagged");
                continue;
            }
            if marks(&r) & VALIDATED == 0 {
                leave("not_validated");
                continue;
            }
            let called = self.record_name(&r, known)?;
            if !names.contains(&key(&called)) && !(self.is_changed(id)? && names.contains(&key(r["name"].as_str().unwrap_or("")))) {
                leave("other_name");
                *other_names.entry(called).or_default() += 1;
                continue;
            }
            let held: Vec<(usize, usize)> = self.with(|db| db.prepare_cached("select region - 1, number from link where record = ? and region <= 2")?.query_map([number], |r| Ok((r.get(0)?, r.get(1)?)))?.collect())?;
            let whole: Vec<_> = held.into_iter().filter(|(region, n)| self.is_whole(*region, *n)).collect();
            if whole.is_empty() {
                leave("no_whole_its");
                continue;
            }
            counted += 1;
            let specimen = specimen_of(&r);
            specimens.insert(specimen.to_owned());
            for at in whole {
                let of = found.entry(at).or_default();
                of.0.insert(specimen.to_owned());
                of.1 += 1;
            }
        }

        // One sequence can have two numbers: the edition's own, and one that came with the records that changed since.
        let mut by_id: HashMap<(usize, [u8; 32]), Own> = HashMap::new();
        for ((region, number), (of, records)) in found {
            let mut bases = Vec::new();
            self.read(region, VOUCHERS, number, &mut bases);
            let id = identify(&dna::to_string(&bases));
            let own = by_id.entry((region, id)).or_insert_with(|| Own { region, id, bases, public: None, specimens: HashSet::new(), records: 0 });
            own.specimens.extend(of);
            own.records += records;
        }
        let mut all: Vec<Own> = by_id.into_values().collect();
        for own in &mut all {
            own.public = self.with(|db| db.prepare_cached("select number from sequence where id = ? and region = ? and collection = 1 and open_ends = 0 limit 1")?
                .query_row(params![&own.id[..], own.region + 1], |r| r.get(0)).optional())?;
        }
        all.sort_by_key(|o| (std::cmp::Reverse(o.specimens.len()), o.id));

        // How many samples hold each, once: a common mushroom's are tens of thousands.
        let mut samples: Vec<Vec<(usize, i64)>> = all.iter().map(|o| o.public.map_or(Ok(Vec::new()), |n| self.samples_with(o.region, n))).collect::<Result<_, _>>()?;

        // The main sequence is the one that most specimens have something like. Where that is a draw, as between a mushroom and the yeast in its well, it is the rarer
        // one in public samples, so that a doubt never adds places.
        let mut main: [Option<usize>; ITS] = [None; ITS];
        for (region, main) in main.iter_mut().enumerate() {
            let of: Vec<usize> = (0..all.len()).filter(|i| all[*i].region == region).collect();
            *main = of.iter().take(TRIED).copied().max_by_key(|i| {
                let like: HashSet<&String> = of.iter().filter(|j| is_like(&all[*i].bases, &all[**j].bases)).flat_map(|j| &all[*j].specimens).collect();
                (like.len(), std::cmp::Reverse(samples[*i].len()), std::cmp::Reverse(all[*i].id))
            });
            // Among those like it, the one that the most specimens have, and then the most samples.
            if let Some(m) = *main {
                *main = of.iter().copied().filter(|j| is_like(&all[m].bases, &all[*j].bases)).max_by_key(|j| (all[*j].specimens.len(), samples[*j].len(), std::cmp::Reverse(all[*j].id)));
            }
        }

        let mut unlike = Vec::new();
        let mut kept: Vec<(Own, Vec<(usize, i64)>, f64, Vec<(String, usize)>)> = Vec::new();
        let mains: [Option<(Vec<u8>, [u8; 32])>; ITS] = main.map(|m| m.map(|m| (all[m].bases.clone(), all[m].id)));
        for (own, held) in all.into_iter().zip(samples.drain(..)) {
            let (bases, _) = mains[own.region].as_ref().expect("a region with a sequence has a main one");
            match apart(bases, &own.bases).filter(|d| *d <= UNLIKE) {
                Some(d) => {
                    let others = self.other_species(&own, &names, &specimens, known)?;
                    kept.push((own, held, d, others));
                }
                None => unlike.push(json!({"dm": dm(&own.id), "id": hex(&own.id), "region": ITS_NAMES[own.region], "specimens": own.specimens.len(), "samples": held.len()})),
            }
        }
        kept.sort_by_key(|(own, held, ..)| (std::cmp::Reverse((held.len(), own.specimens.len())), own.id));

        let mut in_samples: HashMap<usize, Held> = HashMap::new();
        let mut list = Vec::new();
        let is_shared = |others: &[(String, usize)]| others.iter().any(|o| o.1 >= SHARED_BY);
        for (own, held, d, others) in &kept {
            let shared = is_shared(others);
            for (n, reads) in held {
                let h = in_samples.entry(*n).or_insert(Held { reads: [0; ITS], alone: false });
                h.reads[own.region] += reads;
                h.alone |= !shared;
            }
            let (negatives, mocks) = match own.public {
                Some(n) => self.with(|db| db.prepare_cached("select negatives, mocks from summary where region = ? and number = ?")?.query_row(params![own.region + 1, n], |r| Ok((r.get::<_, i64>(0)?, r.get::<_, i64>(1)?))))?,
                None => (0, 0),
            };
            list.push(json!({
                "dm": dm(&own.id), "id": hex(&own.id), "region": ITS_NAMES[own.region], "main": mains[own.region].as_ref().is_some_and(|m| m.1 == own.id), "from_main": round(*d),
                "specimens": own.specimens.len(), "records": own.records, "samples": held.len(), "studies": count_studies(held.iter().map(|s| &self.sampled[s.0])),
                "shared": shared, "other_species": others.iter().map(|(n, c)| json!({"name": n, "specimens": c})).collect::<Vec<_>>(),
                "negative_controls": negatives, "mock_communities": mocks,
            }));
        }
        let regions: Vec<usize> = (0..ITS).filter(|r| mains[*r].is_some()).collect();
        let only_shared = in_samples.values().filter(|h| !h.alone).count();
        if without_shared {
            in_samples.retain(|_, h| h.alone);
        }
        let mut found = self.found_of(&in_samples, &regions)?;
        (found["samples_only_shared"], found["without_shared"]) = (only_shared.into(), without_shared.into());
        let measured: Vec<_> = kept.iter().filter(|k| !without_shared || !is_shared(&k.3)).map(|k| (&k.0, k.1.len())).collect();
        let own_specimens: HashSet<&String> = kept.iter().flat_map(|k| &k.0.specimens).collect();
        Ok(json!({
            "format": 1, "edition": self.name(), "specimens_read": self.specimens_read(), "name": name,
            "records": {"asked": asked.len(), "counted": counted, "left_out": left, "other_names": largest(other_names)},
            "specimens": own_specimens.len(),
            "sequences": {"total": list.len(), "in_public_samples": kept.iter().filter(|k| !k.1.is_empty()).count(), "list": list, "unlike": unlike},
            "found": found,
            "ecology": self.ecology_of(&measured),
            "specimens_dna": self.variants_found(self.specimens_dna(&asked.iter().cloned().collect::<Vec<_>>(), |n| names.contains(&key(n)))?)?,
        }))
    }

    /// The same with the public samples and studies of each variant. Some variants are known only from the raw reads of a well, so they are not among the species' sequences.
    fn variants_found(&self, mut dna: Value) -> Result<Value, Refusal> {
        for kind in ["dominant_variants", "secondary_variants"] {
            for row in dna.get_mut(kind).and_then(Value::as_array_mut).into_iter().flatten() {
                let held = self.with(|db| db.prepare_cached("select region - 1, number from sequence where id = unhex(?) and region = ? and collection = 1 and open_ends = 0 limit 1")?
                    .query_row(params![row["id"].as_str(), ITS_NAMES.iter().position(|n| row["region"] == *n).map(|r| r + 1)], |r| Ok((r.get(0)?, r.get(1)?))).optional())?
                    .map_or(Ok(Vec::new()), |(region, number)| self.samples_with(region, number))?;
                (row["samples"], row["studies"]) = (held.len().into(), count_studies(held.iter().map(|s| &self.sampled[s.0])).into());
            }
        }
        Ok(dna)
    }

    /// The validated specimens of other species that have a sequence too. A specimen of this species that somebody also filed under another name is not one.
    fn other_species(&self, own: &Own, names: &HashSet<String>, specimens: &HashSet<String>, known: bool) -> Result<Vec<(String, usize)>, Refusal> {
        let numbers: Vec<usize> = self.with(|db| db.prepare_cached("select number from sequence where id = ? and region = ? and collection = 0 and open_ends = 0")?
            .query_map(params![&own.id[..], own.region + 1], |r| r.get(0))?.collect())?;
        let mut others: BTreeMap<String, HashSet<String>> = BTreeMap::new();
        for n in numbers {
            for r in self.with(|db| records_of(db, own.region, n))? {
                if r["source"] != "mycomap" || marks(&r) & VALIDATED == 0 || something_else(&r) || specimens.contains(specimen_of(&r)) {
                    continue;
                }
                let called = self.record_name(&r, known)?;
                if is_species(&called) && !names.contains(&key(&called)) {
                    others.entry(tidy(&called)).or_default().insert(specimen_of(&r).to_owned());
                }
            }
        }
        Ok(largest(others.into_iter().map(|(n, s)| (n, s.len())).collect()))
    }

    /// The samples added up: each once, and beside every count, how many samples and studies could have shown it.
    fn found_of(&self, held: &HashMap<usize, Held>, regions: &[usize]) -> Result<Value, Refusal> {
        let could = |s: &Sample| regions.iter().any(|r| s.reads[*r] > 0);
        let at = |name: &str| SAMPLE_FIELDS.iter().position(|f| *f == name).expect("a field of the samples");
        let samples = || held.keys().map(|n| &self.sampled[*n]);
        let by = |field: &str| -> Value {
            let at = at(field);
            let mut sums: HashMap<Option<u32>, Sum> = HashMap::new();
            for (n, s) in self.sampled.iter().enumerate().filter(|(_, s)| could(s)) {
                let sum = sums.entry(s.fields[at]).or_default();
                sum.searched += 1;
                sum.searched_groups.insert(s.group);
                if held.contains_key(&n) {
                    sum.samples += 1;
                    sum.groups.insert(s.group);
                }
            }
            listed(sums, MOST_LISTED, |v| json!({"name": v.map_or(Value::Null, |v| self.values[at][v as usize].clone())}))
        };
        let mut places: HashMap<Option<usize>, Sum> = HashMap::new();
        for (n, s) in self.sampled.iter().enumerate().filter(|(_, s)| could(s)) {
            let sum = places.entry(s.place).or_default();
            sum.searched += 1;
            sum.searched_groups.insert(s.group);
            if held.contains_key(&n) {
                sum.samples += 1;
                sum.groups.insert(s.group);
            }
        }
        let places = listed(places, MOST_PLACES, |p| json!({"state": p.and_then(|p| self.places[p].0.clone()), "country": p.and_then(|p| self.places[p].1.clone())}));

        let spots = self.spots();
        let (mut points, mut unplaced): (BTreeMap<[i32; 2], (usize, HashSet<usize>)>, usize) = Default::default();
        for n in held.keys() {
            let [lat, lon] = spots[*n];
            if lat.is_nan() || lon.is_nan() {
                unplaced += 1;
                continue;
            }
            let point = points.entry([(lat * SPOT).round() as i32, (lon * SPOT).round() as i32]).or_default();
            point.0 += 1;
            point.1.insert(self.sampled[*n].group);
        }
        let mut shares = [0; SHARES.len() + 1];
        for (n, h) in held {
            let share = regions.iter().map(|r| h.reads[*r] as f64 / self.sampled[*n].reads[*r].max(1) as f64).fold(0.0, f64::max);
            shares[SHARES.iter().filter(|s| share >= **s).count()] += 1;
        }
        let (from, to) = (at("collected_from"), at("collected_to"));
        let dates = |s: &Sample| {
            let date = |f: usize| s.fields[f].and_then(|v| self.values[f][v as usize].as_str());
            Some((date(from)?, date(to)?))
        };
        // The month from 0, where a sample was taken within one.
        let month = |(a, b): (&str, &str)| a.get(5..7).filter(|_| a.get(..7) == b.get(..7)).and_then(|m| m.parse::<usize>().ok()).filter(|m| (1..=12).contains(m)).map(|m| m - 1);
        let (mut months, mut months_searched, mut years, mut undated) = ([0; 12], [0; 12], BTreeMap::<String, usize>::new(), 0);
        for s in samples() {
            let Some((a, b)) = dates(s) else {
                undated += 1;
                continue;
            };
            if a.get(..4).is_some() && a.get(..4) == b.get(..4) {
                *years.entry(a[..4].to_owned()).or_default() += 1;
            }
            if let Some(month) = month((a, b)) {
                months[month] += 1;
            }
        }
        let mut of_study: HashMap<usize, usize> = HashMap::new();
        samples().for_each(|s| *of_study.entry(s.study).or_default() += 1);
        let mut of_study: Vec<_> = of_study.into_iter().collect();
        of_study.sort_by_key(|(s, n)| (std::cmp::Reverse(*n), &self.studied[*s]));
        let titles: HashMap<&str, &Value> = self.studies.iter().filter_map(|s| Some((s["id"].as_str()?, &s["title"]))).collect();
        let searched: Vec<&Sample> = self.sampled.iter().filter(|s| could(s)).collect();
        searched.iter().filter_map(|s| month(dates(s)?)).for_each(|m| months_searched[m] += 1);
        Ok(json!({
            "samples": held.len(), "studies": count_studies(samples()),
            "searched": {"samples": searched.len(), "studies": count_studies(searched.iter().copied())},
            "by_region": regions.iter().map(|r| (ITS_NAMES[*r].to_owned(), held.values().filter(|h| h.reads[*r] > 0).count().into())).collect::<Map<_, _>>(),
            "by_share": {"from": [0.0, SHARES[0], SHARES[1], SHARES[2]], "samples": shares},
            "points": points.into_iter().map(|([lat, lon], (n, g))| json!([lat as f64 / SPOT as f64, lon as f64 / SPOT as f64, n, g.len()])).collect::<Vec<_>>(),
            "samples_without_point": unplaced,
            "places": places, "material_groups": by("material_group"), "materials": by("material"), "habitats": by("habitat"), "hosts": by("host"),
            "months": months, "months_searched": months_searched, "years": years, "samples_without_date": undated,
            "study_list": of_study.iter().take(MOST_LISTED).map(|(s, n)| { let id = self.studied[*s].as_str(); json!({"id": id, "title": titles.get(id), "samples": n}) }).collect::<Vec<_>>(),
        }))
    }

    /// What the measured ecology says of the species' sequences. It is measured for each sequence alone and can't be added up, so the page gets it for the
    /// most found one of each region, and for each class how many of the species' sequences stand out there. Null where no sequence was found by enough studies.
    fn ecology_of(&self, own: &[(&Own, usize)]) -> Value {
        let (mut most, mut measured, mut stands_out) = ([const { Value::Null }; ITS], 0, BTreeMap::<(String, String), Vec<String>>::new());
        for (own, _) in own.iter().filter(|o| o.1 > 0) {
            let mut e = self.ecology(own.region, &own.id);
            if e.is_null() {
                continue;
            }
            measured += 1;
            for kind in ["material", "habitat"] {
                for class in e[kind].as_array().into_iter().flatten().filter(|c| !c["stands_out"].is_null()) {
                    stands_out.entry((kind.to_owned(), class["name"].as_str().unwrap_or("").to_owned())).or_default().push(dm(&own.id));
                }
            }
            if most[own.region].is_null() {
                (e["dm"], e["region"]) = (dm(&own.id).into(), ITS_NAMES[own.region].into());
                most[own.region] = e;
            }
        }
        if measured == 0 {
            return Value::Null;
        }
        json!({"sequences_measured": measured, "most_found": most.into_iter().filter(|m| !m.is_null()).collect::<Vec<_>>(),
            "stands_out": stands_out.into_iter().map(|((kind, class), of)| json!({"kind": kind, "name": class, "sequences": of})).collect::<Vec<_>>()})
    }
}

/// Entries that were found at all, the most samples first. `total` says how many there are, as only the largest are listed.
fn listed<K>(sums: HashMap<K, Sum>, most: usize, about: impl Fn(&K) -> Value) -> Value {
    let mut rows: Vec<(Value, Sum)> = sums.into_iter().filter(|s| s.1.samples > 0).map(|(k, s)| (about(&k), s)).collect();
    rows.sort_by_cached_key(|(k, s)| (std::cmp::Reverse(s.samples), fold(&k.to_string())));
    let total = rows.len();
    json!({"total": total, "list": rows.into_iter().take(most).map(|(mut row, s)| {
        (row["samples"], row["studies"]) = (s.samples.into(), s.groups.len().into());
        (row["searched_samples"], row["searched_studies"]) = (s.searched.into(), s.searched_groups.len().into());
        row
    }).collect::<Vec<_>>()})
}

/// The share of the places compared that differ, or None beyond a fifth.
fn apart(a: &[u8], b: &[u8]) -> Option<f64> {
    if a == b {
        return Some(0.0);
    }
    differ(a, b).map(|(edits, scored, _)| edits as f64 / scored.max(1) as f64)
}

fn is_like(a: &[u8], b: &[u8]) -> bool {
    apart(a, b).is_some_and(|d| d <= UNLIKE)
}

fn largest(counts: HashMap<String, usize>) -> Vec<(String, usize)> {
    let mut list: Vec<_> = counts.into_iter().collect();
    list.sort_by(|a, b| (b.1, &a.0).cmp(&(a.1, &b.0)));
    list
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_name_is_a_species_only_with_more_than_a_genus() {
        for (name, is) in [("Russula", false), ("Russula sp.", false), ("Agaricales", false), ("Russula sp. 'IN01'", true), ("Russula \"sp-IN01\"", true), ("Russula emetica", true)] {
            assert_eq!(is_species(name), is, "{name}");
        }
        assert_eq!(key("Russula \"sp-IN01\""), key("Russula sp. 'IN01'"));
    }
}
