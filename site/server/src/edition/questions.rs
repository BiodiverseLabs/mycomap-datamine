//! Answers to whole questions, such as "what has been sampled in Michigan", for FungAI and for scripts: totals that would otherwise
//! take many pages of a list.

use super::*;
use serde_json::Map;
use std::collections::BTreeSet;

/// What the totals of some samples are listed by, beside their settings and studies.
const TOTALLED: [&str; 6] = ["country", "state", "material_group", "material", "habitat", "host"];
/// Most entries of one list of totals.
const MOST_TOTALS: usize = 30;
const MOST_STUDIES: usize = 20;
/// Most sequences listed for a name.
const MOST_OF_NAME: usize = 50;
/// Most names listed as found.
const MOST_NAMES: usize = 60;
/// The most widespread sequences of each region that are compared with the specimens.
const WIDE: usize = 500;
/// A sequence has no specimen if none is within this share of its bases, by adjusted identity.
pub const NO_SPECIMEN_WITHIN: f64 = 0.03;

/// A sequence in many studies that no named specimen or type record comes close to.
pub struct Wide {
    region: usize,
    number: usize,
    samples: i64,
    studies: i64,
    id: [u8; 32],
    bases: Vec<u8>,
}

/// Text without capitals and accents, so that "quebec" finds Québec.
pub(super) fn fold(text: &str) -> String {
    text.trim().to_lowercase().chars().map(|c| match c {
        'á' | 'à' | 'â' | 'ä' | 'ã' => 'a',
        'é' | 'è' | 'ê' | 'ë' => 'e',
        'í' | 'ì' | 'î' | 'ï' => 'i',
        'ó' | 'ò' | 'ô' | 'ö' | 'õ' => 'o',
        'ú' | 'ù' | 'û' | 'ü' => 'u',
        'ñ' => 'n',
        'ç' => 'c',
        c => c,
    }).collect()
}

/// One spelling for a code name, as in pages/names.json: Agaricus "sp-CO01" is Agaricus sp. 'CO01'.
fn tidy(name: &str) -> String {
    match name.split_once(' ') {
        Some((genus, rest)) if rest.len() > 2 && rest.starts_with('"') && rest.ends_with('"') => {
            let code = &rest[1..rest.len() - 1];
            format!("{genus} sp. '{}'", code.strip_prefix("sp-").unwrap_or(code))
        }
        _ => name.to_owned(),
    }
}

/// Without the records named only to a genus, which don't say whose DNA it is.
fn species_among(names: BTreeSet<String>) -> Vec<String> {
    names.into_iter().filter(|n| n.contains(' ')).collect()
}

/// Samples and studies counted for each value.
#[derive(Default)]
struct Count {
    samples: usize,
    studies: HashSet<usize>,
}

fn largest_first<K: Eq + std::hash::Hash>(counts: HashMap<K, Count>, name: impl Fn(&K) -> Value) -> Value {
    let mut list: Vec<(Value, usize, usize)> = counts.iter().map(|(k, c)| (name(k), c.samples, c.studies.len())).collect();
    list.sort_by_cached_key(|x| (std::cmp::Reverse(x.1), x.0.to_string()));
    list.into_iter().take(MOST_TOTALS).map(|(name, samples, studies)| json!([name, samples, studies])).collect()
}

impl Edition {
    fn field(&self, name: &str, s: &Sample) -> Option<u32> {
        s.fields[SAMPLE_FIELDS.iter().position(|f| *f == name).expect("a field of the samples")]
    }

    fn text_of(&self, name: &str, value: Option<u32>) -> Value {
        let at = SAMPLE_FIELDS.iter().position(|f| *f == name).expect("a field of the samples");
        value.map_or(Value::Null, |v| self.values[at][v as usize].clone())
    }

