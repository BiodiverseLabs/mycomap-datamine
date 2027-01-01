//! GenBank as a source of its own (site/edition/from_genbank.py): its fungal records of ITS, 18S and 28S, and its bulk amplicon sets. A record counts as one record,
//! never as a sample, a study or reads. Its name is what its submitter wrote: it names no sequence and changes no name.

use super::*;

/// The most records and sets that a sequence's page lists, and the most matches of a search with the records of each.
pub(super) const MOST_RECORDS: usize = 200;
const MOST_SETS: usize = 50;
const MOST_NEAR: usize = 200;
const MOST_BRIEF: usize = 5;
/// What a list of matches or links says of a record. Its own list on a sequence's page has everything.
const BRIEF: [&str; 13] = ["id", "name", "url", "kind", "type", "voucher", "culture", "isolate", "strain", "country", "flags", "specimen", "current"];

pub(super) const RECORDS: [&str; 7] = [linked::ASIDE[0], linked::ASIDE[1], linked::ASIDE[2],
    "select region, number, records, environmental, records_with_both, environmental_with_both from held limit 1", "select one, two, records, environmental, on_mycomap from pair limit 1",
    "select number, name, records, environmental from name limit 1", "select name, record from named limit 1"];
pub(super) const SYNONYMY: &str = "pages/synonymy.json";

/// A whole sequence of GenBank's records, and how many have it. Environmental records are counted apart from all others everywhere.
#[derive(Clone, Copy, Default)]
pub(super) struct On {
    pub number: usize,
    pub records: usize,
    pub environmental: usize,
    /// Those that hold a whole ITS1 and a whole ITS2.
    pub both: usize,
    pub environmental_both: usize,
    pub both_of: Finds,
}

/// The same records by what they are of, because one specimen can have several. Files made before 2026-12-29 don't say, and each record stands for itself.
#[derive(Clone, Copy, Default)]
pub(super) struct Finds {
    /// Different specimens, cultures and records that don't say.
    pub all: usize,
    /// The specimens and types that the records name, and the types among them.
    pub named: Option<(usize, usize)>,
}

/// A sequence of the other region, and the records that hold both.
#[derive(Clone, Copy, Default)]
pub(super) struct Pair {
    pub number: usize,
    pub records: usize,
    pub environmental: usize,
    /// Those of specimens that MycoMap has too.
    pub on_mycomap: usize,
    pub of: Finds,
}

fn in_brief(r: &Value) -> Value {
    let r = r.as_object().expect("facts are an object");
    BRIEF.iter().filter_map(|k| r.get(*k).map(|v| ((*k).to_owned(), v.clone()))).collect::<Map<_, _>>().into()
}

fn facts_in(texts: Vec<String>) -> Vec<Value> {
    texts.iter().map(|t| serde_json::from_str(t).expect("facts are JSON")).collect()
}

/// A name as names are matched, as `key` in site/edition/synonymy.py writes it: without quotes, in small letters.
pub(super) fn key_of(name: &str) -> String {
    name.replace(['"', '\'', '‘', '’', '“', '”'], "").to_lowercase().split_whitespace().collect::<Vec<_>>().join(" ")
}

/// MycoMap.org's list of earlier names, by `key_of`. It says how a submitter's name would read there today, and names no sequence.
#[derive(Default)]
pub(super) struct Synonymy {
    current: HashMap<String, Vec<String>>,
    earlier: HashMap<String, Vec<String>>,
}

impl Synonymy {
    pub(super) fn read(page: &Value) -> Synonymy {
        let mut all = Synonymy::default();
        for (earlier, names) in page["names"].as_object().into_iter().flatten() {
            let names: Vec<String> = names.as_array().into_iter().flatten().filter_map(|n| n.as_str().map(str::to_owned)).collect();
            for n in &names {
                all.earlier.entry(key_of(n)).or_default().push(earlier.clone());
            }
            all.current.insert(earlier.clone(), names);
        }
        all
    }

