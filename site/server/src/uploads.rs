//! Private pools of eDNA reads: someone sends a sample sheet and one FASTQ file for each well, a machine at Amazon cuts and compares them
//! (`uploads/` in this repository), and they get a report. Nothing of a pool is in DataMine's public data or counts until an administrator releases it.
//!
//! The files never pass through this server. It hands out signed addresses of private storage, each good for one file of one length and for a short time,
//! starts the machine, and reads the state that the machine writes beside the files. What it keeps itself is who owns which pool.
//!
//! `uploads/pool.sh` is what the machine runs; it takes it from worker/ in the same storage. In storage, under uploads/ID/: sheet.tsv, fastq/NAME, job.json, status.json (from the machine) and report/NAME.

use crate::account::{Caller, Rate};
use crate::aws::Signer;
use crate::edition::Failure;
use crate::trees::Refused;
use base64::{engine::general_purpose::{STANDARD, URL_SAFE_NO_PAD}, Engine};
use rusqlite::{params, Connection, OptionalExtension};
use serde_json::{json, Value};
use std::collections::{HashMap, HashSet};
use std::path::Path;
use std::sync::{Mutex, MutexGuard};
use std::time::Duration;

const MOST_FILES: usize = 1000;
const LARGEST_FILE: u64 = 2 << 30;
const LARGEST_POOL: u64 = 5 << 30;
const LONGEST_TITLE: usize = 200;
/// With the names of the files it stays under the 1 MB that nginx and this server take.
const LARGEST_SHEET: usize = 1 << 19;
/// Pools one person may have at a time that were never released, and machines they may start in a day.
const MOST_POOLS: i64 = 50;
const STARTS_A_DAY: usize = 10;
const DAY: Duration = Duration::from_secs(24 * 60 * 60);
/// How long an address for sending a file is good, and one for reading a file.
const TO_SEND: u32 = 6 * 60 * 60;
const TO_READ: u32 = 5 * 60;
/// A machine that has said nothing for this long has stopped.
const SILENT: i64 = 90 * 60;
/// What the machine writes in report/, and how a browser should take it.
const REPORT: [(&str, &str); 6] = [("report.json", "application/json"), ("report.html", "text/html"), ("dm_numbers.tsv", "text/tab-separated-values"), ("wells.tsv", "text/tab-separated-values"),
    ("reads.tsv", "text/tab-separated-values"), ("dropped.tsv.gz", "application/gzip")];

/// Private storage and the machines.
struct Cloud {
    signer: Signer,
    /// https://BUCKET.s3.REGION.amazonaws.com
    storage: String,
    /// https://ec2.REGION.amazonaws.com
    machines: String,
    /// The launch template that says what machine to start, with what rights.
    template: String,
    bucket: String,
    agent: ureq::Agent,
}

struct Store {
    db: Mutex<Connection>,
    cloud: Cloud,
    /// Account numbers on mycomap.org of who may release a pool, and of who may upload. Nobody in `people` means everyone.
    administrators: HashSet<String>,
    people: Option<HashSet<String>>,
    starts: Rate,
}

#[derive(Default)]
pub struct Uploads(Option<Store>);

fn broken(e: rusqlite::Error) -> Refused {
    eprintln!("uploads: {e}");
    Refused(500, "failed", "Something went wrong on our side.".into())
}

fn bad(why: impl Into<String>) -> Refused {
    Refused(400, "bad_request", why.into())
}

fn list(text: Option<String>) -> HashSet<String> {
    text.unwrap_or_default().split(',').map(|x| x.trim().to_owned()).filter(|x| !x.is_empty()).collect()
}

/// A name that can be a file's in storage and on the machine: no folders, no hidden files, no control characters.
fn is_name(name: &str) -> bool {
    let low = name.to_lowercase();
    !name.is_empty() && name.len() <= 200 && !name.starts_with('.') && !name.chars().any(|c| c.is_control() || "/\\<>:\"|?*".contains(c))
        && [".fastq", ".fq", ".fastq.gz", ".fq.gz"].iter().any(|e| low.ends_with(e))
}