    /// The samples that fit every filter, by number. A filter on material also takes its group's name.
    fn fitting(&self, only: &[(&str, &str)]) -> Vec<usize> {
        let mut tests: Vec<Box<dyn Fn(&Sample) -> bool + '_>> = Vec::new();
        for (name, wanted) in only {
            let wanted = fold(wanted);
            if *name == "study" {
                tests.push(Box::new(move |s| fold(&self.studied[s.study]) == wanted));
                continue;
            }
            let fields: Vec<(usize, HashSet<u32>)> = [*name, "material_group"].iter().take(if *name == "material" { 2 } else { 1 }).map(|f| {
                let at = SAMPLE_FIELDS.iter().position(|x| x == f).expect("a field of the samples");
                let is = |v: &Value| match v {
                    Value::Array(a) => a.iter().any(|x| x.as_str().is_some_and(|x| fold(x) == wanted)),
                    v => v.as_str().is_some_and(|x| fold(x) == wanted),
                };
                (at, (0..self.values[at].len() as u32).filter(|i| is(&self.values[at][*i as usize])).collect())
            }).collect();
            tests.push(Box::new(move |s| fields.iter().any(|(at, fit)| s.fields[*at].is_some_and(|v| fit.contains(&v)))));
        }
        (0..self.sampled.len()).filter(|n| tests.iter().all(|t| t(&self.sampled[*n]))).collect()
    }

    /// Refuses a place that is nowhere in the catalog, so that a misspelled one doesn't read as "nothing found there".
    pub(super) fn known_place(&self, only: &[(&str, &str)]) -> Result<(), Refusal> {
        for (name, wanted) in only.iter().filter(|x| ["country", "state"].contains(&x.0)) {
            let (wanted, field) = (fold(wanted), if *name == "country" { "countries" } else { "places" });
            let listed = self.studies.iter().any(|s| s[field].as_array().is_some_and(|a| a.iter().any(|p| p.as_str().is_some_and(|p| fold(p) == wanted))));
            if !listed && self.fitting(&[(name, &wanted)]).is_empty() {
                return Err(Refusal::Missing(format!("no study in the catalog has the {name} {wanted:?}. Places are full names, such as USA, Michigan or Québec")));
            }
        }
        Ok(())
    }

    /// How many samples there are in the catalog, searched or not. Known for all of it, a country or a state.
    fn cataloged(&self, only: &[(&str, &str)]) -> Value {
        if only.iter().any(|x| !["country", "state"].contains(&x.0)) {
            return Value::Null;
        }
        let wanted = |name: &str| only.iter().find(|x| x.0 == name).map(|x| fold(x.1));
        let (country, state) = (wanted("country"), wanted("state"));
        let Ok(facts) = read_json(self.folder.join("pages/facts.json")) else { return Value::Null };
        let fits = |wanted: &Option<String>, v: &Value| wanted.as_ref().is_none_or(|w| v.as_str().is_some_and(|v| fold(v) == *w));
        let samples: i64 = facts["states"].as_array().into_iter().flatten().filter(|s| fits(&country, &s[0]) && fits(&state, &s[1])).filter_map(|s| s[2].as_i64()).sum();
        let any = |wanted: &Option<String>, v: &Value| wanted.as_ref().is_none_or(|w| v.as_array().is_some_and(|a| a.iter().any(|v| v.as_str().is_some_and(|v| fold(v) == *w))));
        let studies = self.studies.iter().filter(|s| s["status"] == "ready" && any(&country, &s["countries"]) && any(&state, &s["places"])).count();
        if only.is_empty() {
            let all = &facts["regions"]["all"];
            return json!({"samples": all["samples"], "studies": all["studies"]});
        }
        // The catalog counts a sample under a state only if it names one, so a country's total is of the samples that do.
        json!({"samples": samples, "studies": studies, "with_state_only": state.is_none()})
    }

