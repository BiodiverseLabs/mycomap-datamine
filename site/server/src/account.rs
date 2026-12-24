//! What people keep here: the keys they make for their scripts, and their background jobs.
//!
//! A key is shown once, when it is made. Only its SHA-256 is kept, so nobody can read it from this server. It opens what the keys in
//! DATAMINE_API_KEYS open, the reading part of the API, and stands for the MycoMap account of the person who made it.

use crate::edition::Failure;
use crate::trees::Refused;
use base64::{engine::general_purpose::URL_SAFE_NO_PAD, Engine};
use rusqlite::{params, Connection, OptionalExtension};
use serde_json::{json, Value};
use sha2::{Digest, Sha256};
use std::collections::HashMap;
use std::path::{Path, PathBuf};
use std::sync::mpsc::Sender;
use std::sync::{Mutex, MutexGuard, OnceLock, RwLock};
use std::time::{Duration, Instant};

const MOST_KEYS: i64 = 5;
const LONGEST_NAME: usize = 60;
/// Background jobs someone starts in a day, how long results are kept, and most bytes of results in all.
pub const JOBS_A_DAY: i64 = 5;
pub const KEEP_DAYS: i64 = 30;
const MOST_BYTES: i64 = 5 << 30;
const DAY: i64 = 24 * 60 * 60;
/// A job that was running when the server stopped starts again, but not for ever.
const MOST_TRIES: i64 = 2;

/// Who a request to the API is from.
#[derive(Clone, Debug, PartialEq)]
pub enum Caller {
    /// Signed in, in a browser: the number of their account on mycomap.org.
    Person(String),
    /// A key: whose it is. For one in DATAMINE_API_KEYS that is "server:" and its name.
    Key(String),
    Nobody,
}

impl Caller {
    /// Whose jobs these are. A person's own keys share them.
    pub fn owner(&self) -> Option<&str> {
        match self {
            Caller::Person(id) | Caller::Key(id) => Some(id),
            Caller::Nobody => None,
        }
    }
}

/// So many requests for each name, in a minute or another time.
pub struct Rate {
    most: usize,
    time: Duration,
    seen: Mutex<(Instant, HashMap<String, usize>)>,
}

impl Rate {
    pub fn new(most: usize) -> Rate {
        Rate::per(most, Duration::from_secs(60))
    }

    pub fn per(most: usize, time: Duration) -> Rate {
        Rate { most, time, seen: Mutex::new((Instant::now(), HashMap::new())) }
    }

    /// Counts one more, if there is room for it.
    pub fn allows(&self, who: &str) -> bool {
        let mut seen = self.seen.lock().expect("no thread stops while holding it");
        if seen.0.elapsed() >= self.time {
            *seen = (Instant::now(), HashMap::new());
        }
        let n = seen.1.entry(who.to_owned()).or_default();
        *n += 1;
        *n <= self.most
    }
}

/// A job as the worker needs it.
pub struct Job {
    pub id: String,
    pub kind: String,
    pub ask: String,
}

pub struct Done {
    pub rows: usize,
    pub bytes: u64,
    pub edition: String,
    pub specimens_read: Option<String>,
}

struct Store {
    db: Mutex<Connection>,
    folder: PathBuf,
    /// Whose key each hash is, so that a request never waits for the disk.
    keys: RwLock<HashMap<String, String>>,
    /// Tells the worker that there is something to do.
    wake: OnceLock<Sender<()>>,
}

#[derive(Default)]
pub struct Account(Option<Store>);

fn broken(e: rusqlite::Error) -> Refused {
    eprintln!("keys and jobs: {e}");
    Refused(500, "failed", "Something went wrong on our side.".into())
}

fn random<const N: usize>() -> String {
    let mut random = [0u8; N];
    getrandom::fill(&mut random).expect("the system gives random bytes");
    URL_SAFE_NO_PAD.encode(random)
}

fn hash(key: &str) -> String {
    Sha256::digest(key).iter().map(|b| format!("{b:02x}")).collect()
}