impl Cloud {
    fn address(&self, method: &str, id: &str, name: &str, headers: &[(&str, String)], seconds: u32, now: i64) -> String {
        self.signer.sign("s3", method, &self.storage, &format!("/uploads/{id}/{name}"), &[], headers, seconds, now)
    }

    fn put(&self, id: &str, name: &str, text: &str, now: i64) -> Result<(), String> {
        self.agent.put(&self.address("PUT", id, name, &[], 60, now)).send(text).map(|_| ()).map_err(|e| said(&e))
    }

    /// The text of a small file, or nothing if it isn't there.
    fn get(&self, id: &str, name: &str, now: i64) -> Result<Option<String>, String> {
        match self.agent.get(&self.address("GET", id, name, &[], 60, now)).call() {
            Ok(mut r) => r.body_mut().read_to_string().map(Some).map_err(|e| said(&e)),
            Err(ureq::Error::StatusCode(404)) => Ok(None),
            Err(e) => Err(said(&e)),
        }
    }

    /// {name: bytes} of the files of a pool that have arrived.
    fn arrived(&self, id: &str, now: i64) -> Result<HashMap<String, u64>, String> {
        let prefix = format!("uploads/{id}/");
        let (mut out, mut token) = (HashMap::new(), None::<String>);
        loop {
            let mut query = vec![("list-type", "2".to_owned()), ("prefix", prefix.clone()), ("encoding-type", "url".to_owned())];
            query.extend(token.iter().map(|t| ("continuation-token", t.clone())));
            let url = self.signer.sign("s3", "GET", &self.storage, "/", &query, &[], 60, now);
            let text = self.agent.get(&url).call().and_then(|mut r| r.body_mut().read_to_string()).map_err(|e| said(&e))?;
            let xml = roxmltree::Document::parse(&text).map_err(|e| e.to_string())?;
            let of = |node: &roxmltree::Node, tag: &str| node.children().find(|c| c.tag_name().name() == tag).and_then(|c| c.text()).map(str::to_owned);
            for one in xml.root_element().children().filter(|c| c.tag_name().name() == "Contents") {
                if let (Some(key), Some(size)) = (of(&one, "Key"), of(&one, "Size").and_then(|s| s.parse().ok())) {
                    if let Some(name) = decoded(&key).strip_prefix(&prefix) {
                        out.insert(name.to_owned(), size);
                    }
                }
            }
            token = of(&xml.root_element(), "NextContinuationToken");
            if token.is_none() {
                return Ok(out);
            }
        }
    }

    fn remove(&self, id: &str, now: i64) -> Result<(), String> {
        for name in self.arrived(id, now)?.keys() {
            self.agent.delete(&self.address("DELETE", id, name, &[], 60, now)).call().map_err(|e| said(&e))?;
        }
        Ok(())
    }

    /// Starts one machine for this pool. The same `token` never starts a second one.
    fn start(&self, id: &str, token: &str, now: i64) -> Result<(), String> {
        let script = format!("#!/bin/bash\naws s3 cp s3://{0}/worker/pool.sh /root/pool.sh && exec bash /root/pool.sh {0} {id}\nshutdown -h now\n", self.bucket);
        let query = [("Action", "RunInstances".to_owned()), ("Version", "2016-11-15".to_owned()), ("LaunchTemplate.LaunchTemplateName", self.template.clone()), ("MinCount", "1".to_owned()),
            ("MaxCount", "1".to_owned()), ("ClientToken", token.to_owned()), ("UserData", STANDARD.encode(script))];
        self.agent.get(&self.signer.sign("ec2", "GET", &self.machines, "/", &query, &[], 60, now)).call().map(|_| ()).map_err(|e| said(&e))
    }
}

/// An error without the signed address in it, which would open the file to whoever reads the log.
fn said(e: &ureq::Error) -> String {
    match e {
        ureq::Error::StatusCode(n) => format!("Amazon answered {n}"),
        ureq::Error::Timeout(_) => "Amazon did not answer in time".into(),
        _ => "Amazon could not be reached".into(),
    }
}