    /// How many samples fit, how many studies they are from, and the same for each place, material and so on.
    pub fn totals(&self, only: &[(&str, &str)]) -> Result<Value, Refusal> {
        self.known_place(only)?;
        let fit = self.fitting(only);
        let settings = self.settings.get_or_init(|| {
            let mut names = Listed::new();
            let of: Vec<Option<u32>> = self.with(|db| db.prepare("select json_extract(facts, '$.setting') from sample order by number")?
                .query_map([], |r| r.get::<_, Option<String>>(0))?.collect::<rusqlite::Result<Vec<_>>>())
                .expect("the edition's database answers").into_iter().map(|s| s.map(|s| names.number(s) as u32)).collect();
            (names.list, of)
        });
        let mut by = Map::new();
        for field in TOTALLED {
            let mut counts: HashMap<Option<u32>, Count> = HashMap::new();
            for n in &fit {
                let s = &self.sampled[*n];
                let c = counts.entry(self.field(field, s)).or_default();
                c.samples += 1;
                c.studies.insert(self.group[s.study]);
            }
            by.insert(field.into(), largest_first(counts, |v| self.text_of(field, *v)));
        }
        let (mut set, mut studies): (HashMap<Option<u32>, Count>, HashMap<usize, usize>) = Default::default();
        for n in &fit {
            let c = set.entry(settings.1[*n]).or_default();
            c.samples += 1;
            c.studies.insert(self.group[self.sampled[*n].study]);
            *studies.entry(self.sampled[*n].study).or_default() += 1;
        }
        by.insert("setting".into(), largest_first(set, |v| v.map_or(Value::Null, |v| settings.0[v as usize].clone().into())));
        let total = self.count_studies(studies.keys().copied());
        let mut studies: Vec<_> = studies.into_iter().collect();
        studies.sort_by_key(|s| (std::cmp::Reverse(s.1), &self.studied[s.0]));
        by.insert("study".into(), studies.iter().take(MOST_STUDIES).map(|(s, n)| {
            let id = &self.studied[*s];
            json!([id, self.studies.iter().find(|x| x["id"] == id.as_str()).map(|x| &x["title"]), n])
        }).collect());
        Ok(json!({"edition": self.name(), "samples": fit.len(), "studies": total, "cataloged": self.cataloged(only), "by": by,
            "note": "Samples searched so far; cataloged counts every sample found, searched or not. A name of null means not stated. Lists hold the largest entries."}))
    }

    fn listed_names(&self) -> &Value {
        self.names.get_or_init(|| read_json(self.folder.join("pages/names.json")).unwrap_or(Value::Null))
    }

    /// The names and the totals that the home page loads. The files behind them grow with the samples, so what the page does not need at once
    /// stays here: `home_genus` gives one genus's sequences, and the samples become the spots on the map where any were checked.
    pub fn home(&self) -> &[String; 2] {
        self.home.get_or_init(|| {
            let listed = self.listed_names();
            let genera: Map<String, Value> = listed["genera"].as_object().into_iter().flatten().map(|(g, of)| (g.clone(), json!([of[0]]))).collect();
            let names = json!({"places": listed["places"], "names": listed["names"], "samples": listed["samples"], "genera": genera});
            let mut totals = read_json(self.folder.join("pages/pilot.json")).unwrap_or(Value::Null);
            if let Some(totals) = totals.as_object_mut() {
                totals.remove("samples");
                let map = SAMPLE_FIELDS.iter().position(|x| *x == "map").expect("it is a field");
                let checked: Map<String, Value> = REGIONS.iter().enumerate().filter(|(r, _)| self.has(*r)).map(|(r, region)| {
                    let with: Vec<_> = self.sampled.iter().filter(|s| s.reads[r] > 0).collect();
                    let spots: BTreeSet<u32> = with.iter().filter_map(|s| s.fields[map]).collect();
                    (region.to_string(), json!({"samples": with.len(), "spots": spots.iter().map(|v| &self.values[map][*v as usize]).collect::<Vec<_>>()}))
                }).collect();
                totals.insert("checked".into(), checked.into());
            }
            [names.to_string(), totals.to_string()]
        })
    }

    /// The public sequences identical to a specimen of one genus only: ID, region, how many studies have it, and the spots of its samples.
    pub fn home_genus(&self, genus: &str) -> Result<Value, Refusal> {
        self.listed_names()["genera"].get(genus).map(|of| of[1].clone()).ok_or_else(|| Refusal::Missing(format!("no named specimen here is of the genus {genus:?}")))
    }

