//! MycoBLAST beside the DataMine search: MycoMap, GenBank, Types, UNITE and Trash.
//!
//! The searches run on mycomap.org, through its own API and under the account of the person who asked, so they are in that person's own
//! MycoBLAST history there. This server proves itself with a key that only it and mycomap.org hold. Nothing is sent until a person asks for one database. The page asks again every few seconds until the matches are
//! there, because GenBank can take minutes. Each search has a thread of its own, and what it found is kept in memory for a while.
//!
//! Names, places, validation and adjusted identity all come from mycomap.org's answers. None of its rules are worked out here.

use serde_json::{json, Value};
use std::collections::{BTreeSet, HashMap, VecDeque};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

/// How long matches are kept, so that going back to a tab does not search again.
const KEPT: Duration = Duration::from_secs(2 * 3600);
const MOST_KEPT: usize = 300;
const MOST_RUNNING: usize = 24;
/// Searches one person can start in `WINDOW`. mycomap.org has limits of its own for each person.
const MOST_EACH: usize = 15;
const WINDOW: Duration = Duration::from_secs(600);
/// Between two looks at a long search. Everyone here reaches mycomap.org from one address, which has 1,500 requests in 15 minutes.
const LONGEST_PAUSE: Duration = Duration::from_secs(30);
const MOST_MATCHES: usize = 100;
/// Names asked for in one request.
const BATCH: usize = 100;
const SHORTEST: usize = 50;
const LONGEST: usize = 5000;
const DOWN: &str = "MycoBLAST could not be reached. Try again in a moment.";
const KEY_REFUSED: &str = "MycoMap.org did not accept DataMine’s key, so MycoBLAST can’t run here right now.";
const NOT_LINKED: &str = "Your MycoMap.org account isn’t linked to MycoMap.com yet, and MycoBLAST needs that link. In your MycoMap.org profile, open Settings and choose Confirm email. Then try again.";

#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash)]
pub enum Database {
    MycoMap,
    GenBank,
    Types,
    Unite,
    Trash,
}

impl Database {
    fn of(name: &str) -> Option<Database> {
        Some(match name {
            "mycomap" => Database::MycoMap,
            "genbank" => Database::GenBank,
            "types" => Database::Types,
            "unite" => Database::Unite,
            "trash" => Database::Trash,
            _ => return None,
        })
    }

    /// Its name in a job's addresses on mycomap.org.
    fn path(self) -> &'static str {
        match self {
            Database::MycoMap => "local",
            Database::GenBank => "ncbi",
            Database::Types => "types",
            Database::Unite => "unite",
            Database::Trash => "trash",
        }
    }

    fn patience(self) -> Duration {
        Duration::from_secs(60 * match self { Database::MycoMap => 5, Database::GenBank => 40, _ => 15 })
    }
}

