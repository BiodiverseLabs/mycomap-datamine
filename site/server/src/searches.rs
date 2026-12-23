//! Searches that people saved to share: the pasted text and how the results were set, under an address nobody can guess.
//!
//! Nothing is saved unless someone asks for a link. The results are not saved: whoever opens the link searches again, in the edition of
//! that day, so the edition it was made with is kept beside it.

use crate::edition::{Failure, MOST_SEQUENCES};
use crate::trees::Refused;
use base64::{engine::general_purpose::URL_SAFE_NO_PAD, Engine};
use rusqlite::{params, Connection, OptionalExtension};
use serde_json::{json, Value};
use sha2::{Digest, Sha256};
use std::path::Path;
use std::sync::Mutex;

/// Most links one person makes in a day, and most text kept in all.
const MOST_A_DAY: i64 = 200;
const MOST_BYTES: i64 = 5 << 30;
const LARGEST_SETTINGS: usize = 4096;
const DAY: i64 = 24 * 60 * 60;

#[derive(Default)]
pub struct Searches(Option<Mutex<Connection>>);

fn broken(e: rusqlite::Error) -> Refused {
    eprintln!("saved searches: {e}");
    Refused(500, "failed", "Something went wrong on our side.".into())
}

impl Searches {
    pub fn open(file: &Path) -> Result<Searches, Failure> {
        let db = Connection::open(file)?;
        // `person` is only there to count how many links someone makes in a day. It is never shown.
        db.execute_batch("pragma journal_mode = wal;
            create table if not exists search (id text primary key, content blob not null unique, made integer not null, person text not null, edition text not null, sequences text not null, settings text not null);
            create index if not exists made_by on search (person, made);")?;
        Ok(Searches(Some(Mutex::new(db))))
    }

    /// Reads `DATAMINE_SEARCHES`, the file they are kept in. A file that can't be opened switches links off and nothing else.
    pub fn from_env(get: impl Fn(&str) -> Option<String>) -> (Searches, Option<String>) {
        match get("DATAMINE_SEARCHES").filter(|f| !f.is_empty()).map(|f| Self::open(Path::new(&f)).map_err(|e| format!("DATAMINE_SEARCHES: {f} can't be opened, so searches can't be shared: {e}"))) {
            None => (Searches::default(), None),
            Some(Ok(open)) => (open, None),
            Some(Err(why)) => (Searches::default(), Some(why)),
        }
    }

    fn db(&self) -> Result<std::sync::MutexGuard<'_, Connection>, Refused> {
        let db = self.0.as_ref().ok_or_else(|| Refused(503, "not_set_up", "Links to results are not switched on here yet.".into()))?;
        Ok(db.lock().unwrap_or_else(|e| e.into_inner()))
    }

    /// Saves a search and answers with its ID. The same search with the same settings has one ID.
    pub fn save(&self, person: Option<&str>, body: &[u8], edition: &str, now: i64) -> Result<Value, Refused> {
        let bad = |why: String| Refused(400, "bad_request", why);
        let mut db = self.db()?;
        let person = person.ok_or_else(|| Refused(403, "sign_in_needed", "Making a link needs a MycoMap sign-in.".into()))?;
        let ask: Value = serde_json::from_slice(body).map_err(|e| bad(format!("the request is not JSON: {e}")))?;
        let (Some(sequences), Some(_)) = (ask["sequences"].as_str(), ask["settings"].as_object()) else {
            return Err(bad("the request has sequences, as FASTA text, and settings, an object".into()));
        };
        let settings = ask["settings"].to_string();
        if settings.len() > LARGEST_SETTINGS {
            return Err(bad("the settings are too long".into()));
        }
        if sequences.trim().is_empty() || sequences.lines().filter(|l| l.trim_start().starts_with('>')).count() > MOST_SEQUENCES {
            return Err(bad(format!("a search has 1 to {MOST_SEQUENCES} sequences")));
        }
        let content = Sha256::digest(json!([edition, sequences, settings]).to_string());
        let db = db.transaction().map_err(broken)?;
        let there: Option<String> = db.query_row("select id from search where content = ?", [&content[..]], |r| r.get(0)).optional().map_err(broken)?;
        if let Some(id) = there {
            return Ok(json!({"id": id}));
        }
        let today: i64 = db.query_row("select count(*) from search where person = ? and made > ?", params![person, now - DAY], |r| r.get(0)).map_err(broken)?;
        if today >= MOST_A_DAY {
            return Err(Refused(429, "too_many", format!("You have made {MOST_A_DAY} links in a day. Try again tomorrow.")));
        }
        let bytes: i64 = db.query_row("select page_count * page_size from pragma_page_count(), pragma_page_size()", [], |r| r.get(0)).map_err(broken)?;
        if bytes >= MOST_BYTES {
            return Err(Refused(503, "full", "There is no room for more links right now.".into()));
        }
        let mut random = [0u8; 12];
        getrandom::fill(&mut random).expect("the system gives random bytes");
        let id = URL_SAFE_NO_PAD.encode(random);
        db.execute("insert into search values (?, ?, ?, ?, ?, ?, ?)", params![id, &content[..], now, person, edition, sequences, settings]).map_err(broken)?;
        db.commit().map_err(broken)?;
        Ok(json!({"id": id}))
    }

    /// A saved search. `current` is the edition that the results will come from now.
    pub fn find(&self, id: &str, current: &str) -> Result<Value, Refused> {
        self.db()?.query_row("select made, edition, sequences, settings from search where id = ?", [id], |r| {
            let settings: String = r.get(3)?;
            Ok(json!({"id": id, "made": r.get::<_, i64>(0)?, "edition": r.get::<_, String>(1)?, "current_edition": current, "sequences": r.get::<_, String>(2)?,
                "settings": serde_json::from_str::<Value>(&settings).unwrap_or_default()}))
        }).optional().map_err(broken)?.ok_or_else(|| Refused(404, "not_found", "No saved search has this link. Check that all of it was copied.".into()))
    }
}
