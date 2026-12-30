//! Results of searches as they were on one day, so that they can be opened again, compared and cited.
//!
//! MycoBLAST on mycomap.org keeps numbered versions of a search. DataMine's part of a version is one file here: what was found and all that its page can
//! ask for afterwards (`edition/whole.rs`), and the names that MycoMap.org had for the specimens that day. A file never changes. It needs no
//! edition to be read, because editions are deleted after some days. Anyone who was given its ID can open it, and nobody can guess one.
//!
//! mycomap.org fetches each file it wants from here and keeps a copy of its own, outside its server. That is the lasting copy: these files are not in this
//! server's daily copies. A result that nobody has opened is deleted after 90 days.
//!
//! A result that someone chose to cite on DataMine's own search page is never deleted. It is in a file of its own beside the others, which is in the
//! daily copies (`deploy/backup.py`), and its page is /cited/<ID>.
//!
//! The results of a search that has a link (`searches.rs`) are in that same file, as numbered versions of the search: so that a link opens what was found
//! when it was made, and can be cited too (Stephen, 2026-12-30). A version has one file for each sequence of the search. It never changes, and no version
//! takes the place of another.

use crate::current::{asked_as, is_sequence};
use crate::edition::distances::flagged;
use crate::edition::Failure;
use crate::searches::broken;
use crate::trees::Refused;
use base64::{engine::general_purpose::URL_SAFE_NO_PAD, Engine};
use flate2::{read::GzDecoder, write::GzEncoder, Compression};
use rusqlite::{params, Connection, OptionalExtension};
use serde_json::{json, Value};
use sha2::{Digest, Sha256};
use std::collections::{BTreeSet, HashMap, HashSet};
use std::io::{Read, Write};
use std::path::Path;
use std::sync::{Mutex, MutexGuard};

/// Most results saved for one person in a day, and most bytes kept in all.
const MOST_A_DAY: i64 = 500;
const MOST_BYTES: i64 = 10 << 30;
/// The same for cited results. There are fewer, because each stays for good and is in every daily copy.
const MOST_CITED_A_DAY: i64 = 50;
const MOST_CITED_BYTES: i64 = 4 << 30;
/// Most results kept with links for one person in a day, each sequence of a search counted, and most versions of one search.
const MOST_KEPT_A_DAY: i64 = 300;
const MOST_VERSIONS: i64 = 50;
const DAY: i64 = 24 * 60 * 60;
const UNOPENED: i64 = 90 * DAY;

#[derive(Default)]
pub struct Results(Option<Mutex<Connection>>);

pub fn unpack(packed: &[u8]) -> Result<Vec<u8>, Refused> {
    let mut file = Vec::new();
    GzDecoder::new(packed).read_to_end(&mut file).map_err(|e| {
        eprintln!("saved results: {e}");
        Refused(500, "failed", "Something went wrong on our side.".into())
    })?;
    Ok(file)
}

/// A result as it is kept: the SHA-256 of its text, how long that is, and the text packed with gzip.
fn pack(result: &Value) -> (String, usize, Vec<u8>) {
    let file = result.to_string();
    let sha256 = Sha256::digest(&file).iter().map(|b| format!("{b:02x}")).collect();
    let mut packing = GzEncoder::new(Vec::new(), Compression::best());
    let packed = packing.write_all(file.as_bytes()).and_then(|()| packing.finish()).expect("memory takes what is written to it");
    (sha256, file.len(), packed)
}

/// Refuses once the file that is copied every day is full.
fn room_to_cite(db: &Connection) -> Result<(), Refused> {
    let bytes: i64 = db.query_row("select (select coalesce(sum(length(file)), 0) from cited.citation) + (select coalesce(sum(length(file)), 0) from cited.version)", [], |r| r.get(0)).map_err(broken)?;
    if bytes >= MOST_CITED_BYTES {
        return Err(Refused(503, "full", "There is no room for more cited results right now.".into()));
    }
    Ok(())
}

/// A specimen's record on one match, with what decides whether the page shows it.
struct Record<'a> {
    id: &'a str,
    specimen: &'a str,
    validated: bool,
    flags: &'a str,
    /// MycoMap.org had it that day, and whether it was in its trash.
    live: bool,
    gone: bool,
}