/// Why a search was not started: a status, a code and a sentence for the person.
#[derive(Debug, PartialEq)]
pub struct Refused(pub u16, pub &'static str, pub String);

fn refuse<T>(status: u16, code: &'static str, message: impl Into<String>) -> Result<T, Refused> {
    Err(Refused(status, code, message.into()))
}

enum Search {
    Running,
    Done(Arc<Value>),
    Failed(String),
}

/// A sequence sent to MycoBLAST. GenBank is slow and shared by everyone, so a job includes it only when it was asked for.
struct Job {
    number: u64,
    genbank: bool,
}

type Slot = Arc<Mutex<Option<Job>>>;

/// Somebody's sequence. Two people with the same sequence have a search each, because each is in its owner's history.
#[derive(Clone, PartialEq, Eq, Hash)]
struct Query {
    person: String,
    bases: String,
}

#[derive(Default)]
struct Memory {
    searches: HashMap<(Database, Query), (Instant, Search)>,
    /// One slot for each query, held while it is being sent, so that two tabs opened together send it once.
    jobs: HashMap<Query, (Instant, Slot)>,
    started: HashMap<String, VecDeque<Instant>>,
}

pub struct MycoBlast {
    site: String,
    key: Option<String>,
    agent: ureq::Agent,
    /// Between two looks at a search that is still running.
    pause: Duration,
    memory: Mutex<Memory>,
}

struct Reply {
    status: u16,
    wait: Option<u64>,
    body: String,
}

impl Reply {
    fn json(&self) -> Value {
        serde_json::from_str(&self.body).unwrap_or(Value::Null)
    }
}

impl MycoBlast {
    /// Reads DATAMINE_MYCOBLAST_KEY and, for tests, DATAMINE_MYCOBLAST_SITE. Without a key the tabs say that they are not switched on.
    pub fn from_env(get: impl Fn(&str) -> Option<String>) -> MycoBlast {
        let site = get("DATAMINE_MYCOBLAST_SITE").filter(|s| !s.trim().is_empty()).unwrap_or_else(|| "https://mycomap.org".into());
        let key = get("DATAMINE_MYCOBLAST_KEY").map(|k| k.trim().to_owned()).filter(|k| !k.is_empty());
        MycoBlast::new(&site, key, Duration::from_secs(5))
    }

    pub fn new(site: &str, key: Option<String>, pause: Duration) -> MycoBlast {
        let agent = ureq::Agent::config_builder()
            .http_status_as_error(false)
            .max_redirects(0) // the key goes to mycomap.org and nowhere else
            .timeout_global(Some(Duration::from_secs(90)))
            .user_agent("MycoMap-DataMine (+https://datamine.mycomap.org)")
            .build()
            .into();
        MycoBlast { site: site.trim_end_matches('/').to_owned(), key, agent, pause, memory: Mutex::default() }
    }

    /// The matches of a sequence in one database, or that the search is still running. The first time it is asked, it starts.
    pub fn ask(self: &Arc<Self>, person: Option<&str>, body: &[u8]) -> Result<Value, Refused> {
        if self.key.is_none() {
            return refuse(503, "not_set_up", "MycoBLAST is not switched on here yet.");
        }
        let Some(person) = person else { return refuse(403, "sign_in_needed", "MycoBLAST searches need a MycoMap sign-in.") };
        let asked: Value = serde_json::from_slice(body).unwrap_or(Value::Null);
        let Some(database) = asked["database"].as_str().and_then(Database::of) else {
            return refuse(400, "bad_request", "database is mycomap, genbank, types, unite or trash.");
        };
        let bases = read_bases(asked["bases"].as_str().unwrap_or(""))?;

        let now = Instant::now();
        let mut memory = self.memory.lock().expect("no thread stops while holding it");
        memory.searches.retain(|_, (at, search)| matches!(search, Search::Running) || now.duration_since(*at) < KEPT);
        memory.jobs.retain(|_, (at, slot)| now.duration_since(*at) < KEPT || Arc::strong_count(slot) > 1);
        let key = (database, Query { person: person.to_owned(), bases });
        match memory.searches.get(&key) {
            Some((_, Search::Running)) => return Ok(json!({"status": "running"})),
            Some((_, Search::Done(found))) => return Ok(json!({"status": "done", "result": **found})),
            Some((_, Search::Failed(why))) => {
                // Said once. Asking again after that is trying again.
                let why = why.clone();
                memory.searches.remove(&key);
                let code = if why == NOT_LINKED { "not_linked" } else { "failed" };
                return Ok(json!({"status": "failed", "code": code, "message": why}));
            }
            None => {}
        }
        if memory.searches.values().filter(|(_, s)| matches!(s, Search::Running)).count() >= MOST_RUNNING {
            return refuse(503, "busy", "Many MycoBLAST searches are running. Try again in a minute.");
        }
        memory.started.retain(|_, times| times.back().is_some_and(|t| now.duration_since(*t) < WINDOW));
        let mine = memory.started.entry(person.to_owned()).or_default();
        while mine.front().is_some_and(|t| now.duration_since(*t) >= WINDOW) {
            mine.pop_front();
        }
        if mine.len() >= MOST_EACH {
            return refuse(429, "too_many", format!("You can start {MOST_EACH} MycoBLAST searches in 10 minutes. Try again in a few minutes."));
        }
        mine.push_back(now);
        if memory.searches.len() >= MOST_KEPT {
            let oldest = memory.searches.iter().filter(|(_, (_, s))| !matches!(s, Search::Running)).min_by_key(|(_, (at, _))| *at).map(|(k, _)| k.clone());
            if let Some(oldest) = oldest {
                memory.searches.remove(&oldest);
            }
        }
        memory.searches.insert(key.clone(), (now, Search::Running));
        drop(memory);

        let this = self.clone();
        std::thread::spawn(move || {
            let run = std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| this.run(key.0, &key.1)));
            let end = match run {
                Ok(Ok(found)) => Search::Done(Arc::new(found)),
                Ok(Err(why)) => Search::Failed(why),
                Err(_) => Search::Failed("The MycoBLAST results could not be read.".into()),
            };
            this.memory.lock().expect("no thread stops while holding it").searches.insert(key, (Instant::now(), end));
        });
        Ok(json!({"status": "running"}))
    }

    // ------------------------------------------------------------ talking to mycomap.org

    /// Sends the key, and whose search it is, only where a search is started: everything else there is open to anyone.
    fn call(&self, path: &str, body: Option<&Value>, person: Option<&str>) -> Result<Reply, String> {
        let address = format!("{}/api/{path}", self.site);
        let vouched = self.key.as_deref().zip(person);
        let answer = match body {
            Some(body) => {
                let mut request = self.agent.post(&address).header("content-type", "application/json");
                if let Some((key, person)) = vouched {
                    request = request.header("x-datamine-key", key).header("x-datamine-user", person);
                }
                request.send(body.to_string())
            }
            None => {
                let mut request = self.agent.get(&address);
                if let Some((key, person)) = vouched {
                    request = request.header("x-datamine-key", key).header("x-datamine-user", person);
                }
                request.call()
            }
        };
        let mut answer = answer.map_err(|e| {
            eprintln!("mycoblast: {path}: {e}");
            DOWN.to_owned()
        })?;
        let wait = answer.headers().get("retry-after").and_then(|v| v.to_str().ok()?.parse().ok());
        let body = answer.body_mut().with_config().limit(64 << 20).read_to_string().map_err(|e| {
            eprintln!("mycoblast: {path}: {e}");
            DOWN.to_owned()
        })?;
        Ok(Reply { status: answer.status().as_u16(), wait, body })
    }

    fn refusal(&self, what: &str, reply: &Reply) -> String {
        eprintln!("mycoblast: {what} answered {}: {}", reply.status, reply.body.chars().take(300).collect::<String>());
        let answer = reply.json();
        match reply.status {
            _ if answer["code"] == "not_linked" => NOT_LINKED.into(),
            _ if answer["code"] == "account_unavailable" => "MycoMap.org can’t find your account or it is closed, so MycoBLAST can’t run. Sign out of DataMine and sign in again.".into(),
            _ if answer["code"] == "not_configured" => KEY_REFUSED.into(),
            400 | 422 => answer["error"].as_str().unwrap_or("MycoBLAST could not search this sequence.").to_owned(),
            401 | 403 => KEY_REFUSED.into(),
            429 => "You have started many MycoBLAST searches in the last few minutes. Try again in 10 minutes.".into(),
            _ => DOWN.into(),
        }
    }

    /// The number of the job that holds this person's sequence, sending it if it has not been sent.
    fn job(&self, query: &Query, genbank: bool) -> Result<u64, String> {
        let slot = {
            let mut memory = self.memory.lock().expect("no thread stops while holding it");
            memory.jobs.entry(query.clone()).or_insert_with(|| (Instant::now(), Slot::default())).1.clone()
        };
        let mut job = slot.lock().unwrap_or_else(|e| e.into_inner());
        if let Some(job) = job.as_ref().filter(|j| j.genbank || !genbank) {
            return Ok(job.number);
        }
        let body = json!({"type": "sequence", "input": query.bases, "title": "DataMine search", "limit": MOST_MATCHES, "localOnly": !genbank});
        let reply = self.call("mycoblast/submit", Some(&body), Some(&query.person))?;
        if reply.status != 200 {
            return Err(self.refusal("submit", &reply));
        }
        let number = &reply.json()["job_id"];
        let number = number.as_u64().or_else(|| number.as_str()?.parse().ok()).ok_or(DOWN)?;
        *job = Some(Job { number, genbank });
        Ok(number)
    }

    fn run(&self, database: Database, query: &Query) -> Result<Value, String> {
        let began = Instant::now();
        let job = self.job(query, database == Database::GenBank)?;
        let report = match database {
            Database::MycoMap | Database::GenBank => self.own_report(job, database, began)?,
            _ => self.extra_report(job, database, &query.person, began)?,
        };
        let mut matches = read_report(&report, database)?;
        let complete = self.describe(&mut matches, database);
        Ok(json!({"job": job, "address": format!("{}/mycoblast/{job}", self.site), "complete": complete, "matches": matches}))
    }

    /// Between two looks at a search that began at `began`, or an error if it has taken too long.
    fn rest(&self, began: Instant, database: Database, wait: Option<u64>) -> Result<(), String> {
        let gone = began.elapsed();
        let pause = pause(self.pause, gone, wait);
        if gone + pause > database.patience() {
            return Err("This search is taking much longer than usual. Try again later.".into());
        }
        std::thread::sleep(pause);
        Ok(())
    }

    /// MycoMap and GenBank are searched when the sequence is sent. This waits for one of them.
    fn own_report(&self, job: u64, database: Database, began: Instant) -> Result<String, String> {
        let mut misses = 0;
        loop {
            let reply = self.call(&format!("mycoblast/{job}"), None, None);
            let status = reply.as_ref().map(|r| if r.status == 200 { r.json() } else { Value::Null }).unwrap_or(Value::Null);
            let half = &status[database.path()];
            if half["has_results"] == true {
                let report = self.call(&format!("mycoblast/{job}/{}", database.path()), None, None)?;
                if report.status == 200 {
                    return Ok(report.body);
                }
            }
            if half["status"].as_str().is_some_and(|s| ["failed", "error"].contains(&s.to_lowercase().as_str())) {
                return Err("MycoBLAST could not finish this search. Try again in a moment.".into());
            }
            if database == Database::GenBank && status["ncbi_service"]["state"] == "unavailable" {
                return Err("GenBank’s search service is down right now. The other databases still work.".into());
            }
            // One missed look is not a failed search.
            misses = if status.is_null() || half["has_results"] == true { misses + 1 } else { 0 };
            if misses > 5 {
                return Err(DOWN.into());
            }
            self.rest(began, database, None)?;
        }
    }

    /// Types, UNITE and Trash are searched when they are first asked for, one search at a time for everyone.
    fn extra_report(&self, job: u64, database: Database, person: &str, began: Instant) -> Result<String, String> {
        let path = format!("mycoblast/{job}/{}", database.path());
        loop {
            let reply = self.call(&path, None, Some(person))?;
            match reply.status {
                200 => return Ok(reply.body),
                202 => {}
                503 if reply.json()["busy"] == true => {}
                _ => return Err(self.refusal(&path, &reply)),
            }
            self.rest(began, database, reply.wait)?;
        }
    }

    // ------------------------------------------------------------ what the matches are

    /// Adds identity, names, places and validation. False if some of it could not be read: the matches are still worth showing.
    fn describe(&self, matches: &mut Vec<Value>, database: Database) -> bool {
        if matches.is_empty() {
            return true;
        }
        let mut complete = true;
        let mut lookup = |path: &str, body: Option<Value>| -> Value {
            match self.call(path, body.as_ref(), None) {
                Ok(r) if r.status == 200 => r.json(),
                other => {
                    eprintln!("mycoblast: {} answered {}", path.split('?').next().unwrap_or(""), other.map_or(0, |r| r.status));
                    complete = false;
                    Value::Null
                }
            }
        };

        let pairs: Vec<Value> = matches.iter().enumerate().map(|(i, m)| json!({"num": i, "queryAligned": m["query"], "subjectAligned": m["match"]})).collect();
        let scores = lookup("mycoblast/adjusted-identity/batch", Some(json!({"alignments": pairs})));
        for (i, m) in matches.iter_mut().enumerate() {
            let score = &scores["results"][i.to_string()];
            if let (Some(identity), Some(marks)) = (score["identity"].as_f64(), score["score_aligned"].as_str()) {
                m["adjusted"] = identity.into();
                m["score"] = marks.into();
            }
        }

        let records = texts(matches, "sequence_id");
        for some in records.chunks(BATCH) {
            let answer = lookup(&format!("mycomap/sequences/batch?ids={}", some.join(",")), None);
            add_records(matches, some, &answer, database);
        }
        let observations = texts(matches, "observation");
        if !observations.is_empty() {
            let answer = lookup("mycoblast/hit-observations", Some(json!({"observations": observations})));
            for m in matches.iter_mut() {
                let seen = &answer["observations"][m["observation"].as_str().unwrap_or("")];
                if !seen.is_object() {
                    continue;
                }
                if m["name"].is_null() {
                    m["name"] = text(&seen["name"]);
                }
                if let Some(place) = place(&seen["state"], &seen["country"]) {
                    m["place"] = place.into();
                }
                m["when"] = text(&seen["observedOn"]);
                m["by"] = text(&seen["by"]);
            }
        }
        let accessions = texts(matches, "accession");
        if !accessions.is_empty() {
            let answer = lookup("mycoblast/genbank-curation", Some(json!({"accessions": accessions})));
            for m in matches.iter_mut() {
                let known = &answer["results"][m["accession"].as_str().unwrap_or("")];
                if !known.is_object() {
                    continue;
                }
                if database == Database::GenBank {
                    if known["scientificName"].is_string() {
                        m["name"] = text(&known["scientificName"]);
                    }
                    m["type"] = (known["isType"] == true).into();
                }
                let at = embedded(&known["location"]);
                if let Some(place) = place(&at["state"], &at["country"]) {
                    m["place"] = place.into();
                }
            }
        }
        complete
    }
}

