//! What repeats among MycoMap's sequenced specimens (site/edition/verified.py): the dominant and verified secondary variants, and other DNA that comes back
//! in the specimens of one species. MycoMap.org says which sequences a species has now, so the counting per species is done here, by that program's rule.

use super::*;

/// Two finds with the same DNA are apart unless one well may explain both: the same run, and the same plate or the same place on another.
type Wells = Vec<(String, Vec<(String, String)>)>;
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

impl Edition {
    fn has_verified(&self) -> Result<bool, Refusal> {
        Ok(self.folder.join("specimens.sqlite").exists() && self.with(|db| db.prepare("select 1 from own.sqlite_master where name = 'other_find'")?.exists([]))?)
    }

    /// The tags of MycoMap sequences, by MM number. One without any is left out.
    pub fn tags_of(&self, ids: &[&str]) -> Result<Value, Refusal> {
        if !self.has_verified()? {
            return Err(Refusal::Missing("this edition can't say which variants are verified".into()));
        }
        let tags: Map<String, Value> = self.with(|db| db.prepare_cached("select id, tag, its1, its2 from own.tag where id in (select value from json_each(?))")?
            .query_map([json!(ids).to_string()], |r| Ok((r.get(0)?, json!({"tag": r.get::<_, Option<String>>(1)?, "ITS1": r.get::<_, Option<String>>(2)?, "ITS2": r.get::<_, Option<String>>(3)?}))))?.collect())?;
        Ok(json!({"edition": self.name(), "tags": tags}))
    }

    /// The dominant variants of the validated specimens that some sequences are of, and the other DNA that two or more of them have. Null when the edition can't say.
    pub fn specimens_dna(&self, records: &[String]) -> Result<Value, Refusal> {
        if !self.has_verified()? {
            return Ok(Value::Null);
        }
        let facts: Vec<Value> = self.with(|db| db.prepare_cached("select r.facts from json_each(?) j join record r on r.id = j.value")?
            .query_map([json!(records).to_string()], |r| Ok(serde_json::from_str(&r.get::<_, String>(0)?).expect("facts are JSON")))?.collect())?;
        // Only a specimen validated under the name counts (Stephen, 2026-12-28), and not one that is known here by the DNA of something else in it.
        let right: Vec<&Value> = facts.iter().filter(|r| marks(r) & VALIDATED != 0 && !linked::something_else(r)).collect();
        let specimens: HashSet<&str> = right.iter().map(|r| specimen_of(r)).collect();
        let genera: HashSet<String> = right.iter().filter_map(|r| r["name"].as_str()?.split(' ').next().map(str::to_owned)).collect();
        let list = json!(specimens).to_string();
        let own: Vec<(usize, Vec<u8>, String, String)> = self.with(|db| db.prepare_cached("select v.region, v.id, v.specimen, v.tag from json_each(?) j join own.variant v on v.specimen = j.value")?
            .query_map([&list], |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?, r.get(3)?)))?.collect())?;
        let itself: HashSet<(usize, &[u8])> = own.iter().map(|v| (v.0, &v.1[..])).collect();
        let validated = own.iter().map(|v| &v.2).collect::<HashSet<_>>().len();
        let mut variants: BTreeMap<(usize, &[u8]), [usize; 2]> = BTreeMap::new();
        for (region, id, _, tag) in &own {
            variants.entry((*region, id)).or_default()[usize::from(tag != "dominant")] += 1;
        }
        let list_of = |which: usize| {
            let mut of: Vec<_> = variants.iter().filter(|(_, n)| n[which] > 0).collect();
            of.sort_by_key(|(_, n)| std::cmp::Reverse(n[which]));
            of.iter().map(|((region, id), n)| json!({"id": hex(id), "region": REGIONS[region - 1], "specimens": n[which]})).collect::<Vec<_>>()
        };

        let looked_at: usize = self.with(|db| db.query_row("select specimens from own.looked_at", [], |r| r.get(0)))?;
        let mut finds: BTreeMap<(usize, Vec<u8>), Vec<Other>> = BTreeMap::new();
        self.with(|db| {
            let mut asked = db.prepare_cached("select f.region, f.id, f.specimen, f.runs, f.mm_ids, f.differs, f.joined from json_each(?) j join own.other_find f on f.specimen = j.value order by f.specimen")?;
            let mut rows = asked.query([&list])?;
            while let Some(r) = rows.next()? {
                finds.entry((r.get(0)?, r.get(1)?)).or_default().push(Other {
                    specimen: r.get(2)?, wells: serde_json::from_str(&r.get::<_, String>(3)?).expect("runs and wells"), ids: serde_json::from_str(&r.get::<_, String>(4)?).expect("MM numbers"), differs: r.get(5)?, joined: r.get(6)?,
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
