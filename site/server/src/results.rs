//! Results of searches as they were on one day, so that they can be opened again, compared and cited.
//!
//! MycoBLAST on mycomap.org keeps numbered versions of a search. DataMine's part of a version is one file here: what was found and all that its page can
//! ask for afterwards (`edition/whole.rs`), and the names that MycoMap.org had for the specimens that day. A file never changes. It needs no
//! edition to be read, because editions are deleted after some days. Anyone who was given its ID can open it, and nobody can guess one.
//!
//! mycomap.org fetches each file it wants from here and keeps a copy of its own, outside its server. That is the lasting copy: these files are not in this
//! server's daily copies. A result that nobody has opened is deleted after 90 days.

use crate::edition::Failure;
use crate::searches::broken;
use crate::trees::Refused;
use base64::{engine::general_purpose::URL_SAFE_NO_PAD, Engine};
use flate2::{read::GzDecoder, write::GzEncoder, Compression};
use rusqlite::{params, Connection, OptionalExtension};
use serde_json::{json, Value};
use sha2::{Digest, Sha256};
use std::io::{Read, Write};
use std::path::Path;
use std::sync::{Mutex, MutexGuard};

/// Most results saved for one person in a day, and most bytes kept in all.
const MOST_A_DAY: i64 = 500;
const MOST_BYTES: i64 = 10 << 30;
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

impl Results {
    pub fn open(file: &Path) -> Result<Results, Failure> {
        let db = Connection::open(file)?;
        // `person` is only there to count how many results someone saves in a day. It is never shown.
        db.execute_batch("pragma journal_mode = wal;
            create table if not exists result (id text primary key, made integer not null, person text not null, opened integer not null default 0, sha256 text not null, file blob not null);
            create index if not exists result_by on result (person, made);
            create index if not exists result_unopened on result (made) where opened = 0;")?;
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

    /// Refuses before the search is made. Answers with whose result it will be.
    pub fn may_save<'a>(&self, person: Option<&'a str>, now: i64) -> Result<&'a str, Refused> {
        let db = self.db()?;
        let person = person.ok_or_else(|| Refused(403, "sign_in_needed", "Saving a result needs a MycoMap sign-in.".into()))?;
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

    /// Saves a result, with the time it was made, and answers with what there is to know about it.
    pub fn save(&self, person: Option<&str>, mut result: Value, now: i64) -> Result<Value, Refused> {
        let person = self.may_save(person, now)?;
        result["made"] = now.into();
        let file = result.to_string();
        let sha256: String = Sha256::digest(&file).iter().map(|b| format!("{b:02x}")).collect();
        let mut packing = GzEncoder::new(Vec::new(), Compression::best());
        let packed = packing.write_all(file.as_bytes()).and_then(|()| packing.finish()).expect("memory takes what is written to it");
        let mut random = [0u8; 12];
        getrandom::fill(&mut random).expect("the system gives random bytes");
        let id = URL_SAFE_NO_PAD.encode(random);
        let db = self.db()?;
        db.execute("delete from result where opened = 0 and made < ?", [now - UNOPENED]).map_err(broken)?;
        db.execute("insert into result (id, made, person, sha256, file) values (?, ?, ?, ?, ?)", params![id, now, person, sha256, packed]).map_err(broken)?;
        Ok(json!({"id": id, "made": now, "edition": result["edition"], "difference": result["difference"], "sha256": sha256, "bytes": file.len(), "packed_bytes": packed.len()}))
    }

    /// The SHA-256 of a saved file and the file, packed with gzip. Once opened, it is kept for good.
    pub fn find(&self, id: &str) -> Result<(String, Vec<u8>), Refused> {
        let db = self.db()?;
        let found = db.query_row("select sha256, file from result where id = ?", [id], |r| Ok((r.get(0)?, r.get(1)?))).optional().map_err(broken)?
            .ok_or_else(|| Refused(404, "not_found", "No saved result has this ID.".into()))?;
        db.execute("update result set opened = 1 where id = ? and opened = 0", [id]).map_err(broken)?;
        Ok(found)
    }
}