/// How long to wait before the next look: longer the longer a search has run, up to `LONGEST_PAUSE`, and never less than
/// mycomap.org asks for.
fn pause(shortest: Duration, gone: Duration, wait: Option<u64>) -> Duration {
    (gone / 10).min(LONGEST_PAUSE).max(shortest).max(Duration::from_secs(wait.unwrap_or(0).min(60)))
}

/// The bases of one pasted sequence, or why they can't be searched.
fn read_bases(text: &str) -> Result<String, Refused> {
    let bases: String = text.chars().filter(|c| !c.is_whitespace() && !c.is_ascii_digit() && *c != '-').map(|c| c.to_ascii_uppercase()).collect();
    if let Some(odd) = bases.chars().find(|c| !"ACGTURYKMSWBDHVN".contains(*c)) {
        return refuse(400, "bad_request", format!("{odd:?} is not a code for a base."));
    }
    if !(SHORTEST..=LONGEST).contains(&bases.len()) {
        return refuse(400, "bad_request", format!("MycoBLAST searches {SHORTEST} to {LONGEST} bases here. This sequence has {}.", bases.len()));
    }
    Ok(bases)
}

/// A field's different texts.
fn texts(matches: &[Value], field: &str) -> Vec<String> {
    matches.iter().filter_map(|m| m[field].as_str().map(str::to_owned)).collect::<BTreeSet<_>>().into_iter().collect()
}