/// How a job is told to people. {when} makes a time of a number of seconds.
const TOLD: &str = "select id, kind, state, message, rows, bytes, edition, specimens_read, strftime('%Y-%m-%dT%H:%M:%SZ', made, 'unixepoch'), strftime('%Y-%m-%dT%H:%M:%SZ', finished, 'unixepoch'),
    strftime('%Y-%m-%dT%H:%M:%SZ', finished + 2592000, 'unixepoch'), (select count(*) from job b where b.state in ('waiting', 'running') and b.number < job.number), ask from job";

fn told(r: &rusqlite::Row) -> rusqlite::Result<Value> {
    let (id, state): (String, String) = (r.get(0)?, r.get(2)?);
    let mut ask: Value = serde_json::from_str(&r.get::<_, String>(12)?).unwrap_or_default();
    if let Some(ask) = ask.as_object_mut() {
        // The pasted sequences can be a megabyte, and whoever sent them has them.
        ask.remove("sequences");
    }
    let mut out = json!({"id": id, "kind": r.get::<_, String>(1)?, "state": state, "made": r.get::<_, String>(8)?, "request": ask});
    match state.as_str() {
        "waiting" => out["jobs_before_it"] = r.get::<_, i64>(11)?.into(),
        "failed" => out["message"] = r.get::<_, Option<String>>(3)?.into(),
        "done" => {
            out["finished"] = r.get::<_, Option<String>>(9)?.into();
            out["kept_until"] = r.get::<_, Option<String>>(10)?.into();
            out["edition"] = r.get::<_, Option<String>>(6)?.into();
            out["specimens_read"] = r.get::<_, Option<String>>(7)?.into();
            out["rows"] = r.get::<_, i64>(4)?.into();
            out["bytes"] = r.get::<_, i64>(5)?.into();
            out["results"] = format!("/api/v1/jobs/{id}/results").into();
            out["credits"] = format!("/api/v1/jobs/{id}/credits").into();
        }
        _ => {}
    }
    Ok(out)
}

impl Account {
    pub fn open(folder: &Path) -> Result<Account, Failure> {
        std::fs::create_dir_all(folder.join("results"))?;
        let db = Connection::open(folder.join("account.sqlite"))?;
        db.execute_batch("pragma journal_mode = wal;
            create table if not exists key (id text primary key, hash text not null unique, person text not null, name text not null, made integer not null);
            create table if not exists job (number integer primary key autoincrement, id text not null unique, owner text not null, made integer not null, kind text not null, ask text not null,
                state text not null, tries integer not null default 0, message text, rows integer not null default 0, bytes integer not null default 0, edition text, specimens_read text, finished integer);
            create index if not exists job_owner on job (owner, made);")?;
        db.execute("update job set state = case when tries < ?1 then 'waiting' else 'failed' end, message = 'The server stopped twice while this was running.', finished = made where state = 'running'", [MOST_TRIES])?;
        let keys = db.prepare("select hash, person from key")?.query_map([], |r| Ok((r.get(0)?, r.get(1)?)))?.collect::<rusqlite::Result<_>>()?;
        Ok(Account(Some(Store { db: Mutex::new(db), folder: folder.to_owned(), keys: RwLock::new(keys), wake: OnceLock::new() })))
    }

    /// Reads `DATAMINE_ACCOUNT`, the folder for them. A folder that can't be used switches keys and jobs off and nothing else.
    pub fn from_env(get: impl Fn(&str) -> Option<String>) -> (Account, Option<String>) {
        match get("DATAMINE_ACCOUNT").filter(|f| !f.is_empty()).map(|f| Self::open(Path::new(&f)).map_err(|e| format!("DATAMINE_ACCOUNT: {f} can't be used, so there are no keys of people's own and no background jobs: {e}"))) {
            None => (Account::default(), None),
            Some(Ok(open)) => (open, None),
            Some(Err(why)) => (Account::default(), Some(why)),
        }
    }

    pub fn is_on(&self) -> bool {
        self.0.is_some()
    }

    fn store(&self) -> Result<&Store, Refused> {
        self.0.as_ref().ok_or_else(|| Refused(503, "not_set_up", "Keys and background jobs are not switched on here yet.".into()))
    }

    fn db(&self) -> Result<MutexGuard<'_, Connection>, Refused> {
        Ok(self.store()?.db.lock().unwrap_or_else(|e| e.into_inner()))
    }