/// How many matches the search page says there are when it opens a result: in the modern view, with nothing else changed. The ITS1 and the ITS2 that the
/// same specimen has are one match there, and records that are not validated, are non-targets or come from the wrong specimen don't count. It has to go by
/// the rules of web/assets/live.js, and of `seen` and `join` in search.js. `names` is what `Current::about_search` answers.
pub fn matches_shown(search: &Value, names: &Value) -> usize {
    fn list(v: &Value) -> &[Value] { v.as_array().map_or(&[], Vec::as_slice) }
    fn text<'a>(v: &'a Value, field: &str) -> &'a str { v[field].as_str().unwrap_or("") }
    let pieces = list(&search["pieces"]);
    // By region and match.
    let mut records: Vec<Vec<Vec<Record>>> = pieces.iter().map(|p| list(&p["matches"]).iter().map(|m| list(&m["vouchers"]).iter().map(|v| {
        let (id, observation) = (text(v, "id"), text(v, "observation"));
        let specimen = [text(v, "specimen"), observation, id].into_iter().find(|x| !x.is_empty()).unwrap_or("");
        let mut r = Record { id, specimen, validated: v["validated"] == true, flags: text(v, "flags"), live: false, gone: false };
        if is_sequence(id) {
            let reads = list(&names["found"][asked_as(id, observation)]);
            let any = |standing: &str| reads.iter().any(|r| r["standing"] == standing);
            r.validated = any("validated") || r.validated && !any("rejected");
            if let Some(own) = reads.iter().find(|r| r["record"] == id) {
                (r.flags, r.live, r.gone) = (text(own, "flags"), true, own["trashed"] == true);
            }
        }
        r
    }).collect()).collect()).collect();
    // One validated record of a specimen validates the ones linked to it.
    let good: HashSet<&str> = records.iter().flatten().flatten().filter(|r| r.live && r.validated).map(|r| r.specimen).collect();
    for r in records.iter_mut().flatten() {
        r.retain(|r| !r.gone && (!is_sequence(r.id) || (r.validated || good.contains(r.specimen)) && !flagged(r.flags)));
    }
    // Which matches are left in each region, and how many more there are than the closest ones that were listed.
    let left: Vec<Vec<usize>> = pieces.iter().zip(&records).map(|(p, records)| {
        list(&p["matches"]).iter().enumerate().filter(|(i, m)| m["samples"].as_u64() > Some(0) || !records[*i].is_empty() || m["set_aside"].is_object()).map(|x| x.0).collect()
    }).collect();
    let more = |p: usize| (pieces[p]["total"].as_u64().unwrap_or(0) as usize).saturating_sub(list(&pieces[p]["matches"]).len());
    let its: Vec<usize> = (0..pieces.len()).filter(|p| ["ITS1", "ITS2"].contains(&text(&pieces[*p], "region"))).collect();
    if its.len() < 2 || ["unplaced", "conflict", "joined"].contains(&text(search, "status")) {
        return (0..pieces.len()).map(|p| left[p].len() + more(p)).max().unwrap_or(0);
    }
    // What each record has of both regions, the closest match first.
    let mut ties: HashMap<&str, [Option<usize>; 2]> = HashMap::new();
    for (side, p) in its.iter().enumerate() {
        for i in &left[*p] {
            for r in &records[*p][*i] {
                ties.entry(r.id).or_default()[side].get_or_insert(*i);
            }
        }
    }
    let mut lines: BTreeSet<[Option<usize>; 2]> = ties.into_values().collect();
    let used: HashSet<(usize, usize)> = lines.iter().flat_map(|line| (0..2).filter_map(|side| Some((side, line[side]?)))).collect();
    for (side, p) in its.iter().enumerate() {
        for i in left[*p].iter().filter(|i| !used.contains(&(side, **i))) {
            let mut alone = [None; 2];
            alone[side] = Some(*i);
            lines.insert(alone);
        }
    }
    lines.len() + its.iter().map(|p| more(*p)).sum::<usize>()
}