/// A text with something in it, or null.
fn text(v: &Value) -> Value {
    v.as_str().map(str::trim).filter(|s| !s.is_empty()).map_or(Value::Null, Value::from)
}

/// Some fields hold JSON written as text.
pub(crate) fn embedded(v: &Value) -> Value {
    v.as_str().map_or_else(|| v.clone(), |s| serde_json::from_str(s).unwrap_or(Value::Null))
}

/// "Indiana, US" or "Italy": never anything finer than a state.
pub(crate) fn place(state: &Value, country: &Value) -> Option<String> {
    let part = |v: &Value| v.as_str().map(|s| s.trim().to_owned()).filter(|s| !s.is_empty());
    let country = part(country).map(|c| match c.as_str() {
        "USA" | "United States" => "US".to_owned(),
        "Canada" => "CA".to_owned(),
        _ => c,
    });
    match (part(state), country) {
        (Some(state), Some(country)) => Some(format!("{state}, {country}")),
        (state, country) => state.or(country),
    }
}

/// Adds what MycoMap answered about the sequences it was asked for. One it no longer has a record of isn't validated by anything.
fn add_records(matches: &mut Vec<Value>, asked: &[String], answer: &Value, database: Database) {
    let Some(records) = answer["sequences"].as_array() else { return };
    let known: HashMap<&str, &Value> = records.iter().filter_map(|s| Some((s["id"].as_str()?, s))).collect();
    matches.retain_mut(|m| {
        let id = m["sequence_id"].as_str().unwrap_or("").to_owned();
        if let Some(record) = known.get(id.as_str()) {
            return add_record(m, record, database);
        }
        if database == Database::MycoMap && asked.contains(&id) {
            m["validation"] = "not assessed".into();
        }
        true
    });
}

