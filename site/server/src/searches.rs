//! Searches as people pasted them, each under an address nobody can guess, so that every search has a link.
//!
//! The search page saves each finished search by itself. Such a search is deleted 90 days after it was last made, unless its link was copied
//! or opened: from then on it is kept, like one that somebody asked a link for. Its results are kept from then on too, as numbered versions
//! (`results.rs`). Until there is one, whoever opens the link searches again, in the edition of that day, so the edition it was made with is
//! kept beside it.
//!
//! Anyone who was given a link can open its kept results without signing in, so that a link can be cited (Stephen, 2026-12-30). That holds for searches
//! that were saved by a page that said so. Those from before stay closed to people who have not signed in, because their page promised that.

use crate::edition::{Failure, MOST_SEQUENCES};
use crate::trees::Refused;
use base64::{engine::general_purpose::URL_SAFE_NO_PAD, Engine};
use rusqlite::{params, Connection, OptionalExtension};
use serde_json::{json, Value};
use sha2::{Digest, Sha256};
use std::path::Path;
use std::sync::Mutex;

/// Most searches saved for one person in a day, and most text kept in all.
const MOST_A_DAY: i64 = 1000;
const MOST_BYTES: i64 = 5 << 30;
const LARGEST_SETTINGS: usize = 4096;
/// The most that is stored of how a page wants the results of a search kept: a line for each of its sequences.
const LARGEST_WISH: usize = 40_000;
const DAY: i64 = 24 * 60 * 60;
/// How long a search is kept that was saved by itself and whose link nobody used.
const UNUSED: i64 = 90 * DAY;

#[derive(Default)]
pub struct Searches(Option<Mutex<Connection>>);

pub(crate) fn broken(e: rusqlite::Error) -> Refused {
    eprintln!("saved searches: {e}");
    Refused(500, "failed", "Something went wrong on our side.".into())
}

fn is_open(db: &Connection, id: &str) -> Result<bool, Refused> {
    db.query_row("select exists (select 1 from for_readers where id = ?)", [id], |r| r.get(0)).map_err(broken)
}

