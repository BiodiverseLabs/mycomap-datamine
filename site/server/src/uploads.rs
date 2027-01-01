//! Private pools of eDNA reads: someone sends a sample sheet and one FASTQ file for each well, a machine at Amazon cuts and compares them
//! (`uploads/` in this repository), and they get a report. Nothing of a pool is in DataMine's public data or counts until an administrator releases it.
//!
//! The files never pass through this server. It hands out signed addresses of private storage, each good for one file of one length and for a short time,
//! starts the machine, and reads the state that the machine writes beside the files. What it keeps itself is who owns which pool.
//!
//! The names in a finished report rest on references that are renewed (`uploads/renew.py`). This server sends each new set to the storage, for the pools to come. Once a
//! month a machine works out what the finished reports would say with them (`uploads/names.sh`), and nothing changes until someone asks for it.
//!
//! `uploads/pool.sh` is what the machine runs; it takes it from worker/ in the same storage. In storage, under uploads/ID/: sheet.tsv, fastq/NAME, job.json, status.json (from the machine) and report/NAME.

use crate::account::Caller;
use crate::api::Query;
use crate::aws::Signer;
use crate::edition::Failure;
use crate::trees::Refused;
use base64::{engine::general_purpose::{STANDARD, URL_SAFE_NO_PAD}, Engine};
use rusqlite::{params, Connection, OptionalExtension};
use serde_json::{json, Value};
use sha2::{Digest, Sha256};
use std::collections::{HashMap, HashSet};
use std::path::{Path, PathBuf};
use std::sync::{Mutex, MutexGuard};
use std::time::Duration;

const MOST_FILES: usize = 3000;
const LARGEST_FILE: u64 = 2 << 30;
const LARGEST_POOL: u64 = 5 << 30;
const LONGEST_TITLE: usize = 200;
/// With the names of the files it stays under the 1 MB that nginx and this server take.
const LARGEST_SHEET: usize = 700_000;
/// Pools one person may have at a time that were never released, and machines they may start in a day.
const MOST_POOLS: i64 = 50;
const STARTS_A_DAY: i64 = 10;
/// MycoMap.org sends whole runs with a key of its own. Its pools have no limit, because they stay private until an administrator releases them.
const SERVER_STARTS_A_DAY: i64 = 30;
const SERVER_NAME: &str = "MycoMap.org";
const DAY: i64 = 24 * 60 * 60;
/// Dollars for an hour of the machine that uploads-setup.sh describes, with its disk and address, at Amazon's list prices of December 2026. For the cost that the API tells.
const DOLLARS_AN_HOUR: f64 = 0.91;
/// The machine shuts itself down after this long, whatever happens.
const LONGEST_RUN: i64 = 6 * 60 * 60;
/// Pools in one answer of the list.
const PAGE: i64 = 100;
/// How long an address for sending a file is good, and one for reading a file.
const TO_SEND: u32 = 6 * 60 * 60;
const TO_READ: u32 = 5 * 60;
/// A machine that has said nothing for this long has stopped.
const SILENT: i64 = 90 * 60;
/// Between two looks at the names of finished reports, and after a look that failed.
const LOOK_EVERY: i64 = 30 * DAY;
const LOOK_AGAIN: i64 = 7 * DAY;
/// Sets of references that stay in storage, and how long sending one of their files may take.
const MOST_SETS: usize = 14;
const TO_SEND_REFERENCES: u32 = 15 * 60;
/// The files of a report that hold names, which uploads/names.sh leaves in report/next/ too, and its list of what would change.
const NAMED: [&str; 5] = ["report.json", "report.html", "dm_numbers.tsv", "wells.tsv", "reads.tsv"];
const CHANGED: &str = "changed.tsv";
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

/// MycoMap.org's list of the names it uses today: {"taxonomy_of": when, "names": [[older, current]], "genera": {genus: ranks}}. uploads/names.py names a pool with it.
struct Taxonomy {
    address: String,
    key: Option<String>,
    /// The last good list, for when there is no answer.
    kept: PathBuf,
    asking: Mutex<()>,
}

impl Taxonomy {
    /// Asked for each pool, so that its report has the newest names. Without an answer that can be used it is the last good list, with that one's date.
    fn latest(&self) -> Option<String> {
        let _one_at_a_time = self.asking.lock().expect("no thread stops while holding it");
        let before = std::fs::read_to_string(&self.kept).ok();
        let had = before.as_deref().and_then(|text| Self::names(text).ok()).unwrap_or(1);
        match self.ask().and_then(|text| Self::names(&text).map(|n| (text, n))) {
            // A list that lost a tenth of its names is a failed export.
            Ok((text, n)) if n * 10 >= had * 9 => {
                let new = self.kept.with_extension("new");
                if let Err(e) = std::fs::write(&new, &text).and_then(|_| std::fs::rename(&new, &self.kept)) {
                    eprintln!("uploads: the list of names could not be kept: {e}");
                }
                Some(text)
            }
            other => {
                eprintln!("uploads: MycoMap.org's list of names is not used, so the last one is: {}", other.map_or_else(|e| e, |(_, n)| format!("it has {n} names, down from {had}")));
                before
            }
        }
    }

    fn ask(&self) -> Result<String, String> {
        let key = self.key.as_deref().ok_or("DATAMINE_MYCOBLAST_KEY is not set")?;
        // The key goes to mycomap.org and nowhere else.
        let agent: ureq::Agent = ureq::Agent::config_builder().max_redirects(0).timeout_global(Some(Duration::from_secs(20))).user_agent("datamine-server").build().into();
        agent.get(&self.address).header("X-DataMine-Key", key).call().and_then(|mut r| r.body_mut().read_to_string()).map_err(|e| e.to_string())
    }

    /// How many names a list has, or why it is none.
    fn names(text: &str) -> Result<usize, String> {
        let list: Value = serde_json::from_str(text).map_err(|e| e.to_string())?;
        let names = list["names"].as_array().filter(|n| !n.is_empty() && list["taxonomy_of"].is_string() && list["genera"].is_object());
        names.filter(|all| all.iter().all(|n| n.as_array().is_some_and(|n| n.len() == 2 && n.iter().all(|x| x.as_str().is_some_and(|x| !x.is_empty()))))).map(Vec::len).ok_or_else(|| "it is not a list of names".into())
    }
}