impl Results {
    pub fn open(file: &Path) -> Result<Results, Failure> {
        let db = Connection::open(file)?;
        // `person` is only there to count how many results someone saves in a day. It is never shown.
        db.execute_batch("pragma journal_mode = wal;
            create table if not exists result (id text primary key, made integer not null, person text not null, opened integer not null default 0, sha256 text not null, file blob not null);
            create index if not exists result_by on result (person, made);
            create index if not exists result_unopened on result (made) where opened = 0;")?;
        let name = file.file_stem().ok_or("the file for saved results has no name")?.to_string_lossy();
        let cited = file.with_file_name(format!("{name}-cited.sqlite"));
        db.execute("attach database ? as cited", [cited.to_str().ok_or("the path to the saved results is not text")?])?;
        db.execute_batch("pragma cited.journal_mode = wal;
            create table if not exists cited.citation (id text primary key, made integer not null, person text not null, sha256 text not null, file blob not null);
            create index if not exists cited.citation_by on citation (person, made);
            create table if not exists cited.version (search text not null, number integer not null, place integer not null, made integer not null, person text not null, about text not null, sha256 text not null, file blob not null, primary key (search, number, place));
            create index if not exists cited.version_by on version (person, made);")?;
        Ok(Results(Some(Mutex::new(db))))
    }

    /// Reads `DATAMINE_RESULTS`, the file they are kept in. A file that can't be opened switches saving off and nothing else.
    pub fn from_env(get: impl Fn(&str) -> Option<String>) -> (Results, Option<String>) {
        match get("DATAMINE_RESULTS").filter(|f| !f.is_empty()).map(|f| Self::open(Path::new(&f)).map_err(|e| format!("DATAMINE_RESULTS: {f} can't be opened, so results can't be saved: {e}"))) {
            None => (Results::default(), None),
            Some(Ok(open)) => (open, None),
            Some(Err(why)) => (Results::default(), Some(why)),
        }
    }

    fn db(&self) -> Result<MutexGuard<'_, Connection>, Refused> {
        let db = self.0.as_ref().ok_or_else(|| Refused(503, "not_set_up", "Saving results is not switched on here yet.".into()))?;
        Ok(db.lock().unwrap_or_else(|e| e.into_inner()))
    }

    /// Refuses before the search is made. Answers with whose result it will be. `cite` says that it is to be kept for good.
    pub fn may_save<'a>(&self, person: Option<&'a str>, cite: bool, now: i64) -> Result<&'a str, Refused> {
        let db = self.db()?;
        let person = person.ok_or_else(|| Refused(403, "sign_in_needed", "Saving a result needs a MycoMap sign-in.".into()))?;
        if cite {
            let today: i64 = db.query_row("select count(*) from cited.citation where person = ? and made > ?", params![person, now - DAY], |r| r.get(0)).map_err(broken)?;
            if today >= MOST_CITED_A_DAY {
                return Err(Refused(429, "too_many", format!("You can cite {MOST_CITED_A_DAY} results in a day. Try again tomorrow.")));
            }
            room_to_cite(&db)?;
            return Ok(person);
        }
        let today: i64 = db.query_row("select count(*) from result where person = ? and made > ?", params![person, now - DAY], |r| r.get(0)).map_err(broken)?;
        if today >= MOST_A_DAY {
            return Err(Refused(429, "too_many", format!("{MOST_A_DAY} results were saved for you in a day, which is the most. Try again tomorrow.")));
        }
        let bytes: i64 = db.query_row("select (page_count - freelist_count) * page_size from pragma_page_count(), pragma_freelist_count(), pragma_page_size()", [], |r| r.get(0)).map_err(broken)?;
        if bytes >= MOST_BYTES {
            return Err(Refused(503, "full", "There is no room for more saved results right now.".into()));
        }
        Ok(person)
    }

    /// Saves a result, with the time it was made, and answers with what there is to know about it. With `cite` it is never deleted.
    pub fn save(&self, person: Option<&str>, mut result: Value, cite: bool, now: i64) -> Result<Value, Refused> {
        let person = self.may_save(person, cite, now)?;
        result["made"] = now.into();
        result["matches"] = matches_shown(&result["search"], &result["names"]).into();
        let (sha256, bytes, packed) = pack(&result);
        let mut random = [0u8; 12];
        getrandom::fill(&mut random).expect("the system gives random bytes");
        let id = URL_SAFE_NO_PAD.encode(random);
        let db = self.db()?;
        db.execute("delete from result where opened = 0 and made < ?", [now - UNOPENED]).map_err(broken)?;
        db.execute(if cite { "insert into cited.citation (id, made, person, sha256, file) values (?, ?, ?, ?, ?)" } else { "insert into result (id, made, person, sha256, file) values (?, ?, ?, ?, ?)" }, params![id, now, person, sha256, packed]).map_err(broken)?;
        Ok(json!({"id": id, "made": now, "edition": result["edition"], "difference": result["difference"], "matches": result["matches"], "sha256": sha256, "bytes": bytes, "packed_bytes": packed.len()}))
    }

    /// The SHA-256 of a saved file and the file, packed with gzip. Once opened, it is kept for good.
    pub fn find(&self, id: &str) -> Result<(String, Vec<u8>), Refused> {
        let db = self.db()?;
        let read = |from: &str| db.query_row(&format!("select sha256, file from {from} where id = ?"), [id], |r| Ok((r.get(0)?, r.get(1)?))).optional().map_err(broken);
        if let Some(cited) = read("cited.citation")? {
            return Ok(cited);
        }
        let found = read("result")?
            .ok_or_else(|| Refused(404, "not_found", "No saved result has this ID.".into()))?;
        db.execute("update result set opened = 1 where id = ? and opened = 0", [id]).map_err(broken)?;
        Ok(found)
    }

    /// The versions of a search with a link, the first one first: each with its number, when it was made, and what `keep` was told about it.
    pub fn versions(&self, search: &str) -> Result<Vec<Value>, Refused> {
        if self.0.is_none() {
            return Ok(Vec::new());
        }
        let db = self.db()?;
        let mut read = db.prepare_cached("select number, made, about from cited.version where search = ? and place = 0 order by number").map_err(broken)?;
        let rows = read.query_map([search], |r| {
            let mut version: Value = serde_json::from_str(&r.get::<_, String>(2)?).unwrap_or_default();
            (version["number"], version["made"]) = (r.get::<_, i64>(0)?.into(), r.get::<_, i64>(1)?.into());
            Ok(version)
        }).map_err(broken)?;
        rows.collect::<rusqlite::Result<_>>().map_err(broken)
    }

    /// Refuses before the work is done. `sequences` is how many the search has.
    pub fn may_keep(&self, search: &str, person: &str, sequences: usize, now: i64) -> Result<(), Refused> {
        let db = self.db()?;
        let today: i64 = db.query_row("select count(*) from cited.version where person = ? and made > ?", params![person, now - DAY], |r| r.get(0)).map_err(broken)?;
        if today + sequences as i64 > MOST_KEPT_A_DAY {
            return Err(Refused(429, "too_many", format!("Results of {MOST_KEPT_A_DAY} sequences can be kept for you in a day. Try again tomorrow.")));
        }
        let versions: i64 = db.query_row("select count(*) from cited.version where search = ? and place = 0", [search], |r| r.get(0)).map_err(broken)?;
        if versions >= MOST_VERSIONS {
            return Err(Refused(429, "too_many", format!("This search has {MOST_VERSIONS} versions, which is the most.")));
        }
        room_to_cite(&db)
    }

    /// Adds a version to a search and answers with its number: all its results, or none if something fails. It is never deleted.
    pub fn keep(&self, search: &str, person: &str, about: &Value, results: Vec<Value>, now: i64) -> Result<i64, Refused> {
        let packed: Vec<_> = results.into_iter().map(|mut result| {
            result["made"] = now.into();
            pack(&result)
        }).collect();
        let mut db = self.db()?;
        let db = db.transaction().map_err(broken)?;
        let number: i64 = db.query_row("select coalesce(max(number), 0) + 1 from cited.version where search = ?", [search], |r| r.get(0)).map_err(broken)?;
        for (place, (sha256, _, file)) in packed.into_iter().enumerate() {
            db.execute("insert into cited.version (search, number, place, made, person, about, sha256, file) values (?, ?, ?, ?, ?, ?, ?, ?)", params![search, number, place as i64, now, person, about.to_string(), sha256, file]).map_err(broken)?;
        }
        db.commit().map_err(broken)?;
        Ok(number)
    }

    /// One sequence's result in a version of a search, as `find` answers.
    pub fn kept(&self, search: &str, number: i64, place: i64) -> Result<(String, Vec<u8>), Refused> {
        self.db()?.query_row("select sha256, file from cited.version where search = ? and number = ? and place = ?", params![search, number, place], |r| Ok((r.get(0)?, r.get(1)?))).optional().map_err(broken)?
            .ok_or_else(|| Refused(404, "not_found", "This search has no such version.".into()))
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn read(id: &str, more: Value) -> Value {
        let mut r = json!({"id": id, "validated": true});
        r.as_object_mut().unwrap().extend(more.as_object().unwrap().clone());
        r
    }

    fn piece(region: &str, total: usize, matches: &[(u64, &[Value])]) -> Value {
        json!({"region": region, "total": total, "matches": matches.iter().map(|(samples, vouchers)| json!({"samples": samples, "vouchers": vouchers})).collect::<Vec<_>>()})
    }

    #[test]
    fn what_one_specimen_has_of_both_regions_is_one_match() {
        let (a, b) = (read("MM1", json!({})), read("MM2", json!({})));
        let one = piece("ITS1", 2, &[(3, &[a.clone(), b.clone()]), (1, &[])]);
        let two = piece("ITS2", 13, &[(0, &[a]), (5, &[b]), (2, &[])]);
        let count = |search: Value| matches_shown(&search, &json!({"complete": true, "found": {}}));
        assert_eq!(count(json!({"status": "placed", "pieces": [one, two]})), 14, "two pairs, one more of ITS1, one more of ITS2, and 10 that are not listed");
        assert_eq!(count(json!({"status": "unplaced", "pieces": [one, two]})), 13, "the regions stay apart, and the page opens with the one that has more");
        assert_eq!(count(json!({"status": "placed", "pieces": [one]})), 2);
        assert_eq!(count(json!({"status": "placed", "pieces": []})), 0);
    }

    #[test]
    fn a_match_that_only_what_was_set_aside_has_counts_as_the_page_shows_it() {
        let mut p = piece("ITS2", 2, &[(0, &[]), (0, &[])]);
        p["matches"][0]["set_aside"] = json!({"total": 1, "records": [{"id": "MM9"}]});
        p["matches"][1]["set_aside"] = Value::Null;
        assert_eq!(matches_shown(&json!({"status": "its", "pieces": [p]}), &json!({"found": {}})), 1);
    }

    #[test]
    fn a_match_that_only_records_left_out_have_does_not_count() {
        let count = |vouchers: &[Value], found: Value| matches_shown(&json!({"status": "placed", "pieces": [piece("ITS1", 1, &[(0, vouchers)])]}), &json!({"found": found}));
        let seen = json!({"observation": "inat:7"});
        let says = |standing: &str, flags: &str, trashed: bool| json!({"inat:7": [{"record": "MM1", "standing": standing, "flags": flags, "trashed": trashed}]});
        assert_eq!(count(&[read("MM1", json!({}))], json!({})), 1);
        assert_eq!(count(&[read("MM1", json!({"validated": false}))], json!({})), 0);
        assert_eq!(count(&[read("OP743416", json!({"validated": false}))], json!({})), 1, "a GenBank type is not MycoMap's to validate");
        assert_eq!(count(&[read("MM1", json!({"flags": "low quality, Non-target"}))], json!({})), 0);
        // What MycoMap.org said that day goes before DataMine's copy.
        assert_eq!(count(&[read("MM1", seen.clone())], says("rejected", "", false)), 0);
        assert_eq!(count(&[read("MM1", seen.clone())], says("", "", false)), 1, "it can be validated by a linked observation");
        assert_eq!(count(&[read("MM1", seen.clone())], says("validated", "", true)), 0, "in the trash");
        assert_eq!(count(&[read("MM1", seen.clone())], says("validated", "wrong specimen", false)), 0);
        assert_eq!(count(&[read("MM1", json!({"observation": "inat:7", "validated": false}))], says("validated", "", false)), 1);
        let linked = [read("MM1", json!({"observation": "inat:7", "specimen": "s"})), read("MM2", json!({"specimen": "s", "validated": false, "flags": ""}))];
        assert_eq!(count(&linked[1..], says("validated", "", false)), 0);
        assert_eq!(count(&linked, says("validated", "wrong", false)), 1, "one validated record of a specimen validates the ones linked to it");
    }
}