    /// What specimens with a genus or species name say, and where the sequences that only they carry were found.
    pub fn about_name(&self, name: &str, only: &[(&str, &str)]) -> Result<Value, Refusal> {
        self.known_place(only)?;
        let names = self.listed_names();
        let text = name.split_whitespace().collect::<Vec<_>>().join(" ").replace(['’', '‘'], "'").replace(['“', '”'], "\"");
        let text = tidy(&text);
        let missing = || Refusal::Missing(format!("no named specimen from the USA, Canada or Mexico is called {text:?} in this edition. Names are a genus or a species, spelled as on MycoMap"));
        let first = text.split(' ').next().unwrap_or("");
        let (genus, entry) = names["genera"].as_object().into_iter().flatten().find(|(g, _)| g.eq_ignore_ascii_case(first)).ok_or_else(missing)?;
        let list = |v: &Value| v.as_array().cloned().unwrap_or_default();
        let (all_names, places) = (list(&names["names"]), list(&names["places"]));
        let species = text.contains(' ').then(|| all_names.iter().filter_map(Value::as_str).find(|n| n.eq_ignore_ascii_case(&text)).ok_or_else(missing)).transpose()?;
        let here = |p: &Value| only.iter().all(|(kind, wanted)| p[usize::from(*kind == "country")].as_str().is_some_and(|p| fold(p) == fold(wanted)));

        let (mut specimens, mut by_place, mut by_name) = (0, HashMap::<usize, i64>::new(), Vec::new());
        for (number, held) in entry[0].as_object().into_iter().flatten() {
            let called = number.parse::<usize>().ok().and_then(|n| all_names.get(n)).and_then(Value::as_str).unwrap_or("");
            if species.is_some_and(|s| s != called) {
                continue;
            }
            let mut of_name = 0;
            for pair in list(held).chunks(2) {
                let (Some(place), Some(n)) = (pair[0].as_u64(), pair.get(1).and_then(Value::as_i64)) else { continue };
                if places.get(place as usize).is_some_and(here) {
                    of_name += n;
                    *by_place.entry(place as usize).or_default() += n;
                }
            }
            if of_name > 0 {
                specimens += of_name;
                by_name.push((called, of_name));
            }
        }
        by_name.sort_by_key(|x| (std::cmp::Reverse(x.1), x.0));
        let mut by_place: Vec<_> = by_place.into_iter().collect();
        by_place.sort_by_key(|x| (std::cmp::Reverse(x.1), x.0));

        // The sequences that only this genus's specimens carry are listed with the edition. For a species, those another name shares are left out.
        let fits: HashSet<usize> = self.fitting(only).into_iter().collect();
        let (mut sequences, mut found, mut shared) = (Vec::new(), Tally::new(self), 0);
        let mut holding = HashSet::new();
        let mut under: HashMap<Vec<String>, HashSet<usize>> = HashMap::new(); // the samples that hold the DNA of a name, or of names it can't tell apart
        for listed in list(&entry[1]) {
            let region = usize::from(listed[1] == "ITS2");
            let Ok((id, _, at)) = self.look_up(listed[0].as_str().unwrap_or(""), Some(region)) else { continue };
            let named = || -> Result<BTreeSet<String>, Refusal> {
                let mut called = BTreeSet::new();
                for (_, number, _) in at.iter().filter(|a| a.0 == VOUCHERS && a.2 == 0) {
                    called.extend(self.with(|db| records_of(db, region, *number))?.iter().filter(|r| marks(r) & NAMED != 0).filter_map(|r| r["name"].as_str().map(tidy)));
                }
                Ok(called)
            };
            if let Some(species) = species {
                let called = named()?;
                if !called.contains(species) {
                    continue;
                }
                if called.len() > 1 {
                    shared += 1;
                    continue;
                }
            }
            let Some(number) = at.iter().find(|a| a.0 == SAMPLES).map(|a| a.1) else { continue };
            let there: Vec<usize> = self.samples_with(region, number)?.into_iter().map(|s| s.0).filter(|n| fits.contains(n)).collect();
            if there.is_empty() {
                continue;
            }
            let studies = self.count_studies(there.iter().map(|n| self.sampled[*n].study));
            sequences.push((studies, there.len(), hex(&id), region));
            let called = if let Some(s) = species { vec![s.to_owned()] } else { species_among(named()?) };
            under.entry(called).or_default().extend(&there);
            holding.extend(there);
        }
        holding.iter().for_each(|n| found.add(&self.sampled[*n]));
        sequences.sort_by(|a, b| (b.0, b.1, &a.2).cmp(&(a.0, a.1, &b.2)));
        let mut could = Tally::new(self);
        fits.iter().for_each(|n| could.add(&self.sampled[*n]));
        let mut studies: Vec<_> = most_first(&found.by_study);
        studies.truncate(MOST_STUDIES);
        let by = |field: &str| {
            let mut counts: HashMap<Option<u32>, Count> = HashMap::new();
            for s in holding.iter().map(|n| &self.sampled[*n]) {
                let c = counts.entry(self.field(field, s)).or_default();
                c.samples += 1;
                c.studies.insert(self.group[s.study]);
            }
            largest_first(counts, |v| self.text_of(field, *v))
        };
        let specimens_there: HashMap<&str, i64> = by_name.iter().copied().collect();
        let mut under: Vec<_> = under.into_iter().filter(|u| !u.0.is_empty()).map(|(names, samples)| {
            let studies = self.count_studies(samples.iter().map(|n| self.sampled[*n].study));
            (samples.len(), studies, names)
        }).collect();
        under.sort_by(|a, b| (b.0, b.1, &a.2).cmp(&(a.0, a.1, &b.2)));
        Ok(json!({
            "edition": self.name(), "name": species.unwrap_or(genus), "rank": if species.is_some() { "species" } else { "genus" },
            "specimens": specimens, "names": by_name.len(),
            "by_name": by_name.iter().take(200).map(|(n, c)| json!([n, c])).collect::<Vec<_>>(),
            "by_place": by_place.iter().map(|(p, n)| json!([places[*p][0], places[*p][1], n])).collect::<Vec<_>>(),
            "sequences": {"total": sequences.len(), "shared_with_other_names": shared,
                "list": sequences.iter().take(MOST_OF_NAME).map(|(studies, samples, id, region)| json!({"id": id, "region": REGIONS[*region], "samples": samples, "studies": studies})).collect::<Vec<_>>()},
            "found": {"samples": found.samples, "studies": found.studies(self), "searched": {"samples": could.samples, "studies": could.studies(self)},
                "places": most_first(&found.places).into_iter().map(|(p, n)| json!([self.places[p].0, self.places[p].1, n])).collect::<Vec<_>>(),
                "materials": most_first(&found.materials).into_iter().map(|(m, n)| json!([self.materials[m], n])).collect::<Vec<_>>(),
                "by_study": studies.into_iter().map(|(s, n)| json!([self.studied[s], n])).collect::<Vec<_>>(),
                "habitats": by("habitat"), "hosts": by("host"),
                "name_count": under.len(),
                "by_name": under.into_iter().take(MOST_NAMES).map(|(samples, studies, names)| {
                    let specimens: i64 = names.iter().filter_map(|n| specimens_there.get(n.as_str())).sum();
                    json!({"names": names, "samples": samples, "studies": studies, "specimens": specimens})
                }).collect::<Vec<_>>()},
            "note": "specimens and names come from MycoMap's named specimens, and some names are temporary codes. sequences are those that only specimens of this name carry and that a public sample holds: they are not a count of species. found counts each public sample once. Its by_name says whose DNA the samples hold, base for base: an entry with several names is DNA they share, a sample can be under several entries, and specimens are those of the names in the place asked about.",
        }))
    }