/// What MycoMap's record of a sequence says. False if the record has been thrown out since the search.
fn add_record(m: &mut Value, record: &Value, database: Database) -> bool {
    if database != Database::Trash && (record["approvalStatus"] == "trash" || record["categoryName"].as_str().is_some_and(|c| c.eq_ignore_ascii_case("ONT Trashcan"))) {
        return false;
    }
    if record["scientificName"].is_string() {
        m["name"] = text(&record["scientificName"]);
    }
    let number = |v: &Value| v.as_u64().map(|n| n.to_string()).or_else(|| v.as_str().filter(|s| s.parse::<u64>().is_ok()).map(str::to_owned)).filter(|n| n != "0");
    let from = [("inat", "inatObservationId"), ("mo", "moObservationId")].iter().find_map(|(site, field)| Some(format!("{site}:{}", number(&record[*field])?)))
        .or_else(|| portal_number(record).map(|n| format!("mp:{n}")));
    m["observation"] = from.map_or(Value::Null, Value::from);
    let at = embedded(&record["location"]);
    if let Some(place) = place(&at["region"], &at["country"]) {
        m["place"] = place.into();
    }
    if database == Database::MycoMap {
        m["validation"] = match record["validationStatus"].as_str() {
            Some("rejected") => "rejected",
            Some("verified") => "validated",
            _ if record["validated"] == true => "validated",
            _ => "not assessed",
        }.into();
    }
    if let Some(flags) = record["flags"].as_array().filter(|f| !f.is_empty()) {
        m["flags"] = flags.iter().filter_map(Value::as_str).collect::<Vec<_>>().join(", ").into();
    }
    true
}

/// The number of a MyCoPortal collection. It has no field of its own: the title of the record that the sequence is attached to starts with
/// it ("1998959 - Collybia"), and the sequence's own title usually has it too ("A04-MICH169596-MP1998959.sub-1").
fn portal_number(record: &Value) -> Option<&str> {
    if record["platform"] != "mycoportal" {
        return None;
    }
    let digits = |s: &'_ str| s.bytes().take_while(u8::is_ascii_digit).count();
    let whole = |n: &&str| !n.is_empty() && !n.starts_with('0');
    let parent = record["species"]["parent"].as_str().and_then(|p| Some(p.split_once(" - ")?.0.trim())).filter(|n| digits(n) == n.len()).filter(whole);
    parent.or_else(|| {
        let title = record["title"].as_str()?;
        title.match_indices("MP").map(|(i, _)| &title[i + 2..]).map(|s| &s[..digits(s)]).find(whole)
    })
}