fn decoded(text: &str) -> String {
    let (mut out, mut bytes) = (Vec::new(), text.bytes());
    while let Some(b) = bytes.next() {
        out.push(match b {
            b'+' => b' ',
            b'%' => {
                let two = [bytes.next().unwrap_or(b'0'), bytes.next().unwrap_or(b'0')];
                std::str::from_utf8(&two).ok().and_then(|t| u8::from_str_radix(t, 16).ok()).unwrap_or(b'?')
            }
            b => b,
        });
    }
    String::from_utf8_lossy(&out).into_owned()
}

fn cloud_is_away(e: String) -> Refused {
    eprintln!("[ALERT] uploads: {e}");
    Refused(502, "storage_unavailable", "The private storage can't be reached right now. Try again in a few minutes.".into())
}

/// A pool as this server knows it.
struct Pool {
    owner: String,
    title: String,
    state: String,
    made: i64,
    started: Option<i64>,
    /// The start that counts. The machine writes it into its status, so that what an earlier one still writes is not taken for this one's.
    run: String,
    files: Vec<(String, u64)>,
    released: Option<i64>,
}

impl Uploads {
    fn open(folder: &Path, cloud: Cloud, administrators: HashSet<String>, people: Option<HashSet<String>>) -> Result<Uploads, Failure> {
        std::fs::create_dir_all(folder)?;
        let db = Connection::open(folder.join("uploads.sqlite"))?;
        db.execute_batch("pragma journal_mode = wal; pragma foreign_keys = on;
            create table if not exists pool (id text primary key, owner text not null, title text not null, state text not null, made integer not null, started integer, run text not null default '', released integer, released_by text);
            create index if not exists pool_owner on pool (owner, made);
            create table if not exists file (pool text not null references pool on delete cascade, name text not null, bytes integer not null, primary key (pool, name)) without rowid;")?;
        Ok(Uploads(Some(Store { db: Mutex::new(db), cloud, administrators, people, starts: Rate::per(STARTS_A_DAY, DAY) })))
    }

    /// Needs DATAMINE_ACCOUNT, the folder for what this server keeps, and the DATAMINE_UPLOADS_ settings. Without them there are no uploads, and the rest of the site works.
    pub fn from_env(get: impl Fn(&str) -> Option<String>) -> (Uploads, Option<String>) {
        let of = |name: &str| get(name).map(|v| v.trim().to_owned()).filter(|v| !v.is_empty());
        let Some(bucket) = of("DATAMINE_UPLOADS_BUCKET") else { return (Uploads::default(), None) };
        let region = of("DATAMINE_UPLOADS_REGION").unwrap_or_else(|| "us-east-1".into());
        let (Some(access_key), Some(secret_key), Some(template), Some(folder)) = (of("DATAMINE_UPLOADS_KEY"), of("DATAMINE_UPLOADS_SECRET"), of("DATAMINE_UPLOADS_TEMPLATE"), of("DATAMINE_ACCOUNT")) else {
            return (Uploads::default(), Some("DATAMINE_UPLOADS_BUCKET is set, but uploads also need DATAMINE_UPLOADS_KEY, DATAMINE_UPLOADS_SECRET, DATAMINE_UPLOADS_TEMPLATE and DATAMINE_ACCOUNT. They are off".into()));
        };
        let cloud = Cloud {
            storage: of("DATAMINE_UPLOADS_STORAGE").unwrap_or_else(|| format!("https://{bucket}.s3.{region}.amazonaws.com")),
            machines: of("DATAMINE_UPLOADS_MACHINES").unwrap_or_else(|| format!("https://ec2.{region}.amazonaws.com")),
            signer: Signer { region, access_key, secret_key }, template, bucket,
            agent: ureq::Agent::config_builder().timeout_global(Some(Duration::from_secs(20))).build().into(),
        };
        let administrators = list(of("DATAMINE_UPLOADS_ADMINS"));
        // Closed unless told otherwise: each pool costs money.
        let people = match of("DATAMINE_UPLOADS_FOR").as_deref() {
            Some("everyone") => None,
            other => Some(list(other.map(str::to_owned)).union(&administrators).cloned().collect()),
        };
        match Self::open(Path::new(&folder), cloud, administrators, people) {
            Ok(open) => (open, None),
            Err(e) => (Uploads::default(), Some(format!("DATAMINE_ACCOUNT: {folder} can't be used, so there are no uploads: {e}"))),
        }
    }

    /// Where a page may send files to, for the Content-Security-Policy.
    pub fn storage(&self) -> Option<&str> {
        self.0.as_ref().map(|s| s.cloud.storage.as_str())
    }

    fn store(&self) -> Result<&Store, Refused> {
        self.0.as_ref().ok_or_else(|| Refused(503, "not_set_up", "Uploads are not switched on here yet.".into()))
    }

    fn db(&self) -> Result<MutexGuard<'_, Connection>, Refused> {
        Ok(self.store()?.db.lock().unwrap_or_else(|e| e.into_inner()))
    }