    /// For each genus, the public samples that hold a sequence only its specimens carry. Worked out once, because it reads every such sequence.
    pub fn by_genus(&self) -> &[(String, Vec<u32>)] {
        self.genera.get_or_init(|| {
            let names = self.listed_names();
            names["genera"].as_object().into_iter().flatten().filter_map(|(genus, entry)| {
                let mut held: Vec<u32> = Vec::new();
                for listed in entry[1].as_array().into_iter().flatten() {
                    let region = usize::from(listed[1] == "ITS2");
                    let Ok((_, _, at)) = self.look_up(listed[0].as_str().unwrap_or(""), Some(region)) else { continue };
                    let Some(number) = at.iter().find(|a| a.0 == SAMPLES).map(|a| a.1) else { continue };
                    held.extend(self.samples_with(region, number).ok()?.into_iter().map(|s| s.0 as u32));
                }
                held.sort_unstable();
                held.dedup();
                (!held.is_empty()).then(|| (genus.clone(), held))
            }).collect()
        })
    }

    pub fn knows_genera(&self) -> bool {
        self.genera.get().is_some()
    }

    /// The genera whose DNA is in the most of the samples that fit.
    pub fn most_found_genera(&self, only: &[(&str, &str)], limit: usize) -> Result<Value, Refusal> {
        self.known_place(only)?;
        let fits: HashSet<usize> = self.fitting(only).into_iter().collect();
        let mut list: Vec<_> = self.by_genus().iter().filter_map(|(genus, held)| {
            let there: Vec<usize> = held.iter().map(|n| *n as usize).filter(|n| fits.contains(n)).collect();
            let studies = self.count_studies(there.iter().map(|n| self.sampled[*n].study));
            (!there.is_empty()).then_some((genus, there.len(), studies))
        }).collect();
        list.sort_by_key(|x| (std::cmp::Reverse((x.1, x.2)), x.0));
        let studies = self.count_studies(fits.iter().map(|n| self.sampled[*n].study));
        Ok(json!({"edition": self.name(), "searched": {"samples": fits.len(), "studies": studies}, "total": list.len(),
            "genera": list.iter().take(limit).map(|(genus, samples, studies)| json!({"name": genus, "samples": samples, "studies": studies})).collect::<Vec<_>>(),
            "note": "The public samples that hold, base for base, a sequence that only this genus's named specimens carry. The specimens are MycoMap's from the USA, Canada and Mexico, mostly mushrooms, so molds, yeasts and other fungi few people collect are missing or too low. It is not a list of the most common fungi."}))
    }

