//! What repeats among MycoMap's sequenced specimens (site/edition/verified.py): the dominant and verified secondary variants, and other DNA that comes back
//! in the specimens of one species. MycoMap.org says which sequences a species has now, so the counting per species is done here, by that program's rule.

use super::*;

/// Two finds with the same DNA are apart unless one well may explain both: the same run, and the same plate or the same place on another.
type Wells = Vec<(String, Vec<(String, String)>)>;
/// A region, a secondary variant and a dominant one
type Pair<'a> = (usize, &'a [u8], &'a [u8]);
/// A dominant variant, in how many specimens it is beside the secondary one, and how many percent they differ
type Beside<'a> = (&'a [u8], usize, Option<f64>);
const FAR: f64 = 0.35;
const CHANCE: f64 = 0.001;
pub const MOST_TAGS: usize = 200;
pub const MOST_OF_A_SPECIES: usize = 3000;

struct Other {
    specimen: String,
    wells: Wells,
    ids: Value,
    differs: Option<f64>,
    joined: bool,
}

fn apart(a: &Wells, b: &Wells) -> bool {
    a.iter().any(|(run, here)| b.iter().any(|(other, there)| run != other || run.is_empty() || !here.iter().any(|(plate, place)| there.iter().any(|(p, q)| !plate.is_empty() && plate == p || !place.is_empty() && place == q))))
}

/// How likely it is that `k` or more of `n` specimens have what a share `p` of all has.
fn by_chance(k: usize, n: usize, p: f64) -> f64 {
    if p >= 1.0 {
        return 1.0;
    }
    let (mut one, mut fewer) = ((n as f64 * (-p).ln_1p()).exp(), 0.0);
    for i in 0..k {
        fewer += one;
        one *= (n - i) as f64 / (i + 1) as f64 * p / (1.0 - p);
    }
    (1.0 - fewer).max(0.0)
}

fn may_be_its_own(of: &[Other], name: Option<&str>, named_by: &str, genera: &HashSet<String>) -> bool {
    let differs = of.iter().filter_map(|o| o.differs).min_by(f64::total_cmp);
    differs.is_some_and(|d| d < FAR) && named_by != "validated specimen"
        || named_by == "tentative" && name.and_then(|n| n.split(' ').next()).is_some_and(|g| genera.contains(g))
        || 2 * of.iter().filter(|o| o.joined).count() > of.len()
}

/// Whether a sequence is still of the specimen that it was of when the edition was made.
fn stays(facts: &str, specimen: &str) -> bool {
    let facts: Value = serde_json::from_str(facts).expect("facts are JSON");
    specimen_of(&facts) == specimen && !facts["flags"].as_str().unwrap_or("").to_lowercase().contains("wrong")
}

impl Edition {
    pub(super) fn has_verified(&self) -> Result<bool, Refusal> {
        Ok(self.folder.join("specimens.sqlite").exists() && self.with(|db| db.prepare("select 1 from own.sqlite_master where name = 'other_find'")?.exists([]))?)
    }

    /// The tags of MycoMap sequences, by MM number. One without any is left out, and so is one that is no longer public or was moved to another specimen today.
    pub fn tags_of(&self, ids: &[&str]) -> Result<Value, Refusal> {
        if !self.has_verified()? {
            return Err(Refusal::Missing("this edition can't say which variants are verified".into()));
        }
        type Row = (String, String, Value, String);
        let rows: Vec<Row> = self.with(|db| {
            let region = |r: &rusqlite::Row, at: usize| -> rusqlite::Result<Value> {
                Ok(r.get::<_, Option<Vec<u8>>>(at + 1)?.map(|id| Ok::<_, rusqlite::Error>(json!({"tag": r.get::<_, Option<String>>(at)?, "id": hex(&id), "specimens": r.get::<_, Option<i64>>(at + 2)?,
                    "from_dominant": r.get::<_, Option<f64>>(at + 3)?, "distinct": r.get::<_, Option<bool>>(at + 4)?.unwrap_or(false)}))).transpose()?.into())
            };
            db.prepare_cached("select t.id, t.specimen, t.species, t.tag, t.its1, t.id1, t.specimens1, t.from_dominant1, t.distinct1, t.its2, t.id2, t.specimens2, t.from_dominant2, t.distinct2, r.facts from json_each(?) j join own.tag t on t.id = j.value join record r on r.id = t.id")?
                .query_map([json!(ids).to_string()], |r| Ok((r.get(0)?, r.get(1)?, json!({"tag": r.get::<_, Option<String>>(3)?, "non_target_of": r.get::<_, Option<String>>(2)?, "ITS1": region(r, 4)?, "ITS2": region(r, 9)?}), r.get(14)?)))?.collect()
        })?;
        let tags: Map<String, Value> = rows.into_iter().filter(|(_, specimen, _, facts)| stays(facts, specimen)).map(|(id, _, mut tag, _)| {
            tag["distinct"] = json!(["ITS1", "ITS2"].iter().any(|r| tag[r]["distinct"] == true));
            (id, tag)
        }).collect();
        Ok(json!({"edition": self.name(), "tags": tags}))
    }