    /// A member of mycomap.org who may upload. The keys of other servers only read public data.
    fn person<'a>(&self, caller: &'a Caller) -> Result<&'a str, Refused> {
        let store = self.store()?;
        let who = caller.owner().ok_or_else(|| Refused(401, "key_needed", "Uploads need a sign-in or a key. Send a key as Authorization: Bearer …".into()))?;
        if who.starts_with("server:") || store.people.as_ref().is_some_and(|p| !p.contains(who)) {
            return Err(Refused(403, "not_allowed", "Your account can't upload eDNA pools yet. Ask at info@mycomap.org.".into()));
        }
        Ok(who)
    }

    /// The pool, if it is this person's or they are an administrator. Anyone else is told that there is none.
    fn pool(&self, who: &str, id: &str) -> Result<Pool, Refused> {
        let (store, db) = (self.store()?, self.db()?);
        let pool = db.query_row("select owner, title, state, made, started, run, released from pool where id = ?", [id], |r| Ok(Pool {
            owner: r.get(0)?, title: r.get(1)?, state: r.get(2)?, made: r.get(3)?, started: r.get(4)?, run: r.get(5)?, released: r.get(6)?, files: Vec::new(),
        })).optional().map_err(broken)?.filter(|p| p.owner == who || store.administrators.contains(who));
        let mut pool = pool.ok_or_else(|| Refused(404, "not_found", "You have no such upload.".into()))?;
        pool.files = db.prepare("select name, bytes from file where pool = ? order by name").and_then(|mut q| q.query_map([id], |r| Ok((r.get(0)?, r.get::<_, i64>(1)? as u64)))?.collect()).map_err(broken)?;
        Ok(pool)
    }

    fn told(&self, who: &str, id: &str, pool: &Pool) -> Value {
        let store = self.0.as_ref().expect("uploads are on");
        let time = |t: i64| { let s = crate::aws::stamp(t); format!("{}-{}-{}T{}:{}:{}Z", &s[..4], &s[4..6], &s[6..8], &s[9..11], &s[11..13], &s[13..15]) };
        json!({"id": id, "title": pool.title, "state": pool.state, "public": false, "made": time(pool.made), "started": pool.started.map(time), "release_asked": pool.released.map(time),
            "files": pool.files.len(), "bytes": pool.files.iter().map(|f| f.1).sum::<u64>(), "yours": pool.owner == who, "may_release": store.administrators.contains(who)})
    }

    /// Makes a pool. The answer holds an address for each file, where it is sent with PUT.
    pub fn add(&self, caller: &Caller, body: &[u8], now: i64) -> Result<Value, Refused> {
        let who = self.person(caller)?;
        let ask: Value = serde_json::from_slice(body).map_err(|e| bad(format!("The request is not JSON: {e}")))?;
        let title = ask["title"].as_str().map(str::trim).filter(|t| !t.is_empty() && t.chars().count() <= LONGEST_TITLE && !t.chars().any(char::is_control))
            .ok_or_else(|| bad(format!("title is needed, with at most {LONGEST_TITLE} letters")))?;
        let sheet = ask["sheet"].as_str().filter(|s| !s.trim().is_empty() && s.len() <= LARGEST_SHEET).ok_or_else(|| bad("sheet is needed: the text of the sample sheet, tab-separated, under 500 KB"))?;
        let files = ask["files"].as_array().filter(|f| !f.is_empty() && f.len() <= MOST_FILES).ok_or_else(|| bad(format!("files is needed: 1 to {MOST_FILES} of them, each with name and bytes")))?;
        let (mut kept, mut names) = (Vec::new(), HashSet::new());
        for f in files {
            let name = f["name"].as_str().unwrap_or_default();
            if !is_name(name) {
                return Err(bad(format!("{name:?} can't be the name of a file here. It must end in .fastq, .fq, .fastq.gz or .fq.gz, without folders")));
            }
            let bytes = f["bytes"].as_u64().filter(|b| *b <= LARGEST_FILE).ok_or_else(|| bad(format!("{name}: bytes must be its size, at most 2 GB")))?;
            if !names.insert(name.to_lowercase()) {
                return Err(bad(format!("{name} is listed twice")));
            }
            kept.push((name.to_owned(), bytes));
        }
        if kept.iter().map(|f| f.1).sum::<u64>() > LARGEST_POOL {
            return Err(bad("The files are more than 5 GB together. Compress them with gzip, or split the pool"));
        }
        if let Some(why) = sheet_is_wrong(sheet, &kept) {
            return Err(Refused(422, "sheet", why));
        }
        let mut random = [0u8; 12];
        getrandom::fill(&mut random).expect("the system gives random bytes");
        let id = URL_SAFE_NO_PAD.encode(random);
        // The sheet goes first: a pool whose sheet did not arrive is not kept.
        if self.db()?.query_row("select count(*) from pool where owner = ? and released is null", [who], |r| r.get::<_, i64>(0)).map_err(broken)? >= MOST_POOLS {
            return Err(Refused(429, "too_many", format!("You have {MOST_POOLS} pools here. Remove one first.")));
        }
        self.store()?.cloud.put(&id, "sheet.tsv", sheet, now).map_err(cloud_is_away)?;
        {
            let mut db = self.db()?;
            let all = db.transaction().map_err(broken)?;
            all.execute("insert into pool (id, owner, title, state, made) values (?, ?, ?, 'uploading', ?)", params![id, who, title, now]).map_err(broken)?;
            for (name, bytes) in &kept {
                all.execute("insert into file values (?, ?, ?)", params![id, name, *bytes as i64]).map_err(broken)?;
            }
            all.commit().map_err(broken)?;
        }
        self.missing(caller, &id, now)
    }

    /// The pool with an address for every file that has not arrived in full. Ask again when the addresses have run out.
    pub fn missing(&self, caller: &Caller, id: &str, now: i64) -> Result<Value, Refused> {
        let who = self.person(caller)?;
        let (cloud, pool) = (&self.store()?.cloud, self.pool(who, id)?);
        let mut out = self.told(who, id, &pool);
        let there = cloud.arrived(id, now).map_err(cloud_is_away)?;
        let send: Vec<Value> = if pool.state != "uploading" { Vec::new() } else {
            pool.files.iter().filter(|(n, b)| there.get(&format!("fastq/{n}")) != Some(b))
                .map(|(n, b)| json!({"name": n, "bytes": b, "put": cloud.address("PUT", id, &format!("fastq/{n}"), &[("content-length", b.to_string())], TO_SEND, now)})).collect()
        };
        out["to_send"] = send.into();
        out["good_for_seconds"] = TO_SEND.into();
        Ok(out)
    }

    /// Starts the check. `again` is for one that failed, or to use newer references.
    pub fn start(&self, caller: &Caller, id: &str, again: bool, now: i64) -> Result<Value, Refused> {
        let who = self.person(caller)?;
        let store = self.store()?;
        let state = self.look(caller, id, now)?["state"].as_str().unwrap_or_default().to_owned();
        match (state.as_str(), again) {
            ("uploading", false) | ("done" | "failed", true) => {}
            ("waiting" | "running", _) => return Err(Refused(409, "running", "This pool is being checked already.".into())),
            (_, true) => return Err(Refused(409, "not_started", "This pool was never started. Use start.".into())),
            _ => return Err(Refused(409, "started", "This pool was checked already. Use rerun to check it again.".into())),
        }
        let pool = self.pool(who, id)?;
        let there = store.cloud.arrived(id, now).map_err(cloud_is_away)?;
        let missing: Vec<&str> = pool.files.iter().filter(|(n, b)| there.get(&format!("fastq/{n}")) != Some(b)).map(|f| f.0.as_str()).collect();
        if !missing.is_empty() {
            return Err(Refused(409, "files_missing", format!("{} of {} files have not arrived in full, such as {}.", missing.len(), pool.files.len(), missing[0])));
        }
        if !store.starts.allows(who) {
            return Err(Refused(429, "too_many", format!("You have started {STARTS_A_DAY} checks in a day. Try again tomorrow.")));
        }
        let run = format!("{id}-{now}");
        // Taken in one step, and only from the state looked at above, so that two requests at once start one machine.
        let taken = self.db()?.execute("update pool set state = 'waiting', started = ?, run = ? where id = ? and state = ?", params![now, run, id, state]).map_err(broken)?;
        if taken == 0 {
            return Err(Refused(409, "running", "This pool is being checked already.".into()));
        }
        let job = json!({"id": id, "run": run, "title": pool.title});
        if let Err(e) = store.cloud.put(id, "job.json", &job.to_string(), now).and_then(|_| store.cloud.start(id, &run, now)) {
            self.db()?.execute("update pool set state = ? where id = ? and run = ?", params![state, id, run]).map_err(broken)?;
            return Err(cloud_is_away(e));
        }
        self.look(caller, id, now)
    }

    /// How far a pool is.
    pub fn look(&self, caller: &Caller, id: &str, now: i64) -> Result<Value, Refused> {
        let who = self.person(caller)?;
        let mut pool = self.pool(who, id)?;
        let mut more = Value::Null;
        if ["waiting", "running", "done", "failed"].contains(&pool.state.as_str()) {
            let text = self.store()?.cloud.get(id, "status.json", now).map_err(cloud_is_away)?;
            more = text.and_then(|t| serde_json::from_str::<Value>(&t).ok()).filter(|s| s["run"] == pool.run.as_str()).unwrap_or_default();
            let mut state = more["state"].as_str().filter(|s| ["running", "done", "failed"].contains(s)).unwrap_or(&pool.state).to_owned();
            if ["waiting", "running"].contains(&state.as_str()) && now - more["at"].as_i64().or(pool.started).unwrap_or(now) > SILENT {
                state = "failed".into();
                more = json!({"message": "The machine stopped before it was done. Please start it again."});
            }
            if state != pool.state {
                self.db()?.execute("update pool set state = ? where id = ? and run = ?", params![state, id, pool.run]).map_err(broken)?;
                pool.state = state;
            }
        }
        let mut out = self.told(who, id, &pool);
        for name in ["step", "message", "problems", "summary"] {
            if !more[name].is_null() {
                out[name] = more[name].clone();
            }
        }
        if pool.state == "done" {
            out["report"] = format!("/api/v1/uploads/{id}/report").into();
            out["report_files"] = REPORT.iter().map(|(n, _)| format!("/api/v1/uploads/{id}/files/{n}")).collect::<Vec<_>>().into();
        }
        Ok(out)
    }

    pub fn list(&self, caller: &Caller) -> Result<Value, Refused> {
        let who = self.person(caller)?;
        let all = self.store()?.administrators.contains(who);
        let ids: Vec<String> = self.db()?.prepare("select id from pool where owner = ?1 or ?2 order by made desc, id").and_then(|mut q| q.query_map(params![who, all], |r| r.get(0))?.collect()).map_err(broken)?;
        let pools = ids.iter().map(|id| self.pool(who, id).map(|p| self.told(who, id, &p))).collect::<Result<Vec<_>, _>>()?;
        Ok(json!({"uploads": pools}))
    }

    /// Where a file of the report can be read for the next minutes.
    pub fn file(&self, caller: &Caller, id: &str, name: &str, now: i64) -> Result<String, Refused> {
        let (_, kind) = REPORT.iter().find(|r| r.0 == name).ok_or_else(|| Refused(404, "not_found", "A report has no such file.".into()))?;
        let state = self.look(caller, id, now)?;
        if state["state"] != "done" {
            return Err(Refused(409, "not_done", format!("There is no report yet: the state of this pool is {}.", state["state"].as_str().unwrap_or("unknown"))));
        }
        let cloud = &self.store()?.cloud;
        let query = [("response-content-disposition", format!("{}; filename=\"datamine-{id}-{name}\"", if name == "report.html" { "inline" } else { "attachment" })), ("response-content-type", (*kind).to_owned())];
        Ok(cloud.signer.sign("s3", "GET", &cloud.storage, &format!("/uploads/{id}/report/{name}"), &query, &[], TO_READ, now))
    }

    /// Marks a finished pool for the public data. It gets there with the next edition, not before.
    pub fn release(&self, caller: &Caller, id: &str, now: i64) -> Result<Value, Refused> {
        let who = self.person(caller)?;
        if !self.store()?.administrators.contains(who) {
            return Err(Refused(403, "not_allowed", "Only DataMine's administrators can release a pool.".into()));
        }
        if self.look(caller, id, now)?["state"] != "done" {
            return Err(Refused(409, "not_done", "Only a pool with a report can be released.".into()));
        }
        self.db()?.execute("update pool set released = coalesce(released, ?), released_by = coalesce(released_by, ?) where id = ?", params![now, who, id]).map_err(broken)?;
        self.look(caller, id, now)
    }

    /// Removes a pool with all its files. One that was released stays, because the public data rests on it.
    pub fn remove(&self, caller: &Caller, id: &str, now: i64) -> Result<Value, Refused> {
        let who = self.person(caller)?;
        let pool = self.pool(who, id)?;
        if pool.owner != who {
            return Err(Refused(403, "not_allowed", "Only its owner can remove a pool.".into()));
        }
        if pool.released.is_some() {
            return Err(Refused(409, "released", "This pool was released, so it can't be removed here. Write to info@mycomap.org.".into()));
        }
        if ["waiting", "running"].contains(&self.look(caller, id, now)?["state"].as_str().unwrap_or_default()) {
            return Err(Refused(409, "running", "This pool is being checked. Remove it when that is done.".into()));
        }
        self.store()?.cloud.remove(id, now).map_err(cloud_is_away)?;
        self.db()?.execute("delete from pool where id = ?", [id]).map_err(broken)?;
        Ok(json!({"removed": id}))
    }
}

