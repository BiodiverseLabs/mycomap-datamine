//! GenBank as a source of its own (site/edition/from_genbank.py): its fungal ITS records, and its bulk amplicon sets. A record counts as one record,
//! never as a sample, a study or reads. Its name is what its submitter wrote: it names no sequence and changes no name.

use super::*;

/// The most records and sets that a sequence's page lists, and the most matches of a search with the records of each.
pub(super) const MOST_RECORDS: usize = 200;
const MOST_SETS: usize = 50;
const MOST_NEAR: usize = 200;
const MOST_BRIEF: usize = 5;
/// What a list of matches or links says of a record. Its own list on a sequence's page has everything.
const BRIEF: [&str; 10] = ["id", "name", "url", "kind", "voucher", "isolate", "strain", "country", "flags", "specimen"];

pub(super) const RECORDS: [&str; 5] = [linked::ASIDE[0], linked::ASIDE[1], linked::ASIDE[2],
    "select region, number, records, environmental, records_with_both, environmental_with_both from held limit 1", "select one, two, records, environmental, on_mycomap from pair limit 1"];

/// A whole sequence of GenBank's records, and how many have it. Environmental records are counted apart from all others everywhere.
#[derive(Clone, Copy, Default)]
pub(super) struct On {
    pub number: usize,
    pub records: usize,
    pub environmental: usize,
    /// Those that hold a whole ITS1 and a whole ITS2.
    pub both: usize,
    pub environmental_both: usize,
}

/// A sequence of the other region, and the records that hold both.
#[derive(Clone, Copy, Default)]
pub(super) struct Pair {
    pub number: usize,
    pub records: usize,
    pub environmental: usize,
    /// Those of specimens that MycoMap has too.
    pub on_mycomap: usize,
}

fn in_brief(r: &Value) -> Value {
    let r = r.as_object().expect("facts are an object");
    BRIEF.iter().filter_map(|k| r.get(*k).map(|v| ((*k).to_owned(), v.clone()))).collect::<Map<_, _>>().into()
}

fn facts_in(texts: Vec<String>) -> Vec<Value> {
    texts.iter().map(|t| serde_json::from_str(t).expect("facts are JSON")).collect()
}

impl Edition {
    /// A whole sequence among GenBank's records. None for one that they don't have, or only cut short.
    pub(super) fn on_genbank(&self, region: usize, id: &[u8; 32]) -> Result<Option<On>, Refusal> {
        if self.genbank.is_none() {
            return Ok(None);
        }
        Ok(self.with(|db| db.prepare_cached("select h.number, h.records, h.environmental, h.records_with_both, h.environmental_with_both
                from gb.sequence s join gb.held h on h.region = s.region and h.number = s.number where s.id = ? and s.region = ? and s.open_ends = 0")?
            .query_row(params![&id[..], region + 1], |r| Ok(On { number: r.get(0)?, records: r.get(1)?, environmental: r.get(2)?, both: r.get(3)?, environmental_both: r.get(4)? })).optional())?)
    }

    /// What was read in one record with this sequence, that of the most records first.
    pub(super) fn genbank_pairs(&self, region: usize, number: usize) -> Result<Vec<Pair>, Refusal> {
        let (this, other) = if region == 0 { ("one", "two") } else { ("two", "one") };
        Ok(self.with(|db| db.prepare_cached(&format!("select {other}, records, environmental, on_mycomap from gb.pair where {this} = ? order by records desc, environmental desc, {other}"))?
            .query_map([number], |r| Ok(Pair { number: r.get(0)?, records: r.get(1)?, environmental: r.get(2)?, on_mycomap: r.get(3)? }))?.collect())?)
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
        Ok(facts_in(found).iter().map(in_brief).collect())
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

    /// The records and sets with exactly these bases, whole or cut short there. Null when the edition doesn't have GenBank, and for 18S and 28S.
    pub(super) fn genbank_with(&self, region: usize, id: &[u8; 32], most: usize) -> Result<Value, Refusal> {
        if self.genbank.is_none() || region >= ITS {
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
            r
        }).collect();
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

    /// GenBank's sequences near a pasted one, by adjusted identity, the closest first. Null when the edition doesn't have GenBank.
    pub(super) fn genbank_near(&self, region: usize, q: &[u8], ends: u8, limit: f64) -> Result<Value, Refusal> {
        let Some(parts) = self.genbank.as_ref().filter(|_| region < ITS) else { return Ok(Value::Null) };
        let mut found: Vec<(usize, Close)> = search_adjusted_parts(&parts[region], q, ends, limit).into_iter().map(|c| (GENBANK, c)).collect();
        if let Some(sets) = &self.genbank_sets {
            found.extend(search_adjusted_parts(&sets[region], q, ends, limit).into_iter().map(|c| (GENBANK_SETS, c)));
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
        Ok(json!({"total": told.len(), "matches": list}))
    }
}