    /// The sequences in the most studies that no named specimen or type record is close to. Worked out once, because each has to be compared
    /// with every specimen.
    pub fn without_specimen(&self) -> &[Wide] {
        self.wide.get_or_init(|| {
            let most: Vec<(usize, usize, i64, i64)> = [0, 1].iter().flat_map(|region| {
                self.with(|db| db.prepare("select number, samples, studies from summary where region = ? and studies > 1 order by studies desc, samples desc, number limit ?")?
                    .query_map(params![region + 1, WIDE], |r| Ok((*region, r.get(0)?, r.get(1)?, r.get(2)?)))?.collect::<rusqlite::Result<Vec<_>>>()).expect("the edition's database answers")
            }).collect();
            let mut wide: Vec<Wide> = most.into_iter().filter_map(|(region, number, samples, studies)| {
                let mut bases = Vec::new();
                self.samples[region].read(number, &mut bases);
                let id = identify(&dna::to_string(&bases));
                let whole = self.with(|db| db.prepare_cached("select 1 from sequence where id = ? and region = ? and collection = 1 and open_ends = 0")?.exists(params![&id[..], region + 1])).expect("the edition's database answers");
                let named = |c: &Close| self.marked(region, c.hit.id, NAMED | TYPE);
                let keep = whole && self.flagged(region, Some(number)).is_ok_and(|f| f != true) && !self.specimens_close(region, &bases, 0, NO_SPECIMEN_WITHIN).iter().any(named);
                keep.then_some(Wide { region, number, samples, studies, id, bases })
            }).collect();
            wide.sort_by_key(|w| (std::cmp::Reverse((w.studies, w.samples)), w.id));
            wide
        })
    }