impl Searches {
    pub fn open(file: &Path) -> Result<Searches, Failure> {
        let db = Connection::open(file)?;
        // `person` is only there to count how many searches someone saves in a day. It is never shown.
        // `unused` holds the searches that were saved by themselves and whose link nobody has used, with the time they were last made.
        db.execute_batch("pragma journal_mode = wal;
            create table if not exists search (id text primary key, content blob not null unique, made integer not null, person text not null, edition text not null, sequences text not null, settings text not null);
            create index if not exists made_by on search (person, made);
            create table if not exists unused (id text primary key, last integer not null);
            create index if not exists unused_last on unused (last);
            create table if not exists for_readers (id text primary key);
            create table if not exists to_keep (id text primary key, wish text not null);")?;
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

    /// Saves a search and answers with its ID. The same search with the same settings has one ID. `automatic` says that nobody asked for the link,
    /// and `open` that the page told them that anyone with the link can open it.
    pub fn save(&self, person: Option<&str>, body: &[u8], edition: &str, now: i64) -> Result<Value, Refused> {
        let bad = |why: String| Refused(400, "bad_request", why);
        let mut db = self.db()?;
        let person = person.ok_or_else(|| Refused(403, "sign_in_needed", "Making a link needs a MycoMap sign-in.".into()))?;
        let ask: Value = serde_json::from_slice(body).map_err(|e| bad(format!("the request is not JSON: {e}")))?;
        let (Some(sequences), Some(_)) = (ask["sequences"].as_str(), ask["settings"].as_object()) else {
            return Err(bad("the request has sequences, as FASTA text, and settings, an object".into()));
        };
        let (settings, automatic) = (ask["settings"].to_string(), ask["automatic"] == true);
        if settings.len() > LARGEST_SETTINGS {
            return Err(bad("the settings are too long".into()));
        }
        if sequences.trim().is_empty() || sequences.lines().filter(|l| l.trim_start().starts_with('>')).count() > MOST_SEQUENCES {
            return Err(bad(format!("a search has 1 to {MOST_SEQUENCES} sequences")));
        }
        let content = Sha256::digest(json!([edition, sequences, settings]).to_string());
        let db = db.transaction().map_err(broken)?;
        let there: Option<String> = db.query_row("select id from search where content = ?", [&content[..]], |r| r.get(0)).optional().map_err(broken)?;
        // What the page would send to have these results kept, for when a reader without a sign-in is the first to open the link.
        let wish = ask["keep"].is_object().then(|| ask["keep"].to_string()).filter(|w| w.len() <= LARGEST_WISH);
        if let Some(id) = there {
            if let Some(wish) = &wish {
                db.execute("insert or replace into to_keep values (?, ?)", params![id, wish]).map_err(broken)?;
            }
            if automatic {
                db.execute("update unused set last = ? where id = ?", params![now, id]).map_err(broken)?;
            } else {
                db.execute("delete from unused where id = ?", [&id]).map_err(broken)?;
            }
            let open = is_open(&db, &id)?;
            db.commit().map_err(broken)?;
            return Ok(json!({"id": id, "open": open}));
        }
        for table in ["search", "for_readers", "to_keep"] {
            db.execute(&format!("delete from {table} where id in (select id from unused where last < ?)"), [now - UNUSED]).map_err(broken)?;
        }
        db.execute("delete from unused where last < ?", [now - UNUSED]).map_err(broken)?;
        let today: i64 = db.query_row("select count(*) from search where person = ? and made > ?", params![person, now - DAY], |r| r.get(0)).map_err(broken)?;
        if today >= MOST_A_DAY {
            return Err(Refused(429, "too_many", format!("{MOST_A_DAY} searches were saved for you in a day, which is the most. Try again tomorrow.")));
        }
        let bytes: i64 = db.query_row("select (page_count - freelist_count) * page_size from pragma_page_count(), pragma_freelist_count(), pragma_page_size()", [], |r| r.get(0)).map_err(broken)?;
        if bytes >= MOST_BYTES {
            return Err(Refused(503, "full", "There is no room for more searches right now.".into()));
        }
        let mut random = [0u8; 12];
        getrandom::fill(&mut random).expect("the system gives random bytes");
        let id = URL_SAFE_NO_PAD.encode(random);
        db.execute("insert into search values (?, ?, ?, ?, ?, ?, ?)", params![id, &content[..], now, person, edition, sequences, settings]).map_err(broken)?;
        if automatic {
            db.execute("insert into unused values (?, ?)", params![id, now]).map_err(broken)?;
        }
        if let Some(wish) = &wish {
            db.execute("insert into to_keep values (?, ?)", params![id, wish]).map_err(broken)?;
        }
        let open = ask["open"] == true;
        if open {
            db.execute("insert into for_readers values (?)", [&id]).map_err(broken)?;
        }
        db.commit().map_err(broken)?;
        Ok(json!({"id": id, "open": open}))
    }

    /// A saved search, which is kept for good once it has been opened. `current` is the edition that the results will come from now.
    pub fn find(&self, id: &str, current: &str) -> Result<Value, Refused> {
        let db = self.db()?;
        let mut found = db.query_row("select made, edition, sequences, settings from search where id = ?", [id], |r| {
            let settings: String = r.get(3)?;
            Ok(json!({"id": id, "made": r.get::<_, i64>(0)?, "edition": r.get::<_, String>(1)?, "current_edition": current, "sequences": r.get::<_, String>(2)?,
                "settings": serde_json::from_str::<Value>(&settings).unwrap_or_default()}))
        }).optional().map_err(broken)?.ok_or_else(|| Refused(404, "not_found", "No saved search has this link. Check that all of it was copied. A search whose link nobody used for 90 days is deleted.".into()))?;
        found["open"] = is_open(&db, id)?.into();
        db.execute("delete from unused where id = ?", [id]).map_err(broken)?;
        Ok(found)
    }

    /// Whether its kept results open without a sign-in.
    pub fn is_open(&self, id: &str) -> bool {
        self.db().and_then(|db| is_open(&db, id)).unwrap_or(false)
    }

    /// Who made a search, and what its page sent to have the results kept.
    pub fn for_a_reader(&self, id: &str) -> Result<(String, Value), Refused> {
        self.db()?.query_row("select person, (select wish from to_keep where to_keep.id = search.id) from search where id = ?", [id], |r| Ok((r.get(0)?, r.get::<_, Option<String>>(1)?))).optional().map_err(broken)?
            .map(|(person, wish)| (person, wish.and_then(|w| serde_json::from_str(&w).ok()).unwrap_or_default()))
            .ok_or_else(|| Refused(404, "not_found", "No saved search has this link.".into()))
    }

    /// Its sequences, as they were pasted. Asking for them to keep the results counts as using the link.
    pub fn sequences(&self, id: &str) -> Result<String, Refused> {
        Ok(self.find(id, "")?["sequences"].as_str().unwrap_or("").to_owned())
    }
}
