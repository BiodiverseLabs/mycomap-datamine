//! What the raw reads of MycoMap's specimens hold (site/edition/specimen_reads.py): the specimens' own variants, and other organisms found with them.
//! It is in no other count. A well has no facts of its own: its specimen is the one its MycoMap sequences are on now, and a well whose sequences are
//! all gone from public view shows nothing.

use super::*;
use super::linked::something_else;

pub(super) const READS: [&str; 6] = ["select id, region, number from sequence limit 1", "select region, number, name, level, kind, why from name limit 1", "select number, name, reads_from from run limit 1",
    "select number, run, observation, plate, position, kind, sequences from well limit 1", "select region, number, well, reads, belongs, standing, differs, in_consensus, stray_of, in_wells, in_controls from find limit 1",
    "select its1, its2, well, reads from pair limit 1"];
const MOST_WELLS: usize = 200;
const MOST_HOSTS: usize = 20;
const MOST_PAIRED: usize = 50;

/// One sequence in one well.
struct Find {
    specimen: String,
    belongs: String,
    stray: bool,
    counts: bool,
    run: i64,
    /// The specimen's name, if it is validated and its name counts.
    host: Option<String>,
    told: Value,
}

impl Edition {
    /// Where a sequence that only the raw reads hold stands: its ID, region, number and open ends.
    pub(super) fn find_reads(&self, low: &[u8], high: &[u8], region: Option<usize>) -> Result<Vec<(Vec<u8>, usize, usize, u8)>, Refusal> {
        if self.reads.is_none() {
            return Ok(Vec::new());
        }
        let found: Vec<(Vec<u8>, usize, usize, u8)> = self.with(|db| db.prepare_cached("select id, region - 1, number from reads.sequence where id between ? and ? order by id, region")?
            .query_map(params![low, high], |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?, 0)))?.collect())?;
        let mut kept = Vec::new();
        for row in found.into_iter().filter(|r| region.is_none_or(|x| x == r.1)) {
            if !self.finds_of(row.1, row.2)?.is_empty() {
                kept.push(row);
            }
        }
        Ok(kept)
    }

    /// The record that says which specimen a well is of: a validated one if there is one. None when none of its sequences is public now.
    /// One flagged as on the wrong specimen says nothing.
    fn record_of_well(db: &Connection, sequences: &str) -> rusqlite::Result<Option<Value>> {
        let mut one = db.prepare_cached("select facts from record where id = ?")?;
        let mut best: Option<Value> = None;
        for id in serde_json::from_str::<Vec<String>>(sequences).expect("a list of MM numbers") {
            let Some(facts) = one.query_row([id], |r| r.get::<_, String>(0)).optional()? else { continue };
            let facts: Value = serde_json::from_str(&facts).expect("facts are JSON");
            let good = |r: &Value| (!something_else(r), marks(r) & VALIDATED != 0);
            if !facts["flags"].as_str().unwrap_or("").to_lowercase().contains("wrong") && best.as_ref().is_none_or(|b| good(&facts) > good(b)) {
                best = Some(facts);
            }
        }
        Ok(best)
    }

    fn finds_of(&self, region: usize, number: usize) -> Result<Vec<Find>, Refusal> {
        type Row = (i64, String, String, Option<f64>, bool, (String, i64, i64), i64, String, String, String, String, String);
        Ok(self.with(|db| {
            let rows: Vec<Row> = db.prepare_cached("select f.reads, f.belongs, f.standing, f.differs, f.in_consensus, f.stray_of, w.run, w.plate, w.position, w.sequences, r.name, r.reads_from, f.in_wells, f.in_controls
                    from reads.find f join reads.well w on w.number = f.well join reads.run r on r.number = w.run where f.region = ? and f.number = ? order by f.standing <> 'kept', f.reads desc, f.well")?
                .query_map(params![region + 1, number], |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?, r.get(3)?, r.get(4)?, (r.get(5)?, r.get(12)?, r.get(13)?), r.get(6)?, r.get(7)?, r.get(8)?, r.get(9)?, r.get(10)?, r.get(11)?)))?.collect::<Result<_, _>>()?;
            let mut out = Vec::new();
            for (reads, belongs, standing, differs, seen, (stray, others, controls), run, plate, position, sequences, name, from) in rows {
                let Some(record) = Self::record_of_well(db, &sequences)? else { continue };
                let mut told = brief(&record);
                told["url"] = record["url"].clone();
                told["record_number"] = record["record_number"].clone();
                if something_else(&record) {
                    told["name"] = Value::Null; // the name of the other DNA, not of the specimen
                }
                for (k, v) in [("run", json!(name)), ("belongs", json!(belongs)), ("reads_from", json!(from)), ("plate", json!(plate)), ("well", json!(position)), ("reads", json!(reads)), ("evidence", json!(standing)),
                    ("percent_different", differs.map(|d| (1000.0 * d).round() / 10.0).into()), ("in_consensus", json!(seen)), ("possible_stray", json!(!stray.is_empty())),
                    ("other_wells_of_run", json!(others)), ("control_wells_of_run", json!(controls))] {
                    told[k] = v;
                }
                out.push(Find {
                    specimen: specimen_of(&record).to_owned(), belongs, stray: !stray.is_empty(), counts: standing == "kept", run,
                    host: record["name"].as_str().filter(|n| !n.is_empty() && marks(&record) & VALIDATED != 0 && marks(&record) & NAMED != 0 && !something_else(&record)).map(str::to_owned), told,
                });
            }
            Ok(out)
        })?)
    }

    /// What the raw reads of specimens say of a sequence. The specimens' own variants and what was found with them are never added up. Null when the edition can't say.
    pub(super) fn reads_with(&self, region: usize, id: &[u8; 32]) -> Result<Value, Refusal> {
        if self.reads.is_none() || region >= ITS {
            return Ok(Value::Null);
        }
        let number: Option<usize> = self.with(|db| db.prepare_cached("select number from reads.sequence where id = ? and region = ?")?.query_row(params![&id[..], region + 1], |r| r.get(0)).optional())?;
        let Some(number) = number else { return Ok(json!({"total": 0})) };
        let finds = self.finds_of(region, number)?;
        let name = self.with(|db| db.prepare_cached("select name, level, kind, why from reads.name where region = ? and number = ?")?
            .query_row(params![region + 1, number], |r| Ok(json!({"name": r.get::<_, String>(0)?, "level": r.get::<_, String>(1)?, "group": r.get::<_, String>(2)?, "why": r.get::<_, String>(3)?}))).optional())?;
        let part = |belongs: &[&str]| {
            let of: Vec<&Find> = finds.iter().filter(|f| belongs.contains(&f.belongs.as_str())).collect();
            let specimens = |keep: &dyn Fn(&Find) -> bool| of.iter().filter(|f| keep(f)).map(|f| f.specimen.as_str()).collect::<HashSet<_>>().len();
            let mut hosts: BTreeMap<&str, HashSet<&str>> = BTreeMap::new();
            for f in of.iter().filter(|f| f.counts) {
                if let Some(h) = &f.host {
                    hosts.entry(h).or_default().insert(&f.specimen);
                }
            }
            let mut hosts: Vec<(&str, usize)> = hosts.into_iter().map(|(n, s)| (n, s.len())).collect();
            hosts.sort_by_key(|h| std::cmp::Reverse(h.1));
            // Strays look just like finds, so what repeats is only what separate runs show where no other well could have given it.
            let runs = |keep: &dyn Fn(&Find) -> bool| of.iter().filter(|f| f.counts && keep(f)).map(|f| f.run).collect::<HashSet<_>>().len();
            json!({"total": of.len(), "specimens": specimens(&|f| f.counts), "doubtful_specimens": specimens(&|_| true) - specimens(&|f| f.counts), "possible_strays": specimens(&|f| f.counts && f.stray),
                "runs": runs(&|_| true), "runs_without_strays": runs(&|f| !f.stray), "hosts": hosts.iter().take(MOST_HOSTS).collect::<Vec<_>>(), "host_count": hosts.len(),
                "finds": of.iter().take(MOST_WELLS).map(|f| f.told.clone()).collect::<Vec<_>>()})
        };
        Ok(json!({"total": finds.len(), "tentative": name, "own": part(&["own"]), "found_with": part(&["other"]), "not_sorted": part(&["unclear", "unsorted"]), "read_together": self.read_together(region, number)?}))
    }

    /// The sequences of the other region that one read holds together with this one, in how many specimens. A specimen's own and other organisms are apart.
    fn read_together(&self, region: usize, number: usize) -> Result<Value, Refusal> {
        let (this, that) = if region == 0 { ("its1", "its2") } else { ("its2", "its1") };
        let other = 1 - region;
        type Row = (Vec<u8>, i64, String, String, String);
        let found = self.with(|db| {
            let rows: Vec<Row> = db.prepare_cached(&format!("select s.id, p.reads, a.belongs, b.belongs, w.sequences from reads.pair p join reads.well w on w.number = p.well
                    join reads.sequence s on s.region = ?1 and s.number = p.{that} join reads.find a on a.region = ?2 and a.number = p.{this} and a.well = p.well
                    join reads.find b on b.region = ?1 and b.number = p.{that} and b.well = p.well where p.{this} = ?3 and a.standing = 'kept' and b.standing = 'kept'"))?
                .query_map(params![other + 1, region + 1, number], |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?, r.get(3)?, r.get(4)?)))?.collect::<Result<_, _>>()?;
            let mut out: HashMap<Vec<u8>, (HashSet<String>, HashSet<String>, HashSet<String>, i64)> = HashMap::new();
            for (id, reads, one, two, sequences) in rows {
                let Some(record) = Self::record_of_well(db, &sequences)? else { continue };
                let e = out.entry(id).or_default();
                let to = if one != two { &mut e.2 } else if one == "own" { &mut e.0 } else if one == "other" { &mut e.1 } else { &mut e.2 };
                to.insert(specimen_of(&record).to_owned());
                e.3 += reads;
            }
            Ok(out)
        })?;
        let total = found.len();
        let mut list: Vec<_> = found.into_iter().map(|(id, (own, with, unclear, reads))| (own.len() + with.len() + unclear.len(), reads, id, own.len(), with.len(), unclear.len())).collect();
        list.sort_by(|a, b| b.0.cmp(&a.0).then(b.1.cmp(&a.1)).then(a.2.cmp(&b.2)));
        Ok(json!({"region": REGIONS[other], "total": total, "partners": list.iter().take(MOST_PAIRED).map(|(_, reads, id, own, with, unclear)|
            json!({"id": hex(id), "specimens_own": own, "specimens_found_with": with, "specimens_unclear": unclear, "reads": reads})).collect::<Vec<_>>()}))
    }

    /// Everything the raw reads of a specimen's wells hold, by the MM number of one of its sequences.
    pub fn reads_of(&self, id: &str) -> Result<Value, Refusal> {
        let missing = || Refusal::Missing("this edition holds no raw reads for that MycoMap sequence".into());
        if self.reads.is_none() {
            return Err(missing());
        }
        let wells: Vec<i64> = self.with(|db| db.prepare_cached("select w.number from reads.well w, json_each(w.sequences) j where j.value = ? order by w.number")?.query_map([id], |r| r.get(0))?.collect())?;
        let mut out = Vec::new();
        for well in wells {
            let row = self.with(|db| {
                let (run, plate, position, sequences): (String, String, String, String) = db.prepare_cached("select r.name, w.plate, w.position, w.sequences from reads.well w join reads.run r on r.number = w.run where w.number = ?")?
                    .query_row([well], |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?, r.get(3)?)))?;
                let Some(record) = Self::record_of_well(db, &sequences)? else { return Ok(None) };
                let mut specimen = brief(&record);
                specimen["url"] = record["url"].clone();
                let finds: Vec<Value> = db.prepare_cached("select s.id, f.region, f.reads, f.belongs, f.standing, f.differs, f.in_consensus, f.stray_of <> '', n.name, n.level, n.kind, f.in_wells, f.in_controls from reads.find f
                        join reads.sequence s on s.region = f.region and s.number = f.number left join reads.name n on n.region = f.region and n.number = f.number where f.well = ? order by f.region, f.standing <> 'kept', f.reads desc, s.id")?
                    .query_map([well], |r| Ok(json!({"id": hex(&r.get::<_, Vec<u8>>(0)?), "region": REGIONS[r.get::<_, usize>(1)? - 1], "reads": r.get::<_, i64>(2)?, "belongs": r.get::<_, String>(3)?, "evidence": r.get::<_, String>(4)?,
                        "percent_different": r.get::<_, Option<f64>>(5)?.map(|d| (1000.0 * d).round() / 10.0), "in_consensus": r.get::<_, bool>(6)?, "possible_stray": r.get::<_, bool>(7)?,
                        "tentative_name": r.get::<_, Option<String>>(8)?, "name_level": r.get::<_, Option<String>>(9)?, "group": r.get::<_, Option<String>>(10)?,
                        "other_wells_of_run": r.get::<_, i64>(11)?, "control_wells_of_run": r.get::<_, i64>(12)?})))?.collect::<Result<_, _>>()?;
                Ok(Some(json!({"run": run, "plate": plate, "well": position, "specimen": specimen, "finds": finds})))
            })?;
            out.extend(row);
        }
        if out.is_empty() { Err(missing()) } else { Ok(json!({"id": id, "edition": self.name(), "wells": out})) }
    }
}