    /// Whether that has been worked out. Until then a question about them would wait for it.
    pub fn knows_without_specimen(&self) -> bool {
        self.wide.get().is_some()
    }

    /// The first of them, or of those found in a place, with the closest name.
    pub fn widespread(&self, region: Option<usize>, only: &[(&str, &str)], limit: usize) -> Result<Value, Refusal> {
        self.known_place(only)?;
        let fits: Option<HashSet<usize>> = (!only.is_empty()).then(|| self.fitting(only).into_iter().collect());
        let (mut rows, mut total) = (Vec::new(), 0);
        for w in self.without_specimen().iter().filter(|w| region.is_none_or(|r| r == w.region)) {
            let held: Vec<usize> = if fits.is_some() || rows.len() < limit { self.samples_with(w.region, w.number)?.into_iter().map(|s| s.0).collect() } else { Vec::new() };
            let there = fits.as_ref().map(|f| held.iter().filter(|n| f.contains(n)).count());
            if there == Some(0) {
                continue;
            }
            total += 1;
            if rows.len() >= limit {
                continue;
            }
            let mut sum = Tally::new(self);
            held.iter().for_each(|n| sum.add(&self.sampled[*n]));
            let (names, kind) = self.near(w.region, &w.bases, 0, &HashSet::new())?;
            let short = |r: &Value| if r.is_null() { Value::Null } else { json!({"name": r["name"], "identity": r["identity"], "record": r["id"]}) };
            let [negatives, mocks]: [i64; 2] = self.with(|db| db.prepare_cached("select negatives, mocks from summary where region = ? and number = ?")?
                .query_row(params![w.region + 1, w.number], |r| Ok([r.get(0)?, r.get(1)?])))?;
            rows.push(json!({
                "id": hex(&w.id), "region": REGIONS[w.region], "samples": w.samples, "studies": w.studies, "samples_there": there,
                "places": most_first(&sum.places).into_iter().take(10).map(|(p, n)| json!([self.places[p].0, self.places[p].1, n])).collect::<Vec<_>>(),
                "place_count": sum.places.iter().filter(|n| **n > 0).count(),
                "materials": most_first(&sum.materials).into_iter().map(|(m, n)| json!([self.materials[m], n])).collect::<Vec<_>>(),
                "nearest_specimen": short(names.first().unwrap_or(&Value::Null)), "nearest_type": short(&kind),
                "negative_controls": negatives, "mock_communities": mocks,
            }));
        }
        Ok(json!({"edition": self.name(), "total": total, "compared": WIDE, "sequences": rows,
            "note": format!("Of the {WIDE} sequences of each region in the most studies, those with no named specimen or type record within 3%. It may still have a name in GenBank or UNITE that DataMine doesn't hold. Not checked for chimeras or contaminants, beyond the controls counted here.")}))
    }
}

#[cfg(test)]
mod tests {
    #[test]
    fn a_code_name_has_one_spelling() {
        assert_eq!(super::tidy("Agaricus \"sp-CO01\""), "Agaricus sp. 'CO01'");
        assert_eq!(super::tidy("Amanita \"sharkriverensis\""), "Amanita sp. 'sharkriverensis'");
        assert_eq!(super::tidy("Amanita muscaria"), "Amanita muscaria");
    }

    #[test]
    fn a_genus_alone_is_not_one_of_the_names_that_share_dna() {
        let names = ["Russula", "Russula amerorecondita", "Russula sp. 'IN01'"].map(str::to_owned);
        assert_eq!(super::species_among(names.clone().into()), names[1..]);
    }

    #[test]
    fn a_place_is_found_without_its_accents_and_capitals() {
        assert_eq!(super::fold(" QUÉBEC "), "quebec");
        assert_eq!(super::fold("Nuevo León"), "nuevo leon");
    }
}