    /// The dominant variants of the validated specimens that some sequences are of, and the other DNA that two or more of them have. Null when the edition can't say.
    /// `belongs` says whether a name is the species'. The name of a specimen's validated record counts, because a sequence can carry an older one, or that of another
    /// specimen; for a sequence that changed since the edition was made, its new name counts too.
    pub fn specimens_dna(&self, records: &[String], belongs: impl Fn(&str) -> bool) -> Result<Value, Refusal> {
        if !self.has_verified()? {
            return Ok(Value::Null);
        }
        let facts: Vec<Value> = self.with(|db| db.prepare_cached("select r.facts from json_each(?) j join record r on r.id = j.value")?
            .query_map([json!(records).to_string()], |r| Ok(serde_json::from_str(&r.get::<_, String>(0)?).expect("facts are JSON")))?.collect())?;
        // Only a specimen validated under the name counts (Stephen, 2026-12-28), and not one that is known here by the DNA of something else in it.
        let right: Vec<&Value> = facts.iter().filter(|r| marks(r) & VALIDATED != 0 && !linked::something_else(r)).collect();
        let changed: HashSet<String> = if self.news.is_none() { HashSet::new() } else {
            self.with(|db| db.prepare_cached("select n.id from json_each(?) j join news.record n on n.id = j.value")?.query_map([json!(records).to_string()], |r| r.get(0))?.collect())?
        };
        let named: HashMap<String, String> = self.with(|db| db.prepare_cached("select n.specimen, n.name from json_each(?) j join own.specimen_name n on n.specimen = j.value")?
            .query_map([json!(right.iter().map(|r| specimen_of(r)).collect::<HashSet<_>>()).to_string()], |r| Ok((r.get(0)?, r.get(1)?)))?.collect())?;
        let (mut specimens, mut genera) = (HashSet::new(), HashSet::new());
        for r in right {
            let now = r["name"].as_str().filter(|_| r["id"].as_str().is_some_and(|id| changed.contains(id)));
            if let Some(name) = named.get(specimen_of(r)).map(String::as_str).filter(|n| belongs(n)).or(now.filter(|n| belongs(n))) {
                specimens.insert(specimen_of(r));
                genera.extend(name.split(' ').next().map(str::to_owned));
            }
        }
        let list = json!(specimens).to_string();
        let own: Vec<(usize, Vec<u8>, String, String, Option<f64>, bool)> = self.with(|db| db.prepare_cached("select v.region, v.id, v.specimen, v.tag, v.from_dominant, v.is_distinct from json_each(?) j join own.variant v on v.specimen = j.value")?
            .query_map([&list], |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?, r.get(3)?, r.get(4)?, r.get(5)?)))?.collect())?;
        let itself: HashSet<(usize, &[u8])> = own.iter().map(|v| (v.0, &v.1[..])).collect();
        let validated = own.iter().map(|v| &v.2).collect::<HashSet<_>>().len();
        let mut variants: BTreeMap<(usize, &[u8]), [usize; 2]> = BTreeMap::new();
        let mut distances: HashMap<(usize, &[u8]), (Vec<f64>, usize)> = HashMap::new();
        for (region, id, _, tag, from_dominant, distinct) in &own {
            variants.entry((*region, id)).or_default()[usize::from(tag != "dominant")] += 1;
            if tag != "dominant" {
                let of = distances.entry((*region, id)).or_default();
                of.0.extend(from_dominant);
                of.1 += usize::from(*distinct);
            }
        }
        // Beside which dominant variants each secondary one is, and how far from them. An edition from before 2026-12-30 doesn't say.
        let told = self.with(|db| db.prepare("select 1 from own.sqlite_master where name = 'beside'")?.exists([]))?;
        let mut beside: HashMap<(usize, &[u8]), Vec<Beside>> = HashMap::new();
        if told {
            let mut together: BTreeMap<Pair, usize> = BTreeMap::new();
            let mut dominant: HashMap<(usize, &str), Vec<&[u8]>> = HashMap::new();
            for (region, id, specimen, ..) in own.iter().filter(|v| v.3 == "dominant") {
                dominant.entry((*region, specimen)).or_default().push(id);
            }
            for (region, id, specimen, ..) in own.iter().filter(|v| v.3 != "dominant") {
                for d in dominant.get(&(*region, specimen)).into_iter().flatten() {
                    *together.entry((*region, id, d)).or_default() += 1;
                }
            }
            self.with(|db| {
                let mut far = db.prepare_cached("select percent from own.beside where region = ? and id = ? and dominant = ?")?;
                for ((region, id, d), specimens) in together {
                    beside.entry((region, id)).or_default().push((d, specimens, far.query_row(params![region, id, d], |r| r.get(0)).optional()?));
                }
                Ok(())
            })?;
            for of in beside.values_mut() {
                of.sort_by(|a, b| b.1.cmp(&a.1).then(a.2.unwrap_or(f64::MAX).total_cmp(&b.2.unwrap_or(f64::MAX))));
            }
        }
        let list_of = |which: usize| {
            let mut of: Vec<_> = variants.iter().filter(|(_, n)| n[which] > 0).collect();
            of.sort_by_key(|(_, n)| std::cmp::Reverse(n[which]));
            of.iter().map(|((region, id), n)| {
                let mut row = json!({"id": hex(id), "region": REGIONS[region - 1], "specimens": n[which]});
                if let Some((from, distinct)) = distances.get(&(*region, *id)).filter(|_| which == 1) {
                    let of = |best: fn(f64, f64) -> f64| from.iter().copied().reduce(best).map(|x| (x * 100.0).round() / 100.0);
                    (row["distinct_in"], row["from_dominant"]) = (json!(distinct), json!([of(f64::min), of(f64::max)]));
                    if told {
                        row["beside"] = beside.get(&(*region, *id)).into_iter().flatten().map(|(d, n, far)| json!({"id": hex(d), "specimens": n, "difference": far.map(|x| (x * 100.0).round() / 100.0)})).collect();
                    }
                }
                row
            }).collect::<Vec<_>>()
        };

        let looked_at: usize = self.with(|db| db.query_row("select specimens from own.looked_at", [], |r| r.get(0)))?;
        let mut finds: BTreeMap<(usize, Vec<u8>), Vec<Other>> = BTreeMap::new();
        self.with(|db| {
            let mut asked = db.prepare_cached("select f.region, f.id, f.specimen, f.runs, f.mm_ids, f.differs, f.joined, f.from_reads from json_each(?) j join own.other_find f on f.specimen = j.value order by f.specimen")?;
            let mut now = db.prepare_cached("select facts from record where id = ?")?;
            let mut rows = asked.query([&list])?;
            while let Some(r) = rows.next()? {
                let (specimen, before): (String, Vec<String>) = (r.get(2)?, serde_json::from_str(&r.get::<_, String>(4)?).expect("MM numbers"));
                let mut ids = Vec::new();
                for id in &before {
                    if now.query_row([id], |x| x.get::<_, String>(0)).optional()?.is_some_and(|facts| stays(&facts, &specimen)) {
                        ids.push(id);
                    }
                }
                // Without its sequences, only the reads of the well can still show it
                if ids.is_empty() && !r.get::<_, bool>(7)? {
                    continue;
                }
                finds.entry((r.get(0)?, r.get(1)?)).or_default().push(Other {
                    ids: json!(ids), specimen, wells: serde_json::from_str(&r.get::<_, String>(3)?).expect("runs and wells"), differs: r.get(5)?, joined: r.get(6)?,
                });
            }
            Ok(())
        })?;
        let mut others = Vec::new();
        for ((region, id), of) in &finds {
            if itself.contains(&(*region, &id[..])) || !of.iter().enumerate().any(|(i, a)| of[i + 1..].iter().any(|b| apart(&a.wells, &b.wells))) {
                continue;
            }
            let (everywhere, species, name, named_by): (usize, usize, String, String) = self.with(|db| db.prepare_cached("select specimens, species, name, name_from from own.other_dna where region = ? and id = ?")?
                .query_row(params![region, id], |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?, r.get(3)?))))?;
            let name = Some(name).filter(|n| !n.is_empty());
            let general = by_chance(of.len(), validated.max(of.len()), everywhere as f64 / looked_at.max(1) as f64) >= CHANCE;
            let runs = of.iter().flat_map(|o| &o.wells).filter(|w| !w.0.is_empty()).map(|w| &w.0).collect::<HashSet<_>>().len();
            others.push((may_be_its_own(of, name.as_deref(), &named_by, &genera), general, of.len(), json!({
                "id": hex(id), "region": REGIONS[region - 1], "name": name, "name_from": Some(named_by).filter(|n| !n.is_empty()), "specimens": of.len(), "runs": runs, "species": species,
                "specimens_of_all_species": everywhere, "general": general, "found_in": of.iter().map(|o| json!({"specimen": o.specimen, "mm_ids": o.ids})).collect::<Vec<_>>()})));
        }
        // The ITS1 and the ITS2 of one organism, where both are listed and one sequence or read holds both
        let listed: HashSet<String> = others.iter().map(|o| o.3["id"].as_str().expect("an ID").to_owned()).collect();
        self.with(|db| {
            for (n, (region, id)) in finds.iter().filter(|((_, id), _)| listed.contains(&hex(id))).map(|(k, _)| k).enumerate() {
                let (this, that) = if *region == 1 { ("its1", "its2") } else { ("its2", "its1") };
                let with: Vec<Vec<u8>> = db.prepare_cached(&format!("select {that} from own.other_pair where {this} = ? order by specimens desc, {that}"))?.query_map([id], |r| r.get(0))?.collect::<Result<_, _>>()?;
                others[n].3["read_with"] = with.iter().map(|i| hex(i)).filter(|i| listed.contains(i)).collect();
            }
            Ok(())
        })?;
        others.sort_by_key(|o| (o.1, std::cmp::Reverse(o.2)));
        let part = |own: bool| others.iter().filter(|o| o.0 == own).map(|o| &o.3).collect::<Vec<_>>();
        Ok(json!({"specimens": validated, "of_all_specimens": looked_at, "dominant_variants": list_of(0), "secondary_variants": list_of(1), "non_targets": part(false), "second_copies_or_relatives": part(true)}))
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn wells(run: &str, plate: &str, place: &str) -> Wells {
        vec![(run.into(), vec![(plate.into(), place.into())])]
    }

    #[test]
    fn two_finds_are_apart_unless_one_well_may_explain_both() {
        let here = wells("run 1", "1", "A1");
        assert!(!apart(&here, &wells("run 1", "1", "H12")) && !apart(&here, &wells("run 1", "7", "A1")));
        assert!(apart(&here, &wells("run 1", "7", "H12")) && apart(&here, &wells("run 2", "1", "A1")) && apart(&wells("", "", ""), &wells("", "", "")));
    }

    #[test]
    fn chance_is_that_of_a_binomial() {
        assert!((by_chance(2, 3, 0.5) - 0.5).abs() < 1e-9 && (by_chance(1, 10, 0.1) - (1.0 - 0.9f64.powi(10))).abs() < 1e-9 && by_chance(2, 3, 1.0) == 1.0);
    }
}