/// What is plainly wrong with a sheet, so that nobody sends gigabytes first. `uploads/sheet.py` checks all of it later, by the same rules for names.
fn sheet_is_wrong(sheet: &str, files: &[(String, u64)]) -> Option<String> {
    let mut lines = sheet.trim_start_matches('\u{feff}').lines();
    let head: Vec<String> = lines.next()?.split('\t').map(|h| h.trim().trim_matches('"').to_lowercase().replace([' ', '_'], "")).collect();
    let Some(at) = head.iter().position(|h| h == "sampleid") else {
        return Some("The sheet has no SampleID column. It must be tab-separated, with the column names in its first line.".into());
    };
    let ids: HashSet<String> = lines.filter_map(|l| l.split('\t').nth(at)).map(|id| plain(id.trim().trim_matches('"'))).collect();
    let strange: Vec<&str> = files.iter().filter(|(name, _)| !ids.contains(&plain(stem(name)))).map(|f| f.0.as_str()).collect();
    (!strange.is_empty()).then(|| format!("{} of {} files are not in the sheet, such as {}. A file has the name of its SampleID.", strange.len(), files.len(), strange[0]))
}

fn stem(name: &str) -> &str {
    let low = name.to_lowercase();
    let cut = [".fastq.gz", ".fq.gz", ".fastq", ".fq"].iter().find(|e| low.ends_with(*e)).map_or(0, |e| e.len());
    &name[..name.len() - cut]
}

/// As `plain` in uploads/sheet.py: signs that a program may have changed in a file's name become one underscore.
fn plain(name: &str) -> String {
    let mut out = String::new();
    for c in name.to_lowercase().chars() {
        if c.is_ascii_lowercase() || c.is_ascii_digit() || c == '.' || c == '-' {
            out.push(c);
        } else if !out.ends_with('_') {
            out.push('_');
        }
    }
    out
}