    // ------------------------------------------------------------ keys

    /// Whose key this is.
    pub fn whose(&self, key: &str) -> Option<String> {
        self.0.as_ref()?.keys.read().expect("no thread stops while holding it").get(&hash(key)).cloned()
    }

    fn person(caller: &Caller) -> Result<&str, Refused> {
        match caller {
            Caller::Person(id) => Ok(id),
            _ => Err(Refused(403, "sign_in_needed", "Keys are made and removed in a browser where you are signed in, at /downloads#keys.".into())),
        }
    }

    pub fn make_key(&self, caller: &Caller, body: &[u8], now: i64) -> Result<Value, Refused> {
        let store = self.store()?;
        let person = Self::person(caller)?;
        let ask: Value = serde_json::from_slice(body).unwrap_or_default();
        let name: String = ask["name"].as_str().unwrap_or("").chars().filter(|c| !c.is_control()).collect();
        let name = name.trim();
        if name.is_empty() || name.chars().count() > LONGEST_NAME {
            return Err(Refused(400, "bad_request", format!("Give the key a name of up to {LONGEST_NAME} letters, such as the script it is for.")));
        }
        let db = self.db()?;
        if db.query_row("select count(*) from key where person = ?", [person], |r| r.get::<_, i64>(0)).map_err(broken)? >= MOST_KEYS {
            return Err(Refused(409, "too_many", format!("You have {MOST_KEYS} keys, the most there can be. Remove one first.")));
        }
        let (id, key) = (random::<9>(), format!("dm_{}", random::<32>()));
        db.execute("insert into key values (?, ?, ?, ?, ?)", params![id, hash(&key), person, name, now]).map_err(broken)?;
        store.keys.write().expect("no thread stops while holding it").insert(hash(&key), person.to_owned());
        Ok(json!({"id": id, "name": name, "key": key}))
    }

    pub fn keys(&self, caller: &Caller) -> Result<Value, Refused> {
        let db = self.db()?;
        let list: Vec<Value> = db.prepare("select id, name, strftime('%Y-%m-%dT%H:%M:%SZ', made, 'unixepoch') from key where person = ? order by made, rowid").and_then(|mut q| {
            q.query_map([Self::person(caller).unwrap_or("")], |r| Ok(json!({"id": r.get::<_, String>(0)?, "name": r.get::<_, String>(1)?, "made": r.get::<_, String>(2)?})))?.collect()
        }).map_err(broken)?;
        Self::person(caller)?;
        Ok(json!({"keys": list, "most": MOST_KEYS}))
    }

    pub fn remove_key(&self, caller: &Caller, id: &str) -> Result<Value, Refused> {
        let store = self.store()?;
        let person = Self::person(caller)?;
        let removed: Option<String> = self.db()?.query_row("delete from key where id = ? and person = ? returning hash", params![id, person], |r| r.get(0)).optional().map_err(broken)?;
        let hash = removed.ok_or_else(|| Refused(404, "not_found", "You have no such key.".into()))?;
        store.keys.write().expect("no thread stops while holding it").remove(&hash);
        Ok(json!({"removed": id}))
    }

    // ------------------------------------------------------------ jobs

    fn owner(caller: &Caller) -> Result<&str, Refused> {
        caller.owner().ok_or_else(|| Refused(401, "key_needed", "Background jobs need a key. Make one at /downloads#keys, and send it as Authorization: Bearer …".into()))
    }