struct Store {
    db: Mutex<Connection>,
    cloud: Cloud,
    /// Account numbers on mycomap.org of who may release a pool, and of who may upload. Nobody in `people` means everyone.
    administrators: HashSet<String>,
    people: Option<HashSet<String>>,
    taxonomy: Taxonomy,
    /// The set of references in use, which uploads/renew.py makes.
    references: Option<PathBuf>,
    /// How MycoMap.org's key is called here as a caller: "server:" and its name in DATAMINE_API_KEYS.
    server: Option<String>,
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

    /// Copies a file of a pool inside the storage.
    fn copy(&self, id: &str, from: &str, to: &str, now: i64) -> Result<(), String> {
        let from = [("x-amz-copy-source", format!("/{}/uploads/{id}/{from}", self.bucket))];
        let agent: ureq::Agent = ureq::Agent::config_builder().timeout_global(Some(Duration::from_secs(50))).build().into();
        let mut answer = agent.put(&self.address("PUT", id, to, &from, 60, now)).header(from[0].0, &from[0].1).send_empty().map_err(|e| said(&e))?;
        // Amazon can say 200 before it is done, and then that it failed.
        let text = answer.body_mut().read_to_string().map_err(|e| said(&e))?;
        if text.contains("<CopyObjectResult") { Ok(()) } else { Err("Amazon did not copy a file".into()) }
    }

    /// Copies the files that hold names from one folder of a pool to another, all at once.
    fn copy_named(&self, id: &str, from: &str, to: &str, now: i64) -> Result<(), String> {
        std::thread::scope(|all| {
            let parts: Vec<_> = NAMED.iter().map(|name| all.spawn(move || self.copy(id, &format!("{from}/{name}"), &format!("{to}/{name}"), now))).collect();
            parts.into_iter().try_for_each(|part| part.join().unwrap_or_else(|_| Err("a file could not be copied".into())))
        })
    }

    /// The address of something in references/, which only this server writes.
    fn of_references(&self, method: &str, name: &str, now: i64) -> String {
        self.signer.sign("s3", method, &self.storage, &format!("/references/{name}"), &[], &[], TO_SEND_REFERENCES, now)
    }

    fn remove(&self, id: &str, now: i64) -> Result<(), String> {
        let names: Vec<String> = self.arrived(id, now)?.into_keys().collect();
        // Several at once: one by one, a pool of 3,000 files would take longer than a request may.
        std::thread::scope(|all| {
            let parts: Vec<_> = names.chunks(names.len().div_ceil(16).max(1)).map(|part| all.spawn(move || {
                part.iter().try_for_each(|name| self.agent.delete(&self.address("DELETE", id, name, &[], 60, now)).call().map(|_| ()).map_err(|e| said(&e)))
            })).collect();
            parts.into_iter().try_for_each(|part| part.join().unwrap_or_else(|_| Err("a file could not be removed".into())))
        })
    }