/// "<title> |sp=<name> |flags=<a,b>": the title and the named parts, as mycomap.org writes its own databases.
fn titled(def: &str) -> (&str, HashMap<&str, &str>) {
    let mut parts = def.split(" |");
    let title = parts.next().unwrap_or("").trim();
    (title, parts.filter_map(|p| p.split_once('=')).map(|(k, v)| (k.trim(), v.trim())).collect())
}

/// The matches in a BLAST report. Each hit is its best stretch.
fn read_report(report: &str, database: Database) -> Result<Vec<Value>, String> {
    let options = roxmltree::ParsingOptions { allow_dtd: true, ..Default::default() };
    let document = roxmltree::Document::parse_with_options(report, options).map_err(|e| {
        eprintln!("mycoblast: a report could not be read: {e}");
        "The MycoBLAST results could not be read. Try again in a moment.".to_owned()
    })?;
    if !document.root_element().has_tag_name("BlastOutput") {
        return Err("The MycoBLAST results could not be read. Try again in a moment.".into());
    }
    let hits = document.descendants().filter(|n| n.has_tag_name("Hit"));
    Ok(hits.filter_map(|hit| {
        let of = |node: roxmltree::Node, name: &str| node.children().find(|c| c.has_tag_name(name)).and_then(|c| c.text()).unwrap_or("").trim().to_owned();
        let hsp = hit.descendants().find(|n| n.has_tag_name("Hsp"))?;
        let number = |name: &str| of(hsp, name).parse::<u64>().ok();
        let (query, matched) = (of(hsp, "Hsp_qseq").to_uppercase(), of(hsp, "Hsp_hseq").to_uppercase());
        if query.is_empty() || query.len() != matched.len() {
            return None;
        }
        let same = number("Hsp_identity")? as f64 / query.len() as f64;
        let mut m = json!({
            "from": number("Hsp_query-from")?, "to": number("Hsp_query-to")?, "match_from": number("Hsp_hit-from")?, "match_to": number("Hsp_hit-to")?,
            "identity": (same * 10000.0).round() / 100.0, "adjusted": null, "score": null, "query": query, "match": matched,
            "name": null, "label": null, "url": null, "sequence_id": null, "accession": null, "observation": null,
            "place": null, "by": null, "when": null, "validation": null, "flags": null, "type": false, "group": null,
        });
        name_hit(&mut m, &of(hit, "Hit_id"), &of(hit, "Hit_accession"), &of(hit, "Hit_def"), database);
        Some(m)
    }).collect())
}