    /// Keeps a job for the worker. Its request was checked already.
    pub fn add_job(&self, caller: &Caller, kind: &str, ask: &Value, now: i64) -> Result<Value, Refused> {
        let store = self.store()?;
        let owner = Self::owner(caller)?;
        let id = random::<12>();
        {
            let mut db = self.db()?;
            let db = db.transaction().map_err(broken)?;
            // One that failed doesn't count, and one that was removed does.
            let today: i64 = db.query_row("select count(*) from job where owner = ? and made > ? and state <> 'failed'", params![owner, now - DAY], |r| r.get(0)).map_err(broken)?;
            if today >= JOBS_A_DAY {
                return Err(Refused(429, "too_many", format!("You have started {JOBS_A_DAY} jobs in a day. Try again tomorrow.")));
            }
            if db.query_row("select total(bytes) from job", [], |r| r.get::<_, f64>(0)).map_err(broken)? as i64 >= MOST_BYTES {
                return Err(Refused(503, "full", "There is no room for more results right now. Try again in a few days.".into()));
            }
            db.execute("insert into job (id, owner, made, kind, ask, state) values (?, ?, ?, ?, ?, 'waiting')", params![id, owner, now, kind, ask.to_string()]).map_err(broken)?;
            db.commit().map_err(broken)?;
        }
        if let Some(wake) = store.wake.get() {
            let _ = wake.send(());
        }
        self.job(caller, &id)
    }

    pub fn jobs(&self, caller: &Caller) -> Result<Value, Refused> {
        let db = self.db()?;
        let owner = Self::owner(caller)?;
        let list: Vec<Value> = db.prepare(&format!("{TOLD} where owner = ? and state <> 'removed' order by number desc")).and_then(|mut q| q.query_map([owner], told)?.collect()).map_err(broken)?;
        Ok(json!({"jobs": list, "a_day": JOBS_A_DAY, "kept_days": KEEP_DAYS}))
    }

    pub fn job(&self, caller: &Caller, id: &str) -> Result<Value, Refused> {
        let db = self.db()?;
        db.query_row(&format!("{TOLD} where owner = ? and id = ? and state <> 'removed'"), params![Self::owner(caller)?, id], told).optional().map_err(broken)?
            .ok_or_else(|| Refused(404, "not_found", format!("You have no such job. Results are kept for {KEEP_DAYS} days.")))
    }

    /// Removes a job and its results. One that is running stops at its next step.
    pub fn remove_job(&self, caller: &Caller, id: &str) -> Result<Value, Refused> {
        self.job(caller, id)?;
        self.db()?.execute("update job set state = 'removed', bytes = 0, ask = '{}' where id = ?", [id]).map_err(broken)?;
        self.delete_files(id);
        Ok(json!({"removed": id}))
    }

    /// Where a finished job's results are, and the name they are downloaded under.
    pub fn results(&self, caller: &Caller, id: &str) -> Result<(PathBuf, String), Refused> {
        let job = self.job(caller, id)?;
        if job["state"] != "done" {
            return Err(Refused(409, "not_done", format!("This job is not done: its state is {}.", job["state"].as_str().unwrap_or("unknown"))));
        }
        let ending = if job["request"]["format"] == "fasta" { "fasta.gz" } else { "tsv.gz" };
        Ok((self.file(id, "results"), format!("datamine-{}-{id}.{ending}", job["edition"].as_str().unwrap_or("edition"))))
    }

    /// A file of a job. `id` is one that this server made.
    pub fn file(&self, id: &str, what: &str) -> PathBuf {
        self.0.as_ref().expect("jobs are switched on").folder.join("results").join(format!("{id}.{what}"))
    }

    fn delete_files(&self, id: &str) {
        for what in ["results", "credits", "part"] {
            let _ = std::fs::remove_file(self.file(id, what));
        }
    }

    // ------------------------------------------------------------ for the worker

    pub fn wake_with(&self, sender: Sender<()>) {
        if let Some(store) = &self.0 {
            let _ = store.wake.set(sender);
        }
    }