    /// Starts one machine, which runs `program` of worker/ for this pool. The same `token` never starts a second one.
    fn start(&self, program: &str, id: &str, token: &str, now: i64) -> Result<(), String> {
        let script = format!("#!/bin/bash\naws s3 cp s3://{0}/worker/{program} /root/{program} && exec bash /root/{program} {0} {id}\nshutdown -h now\n", self.bucket);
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
    files: i64,
    bytes: i64,
    released: Option<i64>,
    /// The name of who released it, when that was done on MycoMap.org.
    released_name: Option<String>,
    /// The sender's own name for these reads: the run, and which version of its reads.
    reference: Option<(String, String)>,
    replaces: Option<String>,
    replaced_by: Option<String>,
    /// What the machine said last: step, message, problems, summary, and when it was done.
    said: Option<String>,
    /// What its report would say with newer references, from the last look: {"of": the report it was made from, "references", "changed", ...}.
    new_names: Option<String>,
    checks: i64,
    minutes: Option<f64>,
    dollars: Option<f64>,
    all_dollars: Option<f64>,
}

impl Pool {
    /// The names it could get, if they were worked out for the report it has now. A released pool keeps its names.
    fn new_names(&self) -> Option<Value> {
        let of = |text: &Option<String>| text.as_deref().and_then(|t| serde_json::from_str::<Value>(t).ok());
        let (new, said) = (of(&self.new_names)?, of(&self.said)?);
        (self.state == "done" && self.released.is_none() && self.replaced_by.is_none() && new["of"].is_i64() && new["of"] == said["report_version"] && new["changed"].as_i64() > Some(0)).then_some(new)
    }
}

const POOL: &str = "select owner, title, state, made, started, run, (select count(*) from file where pool = id), (select coalesce(sum(bytes), 0) from file where pool = id), released, released_name,
    ref_run, ref_version, replaces, replaced_by, said, (select count(*) from run where pool = pool.id), (select minutes from run where run.run = pool.run), (select dollars from run where run.run = pool.run),
    (select sum(dollars) from run where pool = pool.id), id, new_names from pool";

fn read(r: &rusqlite::Row) -> rusqlite::Result<(String, Pool)> {
    Ok((r.get(19)?, Pool {
        owner: r.get(0)?, title: r.get(1)?, state: r.get(2)?, made: r.get(3)?, started: r.get(4)?, run: r.get(5)?, files: r.get(6)?, bytes: r.get(7)?, released: r.get(8)?, released_name: r.get(9)?,
        reference: r.get::<_, Option<String>>(10)?.zip(r.get(11)?), replaces: r.get(12)?, replaced_by: r.get(13)?, said: r.get(14)?, checks: r.get(15)?, minutes: r.get(16)?, dollars: r.get(17)?, all_dollars: r.get(18)?, new_names: r.get(20)?,
    }))
}

fn time(t: i64) -> String {
    let s = crate::aws::stamp(t);
    format!("{}-{}-{}T{}:{}:{}Z", &s[..4], &s[4..6], &s[6..8], &s[9..11], &s[11..13], &s[13..15])
}

/// A short text that the sender chose. A number will do too.
fn short(value: &Value, what: &str) -> Result<String, Refused> {
    let text = value.as_str().map(|t| t.trim().to_owned()).or_else(|| value.as_i64().map(|n| n.to_string()));
    text.filter(|t| !t.is_empty() && t.chars().count() <= 100 && !t.chars().any(char::is_control)).ok_or_else(|| bad(format!("{what} is needed, with at most 100 letters")))
}

impl Uploads {
    fn open(folder: &Path, cloud: Cloud, administrators: HashSet<String>, people: Option<HashSet<String>>, server: Option<String>, taxonomy: Taxonomy, references: Option<PathBuf>) -> Result<Uploads, Failure> {
        std::fs::create_dir_all(folder)?;
        let db = Connection::open(folder.join("uploads.sqlite"))?;
        db.execute_batch("pragma journal_mode = wal; pragma foreign_keys = on;
            create table if not exists pool (id text primary key, owner text not null, title text not null, state text not null, made integer not null, started integer, run text not null default '', released integer, released_by text);
            create index if not exists pool_owner on pool (owner, made);
            create table if not exists file (pool text not null references pool on delete cascade, name text not null, bytes integer not null, primary key (pool, name)) without rowid;")?;
        // Columns that came later. A server that ran before them has pools already.
        let has: HashSet<String> = db.prepare("select name from pragma_table_info('pool')")?.query_map([], |r| r.get(0))?.collect::<Result<_, _>>()?;
        for column in ["ref_run", "ref_version", "content", "replaces", "replaced_by", "released_name", "said", "new_names"].iter().filter(|c| !has.contains(**c)) {
            db.execute_batch(&format!("alter table pool add column {column} text"))?;
        }
        // One line for each machine that was started. They outlive their pool, so that removing it does not give back a start.
        db.execute_batch("create unique index if not exists pool_reference on pool (owner, ref_run, ref_version) where ref_run is not null;
            create table if not exists run (run text primary key, pool text not null, owner text not null, at integer not null, minutes real, dollars real) without rowid;
            create table if not exists reference_set (name text primary key, files text not null, at integer not null) without rowid;
            create table if not exists look (id text primary key, at integer not null, state text not null, minutes real, dollars real) without rowid;
            create index if not exists run_owner on run (owner, at);
            create index if not exists run_pool on run (pool);
            insert or ignore into run (run, pool, owner, at) select run, id, owner, started from pool where run <> '' and started is not null;")?;
        Ok(Uploads(Some(Store { db: Mutex::new(db), cloud, administrators, taxonomy, people, server, references })))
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
        let server = of("DATAMINE_UPLOADS_SERVER").map(|name| format!("server:{name}"));
        let taxonomy = Taxonomy {
            address: format!("{}/api/taxonomy/names", of("DATAMINE_MYCOBLAST_SITE").unwrap_or_else(|| "https://mycomap.org".into()).trim_end_matches('/')),
            key: of("DATAMINE_MYCOBLAST_KEY"),
            kept: Path::new(&folder).join("taxonomy.json"),
            asking: Mutex::new(()),
        };
        let references = of("DATAMINE_NAMING").map(PathBuf::from);
        match Self::open(Path::new(&folder), cloud, administrators, people, server, taxonomy, references) {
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

    /// A member of mycomap.org who may upload, or MycoMap.org itself with its key. The keys of other servers only read public data.
    fn person<'a>(&self, caller: &'a Caller) -> Result<&'a str, Refused> {
        let store = self.store()?;
        let who = caller.owner().ok_or_else(|| Refused(401, "key_needed", "Uploads need a sign-in or a key. Send a key as Authorization: Bearer …".into()))?;
        if who.starts_with("server:") {
            return if self.is_server(who) { Ok(who) } else { Err(Refused(403, "not_allowed", "This key can't upload eDNA pools.".into())) };
        }
        if store.people.as_ref().is_some_and(|p| !p.contains(who)) {
            return Err(Refused(403, "not_allowed", "Your account can't upload eDNA pools yet. Ask at info@mycomap.org.".into()));
        }
        Ok(who)
    }

    fn is_server(&self, who: &str) -> bool {
        self.0.as_ref().is_some_and(|s| s.server.as_deref() == Some(who))
    }

    /// The pool, if it is this person's or they are an administrator. Anyone else is told that there is none.
    fn pool(&self, who: &str, id: &str) -> Result<Pool, Refused> {
        let (store, db) = (self.store()?, self.db()?);
        let pool = db.query_row(&format!("{POOL} where id = ?"), [id], read).optional().map_err(broken)?;
        pool.map(|p| p.1).filter(|p| p.owner == who || store.administrators.contains(who)).ok_or_else(|| Refused(404, "not_found", "You have no such upload.".into()))
    }

    fn files(&self, id: &str) -> Result<Vec<(String, u64)>, Refused> {
        self.db()?.prepare("select name, bytes from file where pool = ? order by name").and_then(|mut q| q.query_map([id], |r| Ok((r.get(0)?, r.get::<_, i64>(1)? as u64)))?.collect()).map_err(broken)
    }

    fn told(&self, who: &str, id: &str, pool: &Pool) -> Value {
        let cents = |d: Option<f64>| d.map(|d| (d * 100.0).round() / 100.0);
        let mut out = json!({"id": id, "title": pool.title, "state": pool.state, "public": false, "made": time(pool.made), "started": pool.started.map(time), "release_asked": pool.released.map(time), "released_by": pool.released_name,
            "files": pool.files, "bytes": pool.bytes, "yours": pool.owner == who, "may_release": self.is_server(who) || self.0.as_ref().is_some_and(|s| s.administrators.contains(who)),
            "sent_by": self.is_server(&pool.owner).then_some(SERVER_NAME), "reference": pool.reference.as_ref().map(|(run, version)| json!({"run": run, "version": version})),
            "replaces": pool.replaces, "replaced_by": pool.replaced_by,
            "cost": {"checks": pool.checks, "minutes": pool.minutes.map(|m| (m * 10.0).round() / 10.0), "dollars": cents(pool.dollars), "all_dollars": cents(pool.all_dollars), "estimated": true}});
        let said: Value = pool.said.as_deref().and_then(|t| serde_json::from_str(t).ok()).unwrap_or_default();
        for name in ["step", "message", "problems", "summary", "report_version"] {
            if !said[name].is_null() {
                out[name] = said[name].clone();
            }
        }
        if pool.state == "done" {
            out["named_with"] = said["summary"]["named_with"].clone();
            out["report"] = format!("/api/v1/uploads/{id}/report").into();
            if let Some(new) = pool.new_names() {
                out["new_names"] = json!({"references": new["references"], "changed": new["changed"], "reads": new["reads"], "gained": new["gained"], "lost": new["lost"], "list": format!("/api/v1/uploads/{id}/files/{CHANGED}")});
            }
            out["report_files"] = REPORT.iter().map(|(n, _)| format!("/api/v1/uploads/{id}/files/{n}")).collect::<Vec<_>>().into();
        }
        out
    }

    /// Takes over what the machine of a pool wrote last.
    fn refresh(&self, id: &str, now: i64) -> Result<(), Refused> {
        let found = self.db()?.query_row(&format!("{POOL} where id = ?"), [id], read).optional().map_err(broken)?;
        let Some((_, pool)) = found.filter(|(_, p)| ["waiting", "running", "done", "failed"].contains(&p.state.as_str())) else { return Ok(()) };
        let text = self.store()?.cloud.get(id, "status.json", now).map_err(cloud_is_away)?;
        let more = text.and_then(|t| serde_json::from_str::<Value>(&t).ok()).filter(|s| s["run"] == pool.run.as_str()).unwrap_or_default();
        let mut state = more["state"].as_str().filter(|s| ["running", "done", "failed"].contains(s)).unwrap_or(&pool.state).to_owned();
        let (last, started) = (more["at"].as_i64().or(pool.started).unwrap_or(now), pool.started.unwrap_or(now));
        let mut said = json!({"step": more["step"], "message": more["message"], "problems": more["problems"], "summary": more["summary"], "report_version": if state == "done" { more["at"].clone() } else { Value::Null }});
        let mut end = last;
        if ["waiting", "running"].contains(&state.as_str()) && now - last > SILENT {
            state = "failed".into();
            said = json!({"message": "The machine stopped before it was done. Please start it again."});
            // Nobody knows when it stopped, so this is the most that it can have cost.
            end = now.min(started + LONGEST_RUN);
        } else if more.is_null() && pool.said.is_some() {
            return Ok(());
        }
        let mut db = self.db()?;
        let all = db.transaction().map_err(broken)?;
        // Only if the pool was not started again meanwhile.
        if all.execute("update pool set state = ?, said = ? where id = ? and run = ?", params![state, said.to_string(), id, pool.run]).map_err(broken)? > 0 {
            if ["done", "failed"].contains(&state.as_str()) {
                let hours = (end - started).max(0) as f64 / 3600.0;
                all.execute("update run set minutes = ?, dollars = ? where run = ? and minutes is null", params![hours * 60.0, hours * DOLLARS_AN_HOUR, pool.run]).map_err(broken)?;
            }
            if let ("done", Some(old)) = (state.as_str(), &pool.replaces) {
                all.execute("update pool set replaced_by = ? where id = ? and owner = ?", params![id, old, pool.owner]).map_err(broken)?;
            }
        }
        all.commit().map_err(broken)
    }

    /// Makes a pool. The answer holds an address for each file, where it is sent with PUT.
    pub fn add(&self, caller: &Caller, body: &[u8], now: i64) -> Result<Value, Refused> {
        let who = self.person(caller)?;
        let ask: Value = serde_json::from_slice(body).map_err(|e| bad(format!("The request is not JSON: {e}")))?;
        let title = ask["title"].as_str().map(str::trim).filter(|t| !t.is_empty() && t.chars().count() <= LONGEST_TITLE && !t.chars().any(char::is_control))
            .ok_or_else(|| bad(format!("title is needed, with at most {LONGEST_TITLE} letters")))?;
        let sheet = ask["sheet"].as_str().filter(|s| !s.trim().is_empty() && s.len() <= LARGEST_SHEET).ok_or_else(|| bad("sheet is needed: the text of the sample sheet, tab-separated, under 700 KB"))?;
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
        let reference = match &ask["reference"] {
            Value::Null if self.is_server(who) => return Err(bad("reference is needed: {\"run\", \"version\"}, your own names for the run and for this version of its reads")),
            Value::Null => None,
            r => Some((short(&r["run"], "reference.run")?, short(&r["version"], "reference.version")?)),
        };
        kept.sort();
        let content: String = Sha256::digest(json!([sheet, kept]).to_string()).iter().map(|b| format!("{b:02x}")).collect();
        if let Some(found) = self.same(caller, who, reference.as_ref(), &content, now)? {
            return Ok(found);
        }
        if let Some(why) = sheet_is_wrong(sheet, &kept) {
            return Err(Refused(422, "sheet", why));
        }
        let replaces = match &ask["replaces"] {
            Value::Null => None,
            old => {
                let old = old.as_str().ok_or_else(|| bad("replaces is the id of the pool that this one replaces"))?;
                let pool = self.pool(who, old)?;
                if pool.owner != who {
                    return Err(Refused(403, "not_allowed", "Only its owner can replace a pool.".into()));
                }
                if let Some(by) = pool.replaced_by {
                    return Err(Refused(409, "replaced", format!("{old} was replaced already, by {by}. Replace that one.")));
                }
                Some(old.to_owned())
            }
        };
        let mut random = [0u8; 12];
        getrandom::fill(&mut random).expect("the system gives random bytes");
        let id = URL_SAFE_NO_PAD.encode(random);
        // The sheet goes first: a pool whose sheet did not arrive is not kept.
        if !self.is_server(who) && self.db()?.query_row("select count(*) from pool where owner = ? and released is null", [who], |r| r.get::<_, i64>(0)).map_err(broken)? >= MOST_POOLS {
            return Err(Refused(429, "too_many", format!("You have {MOST_POOLS} pools here. Remove one first.")));
        }
        self.store()?.cloud.put(&id, "sheet.tsv", sheet, now).map_err(cloud_is_away)?;
        let (run, version) = reference.clone().unzip();
        let added = {
            let mut db = self.db()?;
            let all = db.transaction().map_err(broken)?;
            // Nothing is added when a request with the same reference was quicker.
            let added = all.execute("insert into pool (id, owner, title, state, made, ref_run, ref_version, content, replaces) values (?, ?, ?, 'uploading', ?, ?, ?, ?, ?) on conflict (owner, ref_run, ref_version) where ref_run is not null do nothing",
                params![id, who, title, now, run, version, content, replaces]).map_err(broken)?;
            if added > 0 {
                for (name, bytes) in &kept {
                    all.execute("insert into file values (?, ?, ?)", params![id, name, *bytes as i64]).map_err(broken)?;
                }
            }
            all.commit().map_err(broken)?;
            added > 0
        };
        if !added {
            self.store()?.cloud.remove(&id, now).map_err(cloud_is_away)?;
            return self.same(caller, who, reference.as_ref(), &content, now)?.ok_or_else(|| Refused(409, "try_again", "This reference is being changed right now. Try again.".into()));
        }
        let mut out = self.missing(caller, &id, now)?;
        out["existing"] = false.into();
        Ok(out)
    }

    /// The pool that this sender made with the same reference, so that a request sent twice makes one pool.
    fn same(&self, caller: &Caller, who: &str, reference: Option<&(String, String)>, content: &str, now: i64) -> Result<Option<Value>, Refused> {
        let Some((run, version)) = reference else { return Ok(None) };
        let found = self.db()?.query_row("select id, content from pool where owner = ? and ref_run = ? and ref_version = ?", params![who, run, version], |r| Ok((r.get::<_, String>(0)?, r.get::<_, String>(1)?))).optional().map_err(broken)?;
        let Some((id, before)) = found else { return Ok(None) };
        if before != content {
            return Err(Refused(409, "reference_used", format!("The pool {id} has this reference, with another sheet or other files. Give changed reads a new version.")));
        }
        self.refresh(&id, now)?;
        let mut out = self.missing(caller, &id, now)?;
        out["existing"] = true.into();
        Ok(Some(out))
    }

    /// The pool with an address for every file that has not arrived in full. Ask again when the addresses have run out.
    pub fn missing(&self, caller: &Caller, id: &str, now: i64) -> Result<Value, Refused> {
        let who = self.person(caller)?;
        let (cloud, pool) = (&self.store()?.cloud, self.pool(who, id)?);
        let mut out = self.told(who, id, &pool);
        let there = cloud.arrived(id, now).map_err(cloud_is_away)?;
        let send: Vec<Value> = if pool.state != "uploading" { Vec::new() } else {
            self.files(id)?.iter().filter(|(n, b)| there.get(&format!("fastq/{n}")) != Some(b))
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
        let (pool, files) = (self.pool(who, id)?, self.files(id)?);
        let there = store.cloud.arrived(id, now).map_err(cloud_is_away)?;
        let missing: Vec<&str> = files.iter().filter(|(n, b)| there.get(&format!("fastq/{n}")) != Some(b)).map(|f| f.0.as_str()).collect();
        if !missing.is_empty() {
            return Err(Refused(409, "files_missing", format!("{} of {} files have not arrived in full, such as {}.", missing.len(), files.len(), missing[0])));
        }
        let most = if self.is_server(who) { SERVER_STARTS_A_DAY } else { STARTS_A_DAY };
        let run = format!("{id}-{now}");
        {
            let mut db = self.db()?;
            let all = db.transaction().map_err(broken)?;
            if all.query_row("select count(*) from run where owner = ? and at > ?", params![who, now - DAY], |r| r.get::<_, i64>(0)).map_err(broken)? >= most {
                return Err(Refused(429, "too_many", format!("You have started {most} checks in a day. Try again tomorrow.")));
            }
            // Taken in one step, and only from the state looked at above, so that two requests at once start one machine.
            if all.execute("update pool set state = 'waiting', started = ?, run = ?, said = null where id = ? and state = ?", params![now, run, id, state]).map_err(broken)? == 0 {
                return Err(Refused(409, "running", "This pool is being checked already.".into()));
            }
            all.execute("insert into run (run, pool, owner, at) values (?, ?, ?, ?)", params![run, id, who, now]).map_err(broken)?;
            all.commit().map_err(broken)?;
        }
        // MycoMap.org's pools count before they are released (uploads/pools.py). Anyone else's stay by themselves.
        let job = json!({"id": id, "run": run, "title": pool.title, "joins": self.is_server(&pool.owner), "replaces": pool.replaces});
        let sent = store.taxonomy.latest().map_or(Ok(()), |text| store.cloud.put(id, "taxonomy.json", &text, now));
        if let Err(e) = sent.and_then(|_| store.cloud.put(id, "job.json", &job.to_string(), now)).and_then(|_| store.cloud.start("pool.sh", id, &run, now)) {
            // As if it had not been asked. An earlier report still counts.
            let db = self.db()?;
            db.execute("update pool set state = ?, started = ?, run = ?, said = ? where id = ? and run = ?", params![state, pool.started, pool.run, pool.said, id, run]).map_err(broken)?;
            db.execute("delete from run where run = ?", [&run]).map_err(broken)?;
            return Err(cloud_is_away(e));
        }
        self.look(caller, id, now)
    }

    /// How far a pool is.
    pub fn look(&self, caller: &Caller, id: &str, now: i64) -> Result<Value, Refused> {
        let who = self.person(caller)?;
        self.pool(who, id)?;
        self.refresh(id, now)?;
        Ok(self.told(who, id, &self.pool(who, id)?))
    }

    /// The pools that someone may see, the newest first, with what was counted in each.
    pub fn list(&self, caller: &Caller, q: &Query, now: i64) -> Result<Value, Refused> {
        let who = self.person(caller)?;
        let store = self.store()?;
        let options = ["q", "state", "released", "sent_by", "run", "from", "to", "limit", "offset"];
        if let Some(k) = q.keys().find(|k| !options.contains(&k.as_str())) {
            return Err(bad(format!("there is no option {k:?} here. Options: {}", options.join(", "))));
        }
        let of = |name: &str| q.get(name).map(|v| v.trim()).filter(|v| !v.is_empty());
        let number = |name: &str, usual: i64, least: i64, most: i64| of(name).map_or(Ok(usual), |v| v.parse().ok().filter(|n| (least..=most).contains(n)).ok_or_else(|| bad(format!("{name} is a whole number from {least} to {most}"))));
        let (limit, offset) = (number("limit", PAGE, 1, PAGE)?, number("offset", 0, 0, 1_000_000)?);
        let mut fits = vec!["(owner = ?1 or ?2)".to_owned()];
        let mut with: Vec<rusqlite::types::Value> = vec![who.to_owned().into(), i64::from(store.administrators.contains(who)).into()];
        let mut also = |rule: &str, value: rusqlite::types::Value| { with.push(value); fits.push(rule.replace('?', &format!("?{}", with.len()))); };
        if let Some(text) = of("q") {
            also("(instr(lower(title), ?) > 0 or instr(lower(coalesce(ref_run, '')), ?) > 0)", text.to_ascii_lowercase().into());
        }
        if let Some(run) = of("run") {
            also("ref_run = ?", run.to_owned().into());
        }
        match of("state") {
            None => {}
            // A person asks what is being worked on, not whether its machine is there yet.
            Some("checking") => also("state in ('waiting', ?)", "running".to_owned().into()),
            Some(state) if ["uploading", "waiting", "running", "done", "failed"].contains(&state) => also("state = ?", state.to_owned().into()),
            Some(_) => return Err(bad("state is uploading, checking (waiting or running), waiting, running, done or failed")),
        }
        match of("released") {
            None => {}
            Some(yes @ ("yes" | "no")) => also("(released is not null) = ?", i64::from(yes == "yes").into()),
            Some(_) => return Err(bad("released is yes or no")),
        }
        match (of("sent_by"), &store.server) {
            (None, _) => {}
            (Some(by @ ("mycomap.org" | "members")), server) => also(if by == "members" { "owner <> ?" } else { "owner = ?" }, server.clone().unwrap_or_default().into()),
            _ => return Err(bad("sent_by is mycomap.org or members")),
        }
        for (name, rule) in [("from", "date(made, 'unixepoch') >= ?"), ("to", "date(made, 'unixepoch') <= ?")] {
            if let Some(day) = of(name) {
                let form = day.len() == 10 && day.bytes().enumerate().all(|(i, c)| if i == 4 || i == 7 { c == b'-' } else { c.is_ascii_digit() });
                if !form {
                    return Err(bad(format!("{name} is a day, such as 2026-12-31")));
                }
                also(rule, day.to_owned().into());
            }
        }
        // Only what can have changed is read from storage: pools at work, and finished ones from before this server kept their counts.
        let open: Vec<String> = self.db()?.prepare("select id from pool where (owner = ?1 or ?2) and (state in ('waiting', 'running') or said is null and state in ('done', 'failed')) order by made desc limit 100")
            .and_then(|mut s| s.query_map(params![who, store.administrators.contains(who)], |r| r.get(0))?.collect()).map_err(broken)?;
        std::thread::scope(|all| {
            for part in open.chunks(open.len().div_ceil(8).max(1)) {
                // What can't be read now is told as it was. refresh() has logged why.
                all.spawn(move || part.iter().for_each(|id| { let _ = self.refresh(id, now); }));
            }
        });
        let fits = fits.join(" and ");
        let db = self.db()?;
        let total: i64 = db.query_row(&format!("select count(*) from pool where {fits}"), rusqlite::params_from_iter(&with), |r| r.get(0)).map_err(broken)?;
        let pools: Vec<(String, Pool)> = db.prepare(&format!("{POOL} where {fits} order by made desc, id limit {limit} offset {offset}")).and_then(|mut s| s.query_map(rusqlite::params_from_iter(&with), read)?.collect()).map_err(broken)?;
        Ok(json!({"total": total, "offset": offset, "limit": limit, "uploads": pools.iter().map(|(id, p)| self.told(who, id, p)).collect::<Vec<_>>()}))
    }

    /// Where a file of the report can be read for the next minutes.
    pub fn file(&self, caller: &Caller, id: &str, name: &str, now: i64) -> Result<String, Refused> {
        let (_, kind) = REPORT.iter().chain(&[(CHANGED, "text/tab-separated-values")]).find(|r| r.0 == name).ok_or_else(|| Refused(404, "not_found", "A report has no such file.".into()))?;
        let state = self.look(caller, id, now)?;
        if name == CHANGED && state["new_names"].is_null() {
            return Err(Refused(404, "not_found", "There are no new names for this report.".into()));
        }
        if state["state"] != "done" {
            return Err(Refused(409, "not_done", format!("There is no report yet: the state of this pool is {}.", state["state"].as_str().unwrap_or("unknown"))));
        }
        let cloud = &self.store()?.cloud;
        let query = [("response-content-disposition", format!("{}; filename=\"datamine-{id}-{name}\"", if name == "report.html" { "inline" } else { "attachment" })), ("response-content-type", (*kind).to_owned())];
        let folder = if name == CHANGED { "report/next" } else { "report" };
        Ok(cloud.signer.sign("s3", "GET", &cloud.storage, &format!("/uploads/{id}/{folder}/{name}"), &query, &[], TO_READ, now))
    }

    /// Marks a finished pool for the public data. It gets there with the next edition, not before.
    /// MycoMap.org may pass this on for its own pools, and says which administrator asked for it.
    pub fn release(&self, caller: &Caller, id: &str, body: &[u8], now: i64) -> Result<Value, Refused> {
        let who = self.person(caller)?;
        let (by, name) = if self.is_server(who) {
            let ask: Value = serde_json::from_slice(body).unwrap_or_default();
            (short(&ask["administrator"], "administrator, the MycoMap account number of who asked for the release,")?, Some(short(&ask["name"], "name, the name of that administrator,")?))
        } else {
            (who.to_owned(), None)
        };
        if !self.store()?.administrators.contains(&by) {
            return Err(Refused(403, "not_allowed", "Only DataMine's administrators can release a pool.".into()));
        }
        self.pool(who, id)?;
        // A newer version may have been finished since anyone looked.
        let newer: Vec<String> = self.db()?.prepare("select id from pool where replaces = ? and state in ('waiting', 'running')").and_then(|mut q| q.query_map([id], |r| r.get(0))?.collect()).map_err(broken)?;
        newer.iter().try_for_each(|n| self.refresh(n, now))?;
        let pool = self.look(caller, id, now)?;
        if pool["state"] != "done" {
            return Err(Refused(409, "not_done", "Only a pool with a report can be released.".into()));
        }
        if let (Some(newer), true) = (pool["replaced_by"].as_str(), pool["release_asked"].is_null()) {
            return Err(Refused(409, "replaced", format!("This pool was replaced by {newer}. Release that one.")));
        }
        self.db()?.execute("update pool set released = ?, released_by = ?, released_name = ? where id = ? and released is null", params![now, by, name, id]).map_err(broken)?;
        self.look(caller, id, now)
    }

    /// Gives a finished report the names of newer references. Reads and DM numbers stay as they are, and the report as it was is kept in storage.
    pub fn take_names(&self, caller: &Caller, id: &str, now: i64) -> Result<Value, Refused> {
        let who = self.person(caller)?;
        self.look(caller, id, now)?;
        let (cloud, pool) = (&self.store()?.cloud, self.pool(who, id)?);
        let Some(mut new) = pool.new_names() else {
            return Err(Refused(409, "no_new_names", "There are no new names for this report.".into()));
        };
        // Taken in one step, so that two requests at once don't copy over each other.
        if self.db()?.execute("update pool set new_names = null where id = ? and new_names = ? and state = 'done'", params![id, pool.new_names]).map_err(broken)? == 0 {
            return Err(Refused(409, "running", "This report is being changed already.".into()));
        }
        let mut change = || -> Result<(), String> {
            let version = new["of"].clone();
            // Once only: a second try would keep a report that is half new.
            if new["kept"] != true {
                cloud.copy_named(id, "report", &format!("report/before/{version}"), now)?;
                new["kept"] = true.into();
            }
            cloud.copy_named(id, "report/next", "report", now)?;
            let text = cloud.get(id, "status.json", now)?.ok_or("the pool has no state")?;
            let mut status: Value = serde_json::from_str(&text).map_err(|e| e.to_string())?;
            // Two reports never have one version.
            status["at"] = now.max(version.as_i64().unwrap_or(0) + 1).into();
            status["summary"]["named_with"] = new["named_with"].clone();
            cloud.put(id, "status.json", &status.to_string(), now)
        };
        if let Err(e) = change() {
            self.db()?.execute("update pool set new_names = ? where id = ? and new_names is null", params![new.to_string(), id]).map_err(broken)?;
            return Err(cloud_is_away(e));
        }
        self.look(caller, id, now)
    }

    pub fn is_on(&self) -> bool {
        self.0.is_some()
    }

    pub fn has_references(&self) -> bool {
        self.0.as_ref().is_some_and(|s| s.references.is_some())
    }

    /// MycoMap.org's list of the names it uses today: the one kept here, or today's. It is private, so only single names of it may be shown.
    pub fn names_in_use(&self, newest: bool) -> Option<Value> {
        let taxonomy = &self.0.as_ref()?.taxonomy;
        let text = if newest { taxonomy.latest() } else { std::fs::read_to_string(&taxonomy.kept).ok() };
        serde_json::from_str(&text?).ok()
    }

    /// What this server does by itself every few minutes: sends a new set of references to the storage, and looks once a month at what finished reports would say with
    /// them. Returns what a person should know.
    pub fn keep_names(&self, now: i64) -> Vec<String> {
        let Some(Store { references: Some(current), .. }) = &self.0 else { return Vec::new() };
        let mut tell: Vec<String> = current.parent().and_then(|sets| std::fs::read_to_string(sets.join("problem.txt")).ok()).into_iter().collect();
        let failed = |what: &str, e: Refused| format!("{what}: {}", e.2);
        tell.extend(self.send_references(current, now).err().map(|e| failed("The new references that name eDNA pools could not be sent to the storage, so the ones before are still used", e)));
        match self.look_at_names(now) {
            Ok(said) => tell.extend(said),
            Err(e) => tell.push(failed("The monthly look at the names of finished eDNA reports did not start", e)),
        }
        tell
    }

    /// references/now.json in the storage names the files of the set in use: {"references": the set, "files": {name: SHA-256}}. A file lies under its SHA-256, so what two sets share
    /// is there once. now.json comes last, so a machine never finds half a set.
    fn send_references(&self, current: &Path, now: i64) -> Result<(), Refused> {
        let away = |e: std::io::Error| { eprintln!("uploads: references: {e}"); Refused(500, "failed", e.to_string()) };
        let cloud = &self.store()?.cloud;
        // The link may be moved meanwhile.
        let folder = current.canonicalize().map_err(away)?;
        let about: Value = serde_json::from_slice(&std::fs::read(folder.join("about.json")).map_err(away)?).unwrap_or_default();
        let name = about["references"].as_str().ok_or_else(|| Refused(500, "failed", "about.json of the references has no name".into()))?;
        let sets: Vec<(String, HashMap<String, String>)> = self.db()?.prepare("select name, files from reference_set order by at desc, name desc")
            .and_then(|mut q| q.query_map([], |r| Ok((r.get(0)?, r.get::<_, String>(1)?)))?.collect::<Result<Vec<(String, String)>, _>>()).map_err(broken)?
            .into_iter().map(|(n, files)| (n, serde_json::from_str(&files).unwrap_or_default())).collect();
        if sets.first().is_some_and(|s| s.0 == name) {
            return Ok(());
        }
        let there: HashSet<&String> = sets.iter().flat_map(|s| s.1.values()).collect();
        let agent: ureq::Agent = ureq::Agent::config_builder().timeout_global(Some(Duration::from_secs(TO_SEND_REFERENCES.into()))).build().into();
        let put = |to: &str, bytes: &[u8]| agent.put(&cloud.of_references("PUT", to, now)).send(bytes).map(|_| ()).map_err(|e| cloud_is_away(said(&e)));
        let mut files = HashMap::new();
        for file in std::fs::read_dir(&folder).map_err(away)? {
            let file = file.map_err(away)?;
            let bytes = std::fs::read(file.path()).map_err(away)?;
            let sha: String = Sha256::digest(&bytes).iter().map(|b| format!("{b:02x}")).collect();
            if !there.contains(&sha) {
                put(&format!("files/{sha}"), &bytes)?;
            }
            files.insert(file.file_name().to_string_lossy().into_owned(), sha);
        }
        put("now.json", json!({"references": name, "files": files}).to_string().as_bytes())?;
        self.db()?.execute("insert or replace into reference_set (name, files, at) values (?, ?, ?)", params![name, json!(files).to_string(), now]).map_err(broken)?;
        // The oldest sets go, with the files that no other set has. A machine that started with one of them is long done.
        let old = sets.get(MOST_SETS - 1..).unwrap_or_default();
        let kept: HashSet<&String> = sets.iter().take(MOST_SETS - 1).flat_map(|s| s.1.values()).chain(files.values()).collect();
        for sha in old.iter().flat_map(|s| s.1.values()).filter(|sha| !kept.contains(sha)).collect::<HashSet<_>>() {
            agent.delete(&cloud.of_references("DELETE", &format!("files/{sha}"), now)).call().map_err(|e| cloud_is_away(said(&e)))?;
        }
        for (name, _) in old {
            self.db()?.execute("delete from reference_set where name = ?", [name]).map_err(broken)?;
        }
        Ok(())
    }

    /// Starts the monthly look when it is due, and takes over what one that is done found. Returns what a person should know.
    fn look_at_names(&self, now: i64) -> Result<Option<String>, Refused> {
        let store = self.store()?;
        let last: Option<(String, i64, String)> = self.db()?.query_row("select id, at, state from look order by at desc limit 1", [], |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?))).optional().map_err(broken)?;
        if let Some((id, at, _)) = last.as_ref().filter(|l| l.2 == "running") {
            let status: Value = store.cloud.get(id, "status.json", now).map_err(cloud_is_away)?.and_then(|t| serde_json::from_str(&t).ok()).unwrap_or_default();
            let (heard, silent) = (status["at"].as_i64().unwrap_or(*at), now - status["at"].as_i64().unwrap_or(*at) > SILENT);
            let state = match status["state"].as_str() { Some("done") => "done", Some("failed") => "failed", _ if silent => "failed", _ => return Ok(None) };
            let hours = (if silent && state == "failed" { now.min(at + LONGEST_RUN) } else { heard } - at).max(0) as f64 / 3600.0;
            let mut db = self.db()?;
            let all = db.transaction().map_err(broken)?;
            all.execute("update look set state = ?, minutes = ?, dollars = ? where id = ?", params![state, hours * 60.0, hours * DOLLARS_AN_HOUR, id]).map_err(broken)?;
            for (pool, new) in status["summary"].as_object().filter(|_| state == "done").into_iter().flatten() {
                all.execute("update pool set new_names = ? where id = ?", params![new.to_string(), pool]).map_err(broken)?;
            }
            all.commit().map_err(broken)?;
            return Ok((state == "failed").then(|| format!("The monthly look at the names of finished eDNA reports ({id}) did not work. No report changed. It is tried again in a week.")));
        }
        if last.is_some_and(|(_, at, state)| now - at < if state == "failed" { LOOK_AGAIN } else { LOOK_EVERY }) {
            return Ok(None);
        }
        // A report can have been put there by hand since anyone opened its pool, or before this server kept versions. The look has to be of the report as it is.
        let done: Vec<String> = self.db()?.prepare("select id from pool where state = 'done' and released is null and replaced_by is null")
            .and_then(|mut q| q.query_map([], |r| r.get(0))?.collect()).map_err(broken)?;
        for id in done {
            self.refresh(&id, now)?;
        }
        let pools: serde_json::Map<String, Value> = self.db()?.prepare("select id, json_extract(said, '$.report_version') from pool where state = 'done' and released is null and replaced_by is null and json_extract(said, '$.report_version') is not null")
            .and_then(|mut q| q.query_map([], |r| Ok((r.get(0)?, r.get::<_, i64>(1)?.into())))?.collect()).map_err(broken)?;
        if pools.is_empty() {
            return Ok(None);
        }
        let id = format!("names-{}", &crate::aws::stamp(now)[..8]);
        // Written down first: a look that can't start is not asked for again every few minutes.
        self.db()?.execute("insert or replace into look (id, at, state) values (?, ?, 'failed')", params![id, now]).map_err(broken)?;
        store.taxonomy.latest().map_or(Ok(()), |text| store.cloud.put(&id, "taxonomy.json", &text, now))
            .and_then(|_| store.cloud.put(&id, "job.json", &json!({"run": id, "pools": pools}).to_string(), now)).and_then(|_| store.cloud.start("names.sh", &id, &id, now)).map_err(cloud_is_away)?;
        self.db()?.execute("update look set state = 'running' where id = ?", [&id]).map_err(broken)?;
        Ok(None)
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
        let db = self.db()?;
        db.execute("update pool set replaced_by = null where replaced_by = ?", [id]).map_err(broken)?;
        db.execute("delete from pool where id = ?", [id]).map_err(broken)?;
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