    /// From MycoMap.org's longer list, {"names": [[older, current]]}.
    fn of_pairs(list: &Value) -> Synonymy {
        let mut all = Synonymy::default();
        for pair in list["names"].as_array().into_iter().flatten() {
            let (Some(earlier), Some(now)) = (pair[0].as_str().map(key_of), pair[1].as_str()) else { continue };
            if earlier != key_of(now) {
                all.earlier.entry(key_of(now)).or_default().push(earlier.clone());
                all.current.insert(earlier, vec![now.to_owned()]);
            }
        }
        all
    }
}

/// What a name is called now. The list that MycoMap.org publishes goes first, because it says when a name has become two.
fn now_called<'a>(lists: [&'a Synonymy; 2], written: &str) -> Option<&'a Vec<String>> {
    lists.into_iter().find_map(|l| l.current.get(written))
}

/// Every way to write the name that someone looks for: itself, what it is called now, and the earlier names of both. Of a genus, those of its species.
fn writings(lists: [&Synonymy; 2], name: &str) -> std::collections::BTreeSet<String> {
    let name = key_of(name);
    let within = |other: &str| other == name || other.strip_prefix(&name).is_some_and(|rest| rest.starts_with(' '));
    let now: Vec<String> = if name.contains(' ') { now_called(lists, &name).into_iter().flatten().map(|n| key_of(n)).collect() } else { Vec::new() };
    let earlier = lists.into_iter().flat_map(|l| &l.earlier).filter(|(current, _)| within(current) || now.contains(current)).flat_map(|(_, earlier)| earlier);
    // Where the two lists disagree, the record is found under the name that it is shown with.
    let earlier = earlier.filter(|e| now_called(lists, e).is_some_and(|n| n.iter().map(|n| key_of(n)).any(|n| within(&n) || now.contains(&n))));
    earlier.cloned().chain(now.iter().cloned()).chain([name.clone()]).collect()
}

impl Finds {
    /// Whether these files count what the records are of.
    pub(super) fn are_in(db: &Connection) -> rusqlite::Result<bool> {
        db.prepare("select 1 from pragma_table_info('pair') where name = 'finds'")?.exists([])
    }

    fn read(r: &rusqlite::Row, at: usize) -> rusqlite::Result<Finds> {
        Ok(Finds { all: r.get(at)?, named: r.get::<_, Option<usize>>(at + 1)?.zip(r.get(at + 2)?) })
    }
}

impl Edition {
    /// Takes MycoMap.org's longer list of earlier names, as /api/taxonomy/names there gives it.
    pub fn use_names(&self, list: &Value) {
        *self.longer_synonymy.write().expect("no thread stops while holding it") = Synonymy::of_pairs(list);
    }

    /// Adds what MycoMap calls it now, where that is another name: the specimen's own name if MycoMap has it, or else what its lists of earlier names say.
    /// The submitter's name stays as it is.
    fn with_current(&self, mut r: Value) -> Result<Value, Refusal> {
        let written = key_of(r["name"].as_str().unwrap_or(""));
        let own: Option<Value> = match r["mycomap"].as_str() {
            Some(id) => self.with(|db| db.prepare_cached("select facts from record where id = ?")?.query_row([id], |r| r.get::<_, String>(0)).optional())?
                .map(|t| serde_json::from_str(&t).expect("facts are JSON")).filter(|m| marks(m) & NAMED != 0),
            None => None,
        };
        let longer = self.longer_synonymy.read().expect("no thread stops while holding it");
        let (names, by) = match (own.as_ref().and_then(|m| m["name"].as_str()), now_called([&self.synonymy, &longer], &written)) {
            (Some(name), _) => (vec![name.to_owned()], "specimen"),
            (None, Some(names)) => (names.clone(), "list"),
            _ => return Ok(r),
        };
        if names.iter().all(|n| key_of(n) != written) {
            r["current"] = json!({"names": names, "by": by});
        }
        Ok(r)
    }