/// What the hit's own lines say it is.
fn name_hit(m: &mut Value, id: &str, accession: &str, def: &str, database: Database) {
    let genbank = |a: &str| format!("https://www.ncbi.nlm.nih.gov/nuccore/{a}");
    let own = |n: &str| format!("https://mycomap.org/sequences/{n}");
    let numeric = |s: &str| !s.is_empty() && s.bytes().all(|b| b.is_ascii_digit());
    let plain = |s: &str| !s.is_empty() && s.bytes().all(|b| b.is_ascii_alphanumeric() || b"_.-".contains(&b));
    let (title, parts) = titled(def);
    let bare = id.trim_start_matches("lcl|").trim_end_matches('|');
    let local = if accession.is_empty() { bare } else { accession.trim_start_matches("lcl|") };
    m["title"] = title.chars().take(300).collect::<String>().into();
    m["label"] = local.into();
    match database {
        Database::MycoMap | Database::Trash => {
            if let Some(n) = [local, bare].into_iter().find(|s| numeric(s)) {
                m["sequence_id"] = n.into();
                m["label"] = format!("MM{n}").into();
                // A sequence in Trash has no page of its own.
                m["url"] = if database == Database::MycoMap { own(n).into() } else { Value::Null };
            } else if database == Database::MycoMap {
                m["validation"] = "not assessed".into(); // without a number it has no record that could be validated
            }
            m["name"] = parts.get("sp").map_or(Value::Null, |s| text(&(*s).into()));
            m["flags"] = parts.get("flags").map_or(Value::Null, |s| text(&(*s).into()));
        }
        Database::GenBank => {
            let accession = local.split('.').next().unwrap_or(local);
            if plain(accession) {
                m["accession"] = accession.into();
                m["url"] = genbank(accession).into();
            }
        }
        Database::Types => {
            m["type"] = true.into();
            m["name"] = parts.get("sp").map_or(Value::Null, |s| text(&(*s).into()));
            let of = |mark: &str| [local, bare].into_iter().find_map(|s| s.strip_prefix(mark)).filter(|s| plain(s)).map(str::to_owned);
            if let Some(a) = of("N_") {
                m["url"] = genbank(&a).into();
                m["label"] = a.as_str().into();
                m["accession"] = a.into();
            } else if let Some(n) = of("M_").filter(|n| numeric(n)) {
                m["url"] = own(&n).into();
                m["label"] = format!("MM{n}").into();
                m["sequence_id"] = n.into();
            }
        }
        Database::Unite => {
            // UDB016651|k__Fungi;…;g__Odontia;s__Odontia_sp|SH1146664.10FU
            let mut fields = def.split_whitespace().next().unwrap_or("").split('|');
            let (accession, ranks, group) = (fields.next().unwrap_or(""), fields.next().unwrap_or(""), fields.next().unwrap_or(""));
            let name = ranks.split(';').filter_map(|r| r.split_once("__")).map(|(_, n)| n.replace('_', " ")).rfind(|n| !n.is_empty() && !n.eq_ignore_ascii_case("unidentified") && !n.to_lowercase().contains("incertae sedis"));
            m["name"] = name.map_or(Value::Null, |n| if n.ends_with(" sp") { format!("{n}.") } else { n }.into());
            m["title"] = accession.into();
            m["label"] = accession.into();
            if plain(group) {
                m["group"] = group.into(); // the species hypothesis, which many records share
                m["url"] = format!("https://unite.ut.ee/sh/{group}").into();
            }
            if plain(accession) && !accession.starts_with("UDB") {
                m["accession"] = accession.into();
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn report(id: &str, accession: &str, def: &str) -> String {
        let bases = "ACGT".repeat(15);
        format!("<?xml version=\"1.0\"?>\n<!DOCTYPE BlastOutput PUBLIC \"-//NCBI//NCBI BlastOutput/EN\" \"http://www.ncbi.nlm.nih.gov/dtd/NCBI_BlastOutput.dtd\">\n<BlastOutput><BlastOutput_iterations><Iteration><Iteration_hits><Hit><Hit_num>1</Hit_num><Hit_id>{id}</Hit_id><Hit_def>{def}</Hit_def><Hit_accession>{accession}</Hit_accession><Hit_len>60</Hit_len><Hit_hsps><Hsp><Hsp_query-from>1</Hsp_query-from><Hsp_query-to>60</Hsp_query-to><Hsp_hit-from>5</Hsp_hit-from><Hsp_hit-to>64</Hsp_hit-to><Hsp_identity>57</Hsp_identity><Hsp_qseq>{bases}</Hsp_qseq><Hsp_hseq>{bases}</Hsp_hseq></Hsp></Hit_hsps></Hit></Iteration_hits></Iteration></BlastOutput_iterations></BlastOutput>")
    }

    fn only(database: Database, id: &str, accession: &str, def: &str) -> Value {
        read_report(&report(id, accession, def), database).unwrap().remove(0)
    }

    #[test]
    fn each_databases_hits_get_a_label_a_link_and_the_name_they_carry() {
        let m = only(Database::MycoMap, "102017", "102017", "D02-1001181311786-1");
        assert_eq!((&m["label"], &m["url"], &m["identity"]), (&json!("MM102017"), &json!("https://mycomap.org/sequences/102017"), &json!(95.0)));
        assert_eq!(m["validation"], Value::Null, "its record says");
        assert_eq!(only(Database::MycoMap, "df-39-45-419", "df-39-45-419", "No number")["validation"], "not assessed");
        let m = only(Database::GenBank, "gi|2211451020|gb|ON059226.1|", "ON059226", "Cortinarius sp. 'IN48' isolate S.D. Russell");
        assert_eq!((&m["label"], &m["accession"], &m["url"]), (&json!("ON059226"), &json!("ON059226"), &json!("https://www.ncbi.nlm.nih.gov/nuccore/ON059226")));
        let m = only(Database::Types, "lcl|N_NR_153001", "N_NR_153001", "Cortinarius elatior ITS region |sp=Cortinarius elatior |type=holotype");
        assert_eq!((&m["name"], &m["accession"], &m["type"], &m["title"]), (&json!("Cortinarius elatior"), &json!("NR_153001"), &json!(true), &json!("Cortinarius elatior ITS region")));
        let m = only(Database::Types, "M_4411", "M_4411", "A type |sp=Russula x");
        assert_eq!((&m["sequence_id"], &m["accession"]), (&json!("4411"), &Value::Null));
        let m = only(Database::Unite, "UDB016651", "UDB016651", "UDB016651|k__Fungi;p__Basidiomycota;g__Odontia;s__Odontia_sp|SH1146664.10FU");
        assert_eq!((&m["name"], &m["label"], &m["group"], &m["accession"]), (&json!("Odontia sp."), &json!("UDB016651"), &json!("SH1146664.10FU"), &Value::Null));
        let m = only(Database::Trash, "lcl|77", "77", "Read 9 |sp=Mucor |flags=non-target,wrong-specimen");
        assert_eq!((&m["label"], &m["name"], &m["flags"], &m["url"]), (&json!("MM77"), &json!("Mucor"), &json!("non-target,wrong-specimen"), &Value::Null));
    }

    #[test]
    fn a_page_that_is_not_a_report_is_an_error_and_a_report_without_hits_is_not() {
        assert!(read_report("<html><body>Down</body></html>", Database::MycoMap).is_err());
        assert!(read_report("", Database::MycoMap).is_err());
        assert_eq!(read_report("<BlastOutput><BlastOutput_iterations/></BlastOutput>", Database::MycoMap), Ok(vec![]));
    }

    #[test]
    fn places_stop_at_the_state() {
        let record = json!({"location": "{\"region\":\"Pennsylvania\",\"county\":\"Westmoreland County\",\"country\":\"US\",\"name\":\"Westmoreland County, Pennsylvania, US\"}", "flags": []});
        let mut m = json!({});
        assert!(add_record(&mut m, &record, Database::MycoMap));
        assert_eq!(m["place"], "Pennsylvania, US");
        assert!(!m.to_string().contains("Westmoreland"));
        assert_eq!(place(&Value::Null, &json!("USA")).as_deref(), Some("US"));
    }

    #[test]
    fn a_match_carries_the_number_of_its_observation_on_any_of_the_three_sites() {
        let observation = |record: Value| {
            let mut m = json!({});
            add_record(&mut m, &record, Database::MycoMap);
            m["observation"].clone()
        };
        assert_eq!(observation(json!({"inatObservationId": 5, "moObservationId": null, "platform": "inaturalist"})), "inat:5");
        assert_eq!(observation(json!({"inatObservationId": null, "moObservationId": "520453"})), "mo:520453");
        let title = "A04-MICH169596-Box14-Tube10-Cab102-MP1998959.sub-1 ric=485 - 406368";
        assert_eq!(observation(json!({"platform": "mycoportal", "title": title, "species": {"parent": "1998960 - Collybia"}})), "mp:1998960", "the record it is attached to now");
        assert_eq!(observation(json!({"platform": "mycoportal", "title": title, "species": {"parent": "Collybia"}})), "mp:1998959");
        assert_eq!(observation(json!({"platform": "mycoportal", "title": "AMP-7 MP", "species": null})), Value::Null);
        assert_eq!(observation(json!({"platform": null, "title": title, "species": {"parent": "1998959 - Collybia"}})), Value::Null, "another site's number isn't taken for MyCoPortal's");
    }

    #[test]
    fn a_sequence_thrown_out_since_is_not_listed_except_in_trash() {
        let record = json!({"approvalStatus": "trash"});
        assert!(!add_record(&mut json!({}), &record, Database::MycoMap));
        assert!(add_record(&mut json!({}), &record, Database::Trash));
    }

    #[test]
    fn a_sequence_mycomap_has_no_record_of_is_not_validated_unless_it_could_not_say() {
        let after = |answer: Value, database| {
            let mut matches = vec![json!({"sequence_id": "1", "validation": null}), json!({"sequence_id": "2", "validation": null}), json!({"sequence_id": "3", "validation": null})];
            add_records(&mut matches, &["1".into(), "2".into()], &answer, database);
            matches.iter().map(|m| m["validation"].as_str().unwrap_or("unknown").to_owned()).collect::<Vec<_>>()
        };
        let answer = json!({"sequences": [{"id": "1", "validationStatus": "verified"}]});
        assert_eq!(after(answer.clone(), Database::MycoMap), ["validated", "not assessed", "unknown"], "3 wasn't asked for");
        assert_eq!(after(Value::Null, Database::MycoMap), ["unknown"; 3], "the lookup failed");
        assert_eq!(after(answer, Database::Types), ["unknown"; 3]);
    }

    #[test]
    fn only_bases_of_a_fair_length_are_sent() {
        assert_eq!(read_bases(&format!("1 {} \n61 acgu", "acgt".repeat(12))).unwrap(), "ACGT".repeat(12) + "ACGU");
        for bad in ["ACGT".to_owned(), "ACGT".repeat(1300), "ACGT".repeat(20) + "<b>"] {
            assert_eq!(read_bases(&bad).unwrap_err().0, 400);
        }
    }

    #[test]
    fn a_long_search_is_looked_at_less_and_less_often() {
        let shortest = Duration::from_secs(5);
        let after = |gone: u64, wait| pause(shortest, Duration::from_secs(gone), wait).as_secs();
        assert_eq!([after(0, None), after(50, None), after(120, None), after(2000, None)], [5, 5, 12, 30]);
        assert_eq!([after(0, Some(60)), after(0, Some(900)), after(2000, Some(5))], [60, 60, 30], "never sooner than asked for");

        // As many searches as can run at once, all new and all slow, with mycomap.org's limit of 1,500 requests in 15 minutes.
        let (mut gone, mut looks) = (Duration::ZERO, 0);
        while gone < Duration::from_secs(900) {
            looks += 1;
            gone += pause(shortest, gone, None);
        }
        assert!(looks * MOST_RUNNING < 1500, "{looks} looks each");
    }
}