    /// The job that waited longest, now running.
    pub fn next(&self) -> Result<Option<Job>, Refused> {
        self.db()?.query_row("update job set state = 'running', tries = tries + 1 where number = (select min(number) from job where state = 'waiting') returning id, kind, ask", [],
            |r| Ok(Job { id: r.get(0)?, kind: r.get(1)?, ask: r.get(2)? })).optional().map_err(broken)
    }

    pub fn is_wanted(&self, id: &str) -> bool {
        self.db().is_ok_and(|db| db.query_row("select state = 'running' from job where id = ?", [id], |r| r.get(0)).unwrap_or(false))
    }

    pub fn finish(&self, id: &str, result: Result<Done, String>, now: i64) -> Result<(), Refused> {
        let changed = match &result {
            Ok(d) => self.db()?.execute("update job set state = 'done', rows = ?, bytes = ?, edition = ?, specimens_read = ?, finished = ? where id = ? and state = 'running'",
                params![d.rows as i64, d.bytes as i64, d.edition, d.specimens_read, now, id]),
            Err(why) => self.db()?.execute("update job set state = 'failed', message = ?, finished = ? where id = ? and state = 'running'", params![why, now, id]),
        }.map_err(broken)?;
        if changed == 0 || result.is_err() {
            self.delete_files(id);
        }
        Ok(())
    }

    /// Forgets jobs whose time is over, with their results.
    pub fn tidy(&self, now: i64) -> Result<(), Refused> {
        let old: Vec<String> = self.db()?.prepare("delete from job where coalesce(finished, made) < ? and state not in ('waiting', 'running') returning id")
            .and_then(|mut q| q.query_map([now - KEEP_DAYS * DAY], |r| r.get(0))?.collect()).map_err(broken)?;
        old.iter().for_each(|id| self.delete_files(id));
        Ok(())
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn open(name: &str) -> (Account, PathBuf) {
        let folder = std::env::temp_dir().join(format!("datamine-account-{}-{name}", std::process::id()));
        let _ = std::fs::remove_dir_all(&folder);
        (Account::open(&folder).unwrap(), folder)
    }

    #[test]
    fn a_job_that_was_running_when_the_server_stopped_runs_once_more() {
        let (account, folder) = open("restart");
        let me = Caller::Person("1".into());
        let id = account.add_job(&me, "sequences", &json!({}), 1000).unwrap()["id"].as_str().unwrap().to_owned();
        for (state, left) in [("waiting", true), ("failed", false)] {
            assert!(account.next().unwrap().is_some());
            let again = Account::open(&folder).unwrap();
            assert_eq!(again.job(&me, &id).unwrap()["state"], state);
            assert_eq!(again.next().unwrap().is_some(), left);
            // As it was before that last question.
            again.db().unwrap().execute("update job set tries = 1, state = 'waiting' where state = 'running'", []).unwrap();
        }
    }

    #[test]
    fn results_are_kept_for_a_month_and_then_gone() {
        let (account, _) = open("month");
        let me = Caller::Key("1".into());
        let id = account.add_job(&me, "sequences", &json!({}), 1000).unwrap()["id"].as_str().unwrap().to_owned();
        account.next().unwrap();
        std::fs::write(account.file(&id, "results"), "x").unwrap();
        account.finish(&id, Ok(Done { rows: 1, bytes: 1, edition: "e".into(), specimens_read: None }), 2000).unwrap();
        account.tidy(2000 + KEEP_DAYS * DAY).unwrap();
        assert!(account.results(&me, &id).unwrap().0.exists());
        account.tidy(2001 + KEEP_DAYS * DAY).unwrap();
        assert_eq!(account.job(&me, &id).unwrap_err().0, 404);
        assert!(!account.file(&id, "results").exists());
    }

    #[test]
    fn each_name_has_its_own_number_of_requests() {
        let rate = Rate::new(2);
        assert_eq!(["a", "a", "b", "a"].map(|who| rate.allows(who)), [true, true, true, false]);
    }
}