    /// GenBank's records under a name, the names that MycoMap.org files with it today, and for a genus those of its species. How many there are, and some.
    pub fn genbank_named(&self, name: &str, offset: usize, limit: usize) -> Result<Value, Refusal> {
        if self.genbank.is_none() {
            return Err(Refusal::Missing("this edition doesn't have GenBank's records".into()));
        }
        if key_of(name).len() < 3 {
            return Err(Refusal::Bad("name is a genus or a species, such as Psathyrella candolleana".into()));
        }
        let mut found: Vec<(usize, String, i64, i64)> = Vec::new();
        let written = writings([&self.synonymy, &self.longer_synonymy.read().expect("no thread stops while holding it")], name);
        for writing in written {
            // "agaricus " to "agaricus!" is every name that starts with that word, because "!" comes right after the space.
            found.extend(self.with(|db| db.prepare_cached("select number, name, records, environmental from gb.name where name = ?1 or name >= ?1 || ' ' and name < ?1 || '!'")?
                .query_map([&writing], |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?, r.get(3)?)))?.collect::<Result<Vec<_>, _>>())?);
        }
        found.sort();
        found.dedup();
        found.sort_by_key(|n| std::cmp::Reverse(n.2));
        // Records are numbered with types first and environmental ones last.
        let numbers = serde_json::to_string(&found.iter().map(|n| n.0).collect::<Vec<_>>()).expect("numbers");
        let rows: Vec<(usize, String)> = self.with(|db| db.prepare_cached("select r.number, r.facts from (select n.record from json_each(?) j cross join gb.named n on n.name = j.value order by n.record limit ? offset ?) x
                join gb.record r on r.number = x.record order by r.number")?
            .query_map(params![numbers, limit, offset], |r| Ok((r.get(0)?, r.get(1)?)))?.collect())?;
        let mut records = Vec::new();
        for (number, text) in rows {
            let mut r = self.with_current(serde_json::from_str(&text).expect("facts are JSON"))?;
            let held: Vec<(usize, usize)> = self.with(|db| db.prepare_cached("select region - 1, number from gb.link where record = ? order by region, number")?.query_map([number], |r| Ok((r.get(0)?, r.get(1)?)))?.collect())?;
            for (region, n) in held {
                let id = hex(&self.genbank_id(region, n));
                if r[REGIONS[region]].is_null() {
                    r[REGIONS[region]] = json!([]);
                }
                r[REGIONS[region]].as_array_mut().expect("a list").push(id.into());
            }
            records.push(r);
        }
        Ok(json!({"total": found.iter().map(|n| n.2).sum::<i64>(), "environmental": found.iter().map(|n| n.3).sum::<i64>(),
            "names": found.iter().take(MOST_RECORDS).map(|n| json!({"name": n.1, "records": n.2})).collect::<Vec<_>>(), "records": records}))
    }

    /// A whole sequence among GenBank's records. None for one that they don't have, or only cut short.
    pub(super) fn on_genbank(&self, region: usize, id: &[u8; 32]) -> Result<Option<On>, Refusal> {
        if self.genbank.is_none() {
            return Ok(None);
        }
        let of = if self.genbank_finds { "h.finds_with_both, h.specimens_with_both, h.types_with_both" } else { "h.records_with_both, null, null" };
        Ok(self.with(|db| db.prepare_cached(&format!("select h.number, h.records, h.environmental, h.records_with_both, h.environmental_with_both, {of}
                from gb.sequence s join gb.held h on h.region = s.region and h.number = s.number where s.id = ? and s.region = ? and s.open_ends = 0"))?
            .query_row(params![&id[..], region + 1], |r| Ok(On { number: r.get(0)?, records: r.get(1)?, environmental: r.get(2)?, both: r.get(3)?, environmental_both: r.get(4)?, both_of: Finds::read(r, 5)? })).optional())?)
    }

    /// What was read in one record with this sequence, that of the most records first.
    pub(super) fn genbank_pairs(&self, region: usize, number: usize) -> Result<Vec<Pair>, Refusal> {
        let (this, other) = if region == 0 { ("one", "two") } else { ("two", "one") };
        let of = if self.genbank_finds { "finds, specimens, types" } else { "records, null, null" };
        Ok(self.with(|db| db.prepare_cached(&format!("select {other}, records, environmental, on_mycomap, {of} from gb.pair where {this} = ? order by records desc, environmental desc, {other}"))?
            .query_map([number], |r| Ok(Pair { number: r.get(0)?, records: r.get(1)?, environmental: r.get(2)?, on_mycomap: r.get(3)?, of: Finds::read(r, 4)? }))?.collect())?)
    }

    pub(super) fn genbank_id(&self, region: usize, number: usize) -> [u8; 32] {
        let mut t = Vec::new();
        self.read(region, GENBANK, number, &mut t);
        identify(&dna::to_string(&t))
    }

    /// The first records that hold both of two whole sequences, `one` of `region` and `two` of the other.
    pub(super) fn genbank_records_of(&self, region: usize, one: &On, two: &On, most: usize) -> Result<Vec<Value>, Refusal> {
        // Going through the shorter list finds them soonest: a common ITS2 can have ten thousand records.
        let (few, many) = ((region, one), (1 - region, two));
        let (few, many) = if one.records + one.environmental <= two.records + two.environmental { (few, many) } else { (many, few) };
        let found = self.with(|db| db.prepare_cached("select r.facts from gb.link a cross join gb.link b on b.region = ? and b.number = ? and b.record = a.record cross join gb.record r on r.number = a.record
                where a.region = ? and a.number = ? order by a.record limit ?")?
            .query_map(params![many.0 + 1, many.1.number, few.0 + 1, few.1.number, most], |r| r.get(0))?.collect::<Result<Vec<String>, _>>())?;
        facts_in(found).into_iter().map(|r| Ok(in_brief(&self.with_current(r)?))).collect()
    }

    /// Where a sequence stands that no public sample and no specimen has, among GenBank's records or else in its bulk sets.
    pub(super) fn find_genbank(&self, low: &[u8], high: &[u8], region: Option<usize>) -> Result<Vec<(Vec<u8>, usize, usize, usize, u8)>, Refusal> {
        let mut found = Vec::new();
        for (collection, name, held) in [(GENBANK, "gb", &self.genbank), (GENBANK_SETS, "gbs", &self.genbank_sets)] {
            if held.is_some() {
                found.extend(self.with(|db| db.prepare_cached(&format!("select id, region - 1, number, open_ends from {name}.sequence where id between ? and ? order by id, region, open_ends"))?
                    .query_map(params![low, high], |r| Ok((r.get(0)?, r.get(1)?, collection, r.get(2)?, r.get(3)?)))?.collect::<Result<Vec<_>, _>>())?);
            }
        }
        found.retain(|r: &(Vec<u8>, usize, usize, usize, u8)| region.is_none_or(|x| x == r.1));
        found.sort_by(|a, b| (&a.0, a.1, a.2, a.4).cmp(&(&b.0, b.1, b.2, b.4)));
        Ok(found)
    }

    fn has_genbank(&self, region: usize) -> bool {
        self.genbank.is_some() && [&self.genbank, &self.genbank_sets].into_iter().flatten().any(|parts| !parts[region].0.is_empty())
    }

    /// The records and sets with exactly these bases, whole or cut short there. Null when the edition doesn't have GenBank, or not this region of it.
    pub(super) fn genbank_with(&self, region: usize, id: &[u8; 32], most: usize) -> Result<Value, Refusal> {
        if !self.has_genbank(region) {
            return Ok(Value::Null);
        }
        let key = params![&id[..], region + 1];
        let ((records, environmental), listed): ((usize, usize), Vec<(String, u8)>) = self.with(|db| Ok((
            db.prepare_cached("select coalesce(sum(records), 0), coalesce(sum(environmental), 0) from gb.sequence s join gb.held h on h.region = s.region and h.number = s.number where s.id = ? and s.region = ?")?
                .query_row(key, |r| Ok((r.get(0)?, r.get(1)?)))?,
            db.prepare_cached(&format!("select r.facts, l.open_ends from (select l.record, s.open_ends from gb.sequence s join gb.link l on l.region = s.region and l.number = s.number where s.id = ? and s.region = ?
                    order by l.record limit {most}) l join gb.record r on r.number = l.record order by l.record"))?
                .query_map(key, |r| Ok((r.get(0)?, r.get(1)?)))?.collect::<Result<_, _>>()?,
        )))?;
        let listed: Vec<Value> = listed.into_iter().map(|(text, open)| {
            let mut r: Value = serde_json::from_str(&text).expect("facts are JSON");
            r["complete"] = (open == 0).into();
            self.with_current(r)
        }).collect::<Result<_, _>>()?;
        Ok(json!({"records": records, "environmental": environmental, "listed": listed, "sets": self.genbank_sets_with(region, id, MOST_SETS)?}))
    }

    /// The bulk sets that hold these bases: how many, and the first `most`.
    fn genbank_sets_with(&self, region: usize, id: &[u8; 32], most: usize) -> Result<Value, Refusal> {
        if self.genbank_sets.is_none() {
            return Ok(Value::Null);
        }
        let sets: Vec<String> = self.with(|db| db.prepare_cached("select r.facts from gbs.record r where r.number in
                (select l.record from gbs.sequence s join gbs.link l on l.region = s.region and l.number = s.number where s.id = ? and s.region = ?) order by r.number")?
            .query_map(params![&id[..], region + 1], |r| r.get(0))?.collect())?;
        Ok(json!({"total": sets.len(), "listed": facts_in(sets.into_iter().take(most).collect())}))
    }

    /// GenBank's sequences near a pasted one, by adjusted identity, the closest first. Null when the edition doesn't have GenBank, or not this region of it.
    /// As among the public samples, all of ITS within reach are lined up, but of 18S and 28S only the closest: most of them are within reach.
    pub(super) fn genbank_near(&self, region: usize, q: &[u8], ends: u8, limit: f64) -> Result<Value, Refusal> {
        if !self.has_genbank(region) {
            return Ok(Value::Null);
        }
        let (mut found, mut far): (Vec<(usize, Close)>, Vec<(usize, usize)>) = Default::default();
        for (from, parts) in [(GENBANK, &self.genbank), (GENBANK_SETS, &self.genbank_sets)] {
            let Some(parts) = parts.as_ref().map(|p| &p[region]).filter(|p| !p.0.is_empty()) else { continue };
            let (close, rest) = if region < ITS { (search_adjusted_parts(parts, q, ends, limit), Vec::new()) } else { self.scored(region, from, q, search_parts(parts, q, ends, limit, MOST_NEAR)) };
            found.extend(close.into_iter().map(|c| (from, c)));
            far.extend(rest.into_iter().map(|(_, id)| (from, id)));
        }
        found.sort_by_key(|(from, c)| (c.score.edits, c.hit.alignment.edits, *from, c.hit.open != 0, c.hit.id));
        let (mut list, mut told, mut t) = (Vec::new(), HashSet::new(), Vec::new());
        for (from, c) in &found {
            self.read(region, *from, c.hit.id, &mut t);
            let bases = dna::to_string(&t);
            let id = identify(&bases);
            if !told.insert(id) || list.len() == MOST_NEAR {
                continue;
            }
            let mut on = self.genbank_with(region, &id, MOST_BRIEF)?;
            let records: Vec<Value> = on["listed"].as_array().expect("a list").iter().map(in_brief).collect();
            list.push(json!({"id": hex(&id), "complete": c.hit.open == 0, "differences": c.score.edits, "compared": c.score.scored, "bases": bases, "in_samples": !self.public_numbers(region, &id)?.is_empty(),
                "record_count": on["records"].take(), "environmental": on["environmental"].take(), "records": records, "sets": on["sets"]["total"].take()}));
        }
        // The rest are only counted. A sequence can be among the records and in a set.
        for (from, id) in far {
            self.read(region, from, id, &mut t);
            told.insert(identify(&dna::to_string(&t)));
        }
        Ok(json!({"total": told.len(), "matches": list}))
    }
}
