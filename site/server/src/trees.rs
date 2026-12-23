//! The tree of a search: built by Dikarya (dikarya.us), Alan Rockefeller's tree builder, from sequences that this server picks.
//!
//! A page asks for a tree and gets its key at once. The work goes on in a thread, and the page asks for the key until the tree is there.
//! Dikarya gets bases and labels, never the name a person gave a sequence or who they are. The same sequences give the same tree, so
//! it is built once and kept for a while, whoever asked first.

use serde_json::{json, Value};
use sha2::{Digest, Sha256};
use std::collections::{HashMap, VecDeque};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

const KEPT: Duration = Duration::from_secs(12 * 3600);
const MOST_KEPT: usize = 500;
/// Trees being built at once, for everyone here together. Dikarya is one person's server and others use it too.
const MOST_RUNNING: usize = 6;
/// Trees one person can start in `WINDOW`.
const MOST_EACH: usize = 30;
const WINDOW: Duration = Duration::from_secs(600);
const LONGEST_PAUSE: Duration = Duration::from_secs(15);
const PATIENCE: Duration = Duration::from_secs(20 * 60);
/// Fewer sequences than this beside the pasted one make no tree.
pub const FEWEST: usize = 3;
const DOWN: &str = "Dikarya, which builds the trees, could not be reached. Try again in a moment.";

/// Why a tree was not started: a status, a code and a sentence for the person.
#[derive(Debug)]
pub struct Refused(pub u16, pub &'static str, pub String);

#[derive(Clone)]
enum State {
    Running,
    /// The tree in Newick form.
    Done(String),
    Failed(String),
}

struct Build {
    at: Instant,
    state: State,
    /// Its page on Dikarya, once Dikarya has taken it.
    page: Option<String>,
    full: bool,
    /// The sequences in it, as `Edition::for_tree` describes them.
    about: Arc<Value>,
}

#[derive(Default)]
struct Memory {
    builds: HashMap<String, Build>,
    started: HashMap<String, VecDeque<Instant>>,
}

pub struct Trees {
    site: String,
    token: Option<String>,
    /// Whether the page asks for a tree with every search, or only when its tab is opened.
    pub every_search: bool,
    agent: ureq::Agent,
    pause: Duration,
    memory: Mutex<Memory>,
}

impl Trees {
    /// Reads DATAMINE_DIKARYA_TOKEN and DATAMINE_TREES (search, the default, or tab) and, for tests, DATAMINE_DIKARYA_SITE. Without a token there are no trees.
    pub fn from_env(get: impl Fn(&str) -> Option<String>) -> (Trees, Vec<String>) {
        let token = get("DATAMINE_DIKARYA_TOKEN").map(|t| t.trim().to_owned()).filter(|t| !t.is_empty());
        let (every_search, alerts) = match get("DATAMINE_TREES").as_deref().map(str::trim) {
            None | Some("" | "search") => (true, vec![]),
            Some("tab") => (false, vec![]),
            Some(other) => (false, vec![format!("DATAMINE_TREES is {other:?}, not search or tab: a tree is built only when its tab is opened")]),
        };
        let site = get("DATAMINE_DIKARYA_SITE").filter(|s| !s.trim().is_empty()).unwrap_or_else(|| "https://dikarya.us".into());
        (Trees::new(&site, token, every_search, Duration::from_secs(2)), alerts)
    }

    pub fn new(site: &str, token: Option<String>, every_search: bool, pause: Duration) -> Trees {
        let agent = ureq::Agent::config_builder()
            .http_status_as_error(false)
            .max_redirects(0) // the token goes to Dikarya and nowhere else
            .timeout_global(Some(Duration::from_secs(60)))
            .user_agent("MycoMap-DataMine (+https://datamine.mycomap.org)")
            .build()
            .into();
        Trees { site: site.trim_end_matches('/').to_owned(), token, every_search, agent, pause, memory: Mutex::default() }
    }

    /// What the page needs to know before it asks for a tree.
    pub fn ready(&self) -> Value {
        json!({"ready": self.token.is_some(), "every_search": self.every_search})
    }

    /// Whether this person may ask for a tree, before any sequence is picked for it.
    pub fn may_ask(&self, person: Option<&str>) -> Result<String, Refused> {
        if self.token.is_none() {
            return Err(Refused(503, "not_set_up", "Trees are not switched on here yet.".into()));
        }
        person.map(str::to_owned).ok_or_else(|| Refused(403, "sign_in_needed", "Trees need a MycoMap sign-in.".into()))
    }

    /// Starts a tree of the sequences that were picked, unless it is there already, and says where it stands.
    pub fn build(self: &Arc<Self>, person: &str, mut about: Value, full: bool) -> Result<Value, Refused> {
        let fasta = about.as_object_mut().and_then(|a| a.remove("fasta")).and_then(|f| f.as_str().map(str::to_owned)).unwrap_or_default();
        let count = about["sequences"].as_array().map_or(0, Vec::len);
        if count < FEWEST {
            return Err(Refused(422, "too_few", format!("A tree needs at least {FEWEST} sequences besides yours, and {count} fit these choices.")));
        }
        let key: String = Sha256::digest(format!("{full}\n{fasta}")).iter().take(16).map(|b| format!("{b:02x}")).collect();
        let now = Instant::now();
        {
            let mut memory = self.memory.lock().expect("no thread stops while holding it");
            memory.builds.retain(|_, b| matches!(b.state, State::Running) || now.duration_since(b.at) < KEPT);
            // A tree that failed is tried again when it is asked for again.
            if memory.builds.get(&key).is_some_and(|b| !matches!(b.state, State::Failed(_))) {
                return Ok(Trees::answer(&key, &memory.builds[&key]));
            }
            if memory.builds.values().filter(|b| matches!(b.state, State::Running)).count() >= MOST_RUNNING {
                return Err(Refused(503, "busy", "Many trees are being built. Try again in a minute.".into()));
            }
            memory.started.retain(|_, times| times.back().is_some_and(|t| now.duration_since(*t) < WINDOW));
            let mine = memory.started.entry(person.to_owned()).or_default();
            while mine.front().is_some_and(|t| now.duration_since(*t) >= WINDOW) {
                mine.pop_front();
            }
            if mine.len() >= MOST_EACH {
                return Err(Refused(429, "too_many", format!("You can start {MOST_EACH} trees in 10 minutes. Try again in a few minutes.")));
            }
            mine.push_back(now);
            if memory.builds.len() >= MOST_KEPT {
                let oldest = memory.builds.iter().filter(|(_, b)| !matches!(b.state, State::Running)).min_by_key(|(_, b)| b.at).map(|(k, _)| k.clone());
                oldest.and_then(|k| memory.builds.remove(&k));
            }
            memory.builds.insert(key.clone(), Build { at: now, state: State::Running, page: None, full, about: Arc::new(about) });
        }
        let (this, of) = (self.clone(), key.clone());
        std::thread::spawn(move || {
            let run = std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| this.run(&of, &fasta, full)));
            let state = match run {
                Ok(Ok(newick)) => State::Done(newick),
                Ok(Err(why)) => State::Failed(why),
                Err(_) => State::Failed("The tree could not be read.".into()),
            };
            this.change(&of, |b| (b.at, b.state) = (Instant::now(), state));
        });
        self.look(&key).ok_or(Refused(500, "failed", "The tree could not be started.".into()))
    }

    /// Where a tree stands, by its key. None if there is no such tree, or it is no longer kept.
    pub fn look(&self, key: &str) -> Option<Value> {
        self.memory.lock().expect("no thread stops while holding it").builds.get(key).map(|b| Trees::answer(key, b))
    }

    fn answer(key: &str, b: &Build) -> Value {
        let mut out = json!({"key": key, "method": if b.full { "full" } else { "fast" }, "page": b.page});
        match &b.state {
            State::Running => out["status"] = "running".into(),
            State::Failed(why) => (out["status"], out["message"]) = ("failed".into(), why.as_str().into()),
            State::Done(newick) => (out["status"], out["newick"], out["about"]) = ("done".into(), newick.as_str().into(), (*b.about).clone()),
        }
        out
    }

    fn change(&self, key: &str, with: impl FnOnce(&mut Build)) {
        if let Some(b) = self.memory.lock().expect("no thread stops while holding it").builds.get_mut(key) {
            with(b);
        }
    }

    // ------------------------------------------------------------ talking to Dikarya

    /// One request to Dikarya's API. A Err with true can be tried again.
    fn call(&self, path: &str, send: Option<(&Value, &str)>) -> Result<String, (bool, String)> {
        let address = format!("{}/api/v1/{path}", self.site);
        let bearer = format!("Bearer {}", self.token.as_deref().unwrap_or(""));
        let answer = match send {
            Some((body, key)) => self.agent.post(&address).header("authorization", bearer).header("content-type", "application/json").header("idempotency-key", key).send(body.to_string()),
            None => self.agent.get(&address).header("authorization", bearer).call(),
        };
        let down = |e: ureq::Error| {
            eprintln!("trees: {path}: {e}");
            (true, DOWN.to_owned())
        };
        let mut answer = answer.map_err(down)?;
        let status = answer.status().as_u16();
        let body = answer.body_mut().with_config().limit(16 << 20).read_to_string().map_err(down)?;
        if (200..300).contains(&status) {
            return Ok(body);
        }
        eprintln!("trees: {path} answered {status}: {}", body.chars().take(300).collect::<String>());
        Err(match status {
            401 | 403 => (false, "Dikarya did not accept DataMine’s token, so trees can’t be built right now.".into()),
            400 | 413 | 422 => (false, "Dikarya could not build a tree from these sequences.".into()),
            429 => (true, "Dikarya has too many trees waiting. Try again in a few minutes.".into()),
            _ => (true, DOWN.into()),
        })
    }

    fn run(&self, key: &str, fasta: &str, full: bool) -> Result<String, String> {
        // The steps of the trees on MycoMap.org.
        let mut ask = json!({"input_type": "pasted_sequence", "sequence": fasta, "notes": "DataMine search", "alignment_method": "mafft", "trimming_method": "trimal_gappy",
            "trim_terminal_overhangs": true, "fix_orientation": true, "tree_method": if full { "iqtree" } else { "iqtree_fast" }});
        if full {
            (ask["bootstrap"], ask["alrt_replicates"]) = (1000.into(), 1000.into());
        }
        let read = |text: String| serde_json::from_str::<Value>(&text).map(|mut v| v["data"].take()).unwrap_or(Value::Null);
        // The key makes Dikarya answer with the same job if this is sent twice.
        let mut job = read(self.call("jobs", Some((&ask, &format!("datamine-{key}")))).map_err(|e| e.1)?);
        let id = job["id"].as_str().filter(|id| !id.is_empty() && id.bytes().all(|c| c.is_ascii_alphanumeric() || b"-_".contains(&c))).ok_or("Dikarya’s answer could not be read.")?.to_owned();
        let page = format!("{}/job/{id}", self.site);
        self.change(key, |b| b.page = Some(page));
        let (since, mut pause) = (Instant::now(), self.pause);
        loop {
            match job["status"].as_str().unwrap_or("") {
                "completed" => break,
                "failed" | "error" => {
                    eprintln!("trees: job {id} failed: {}", job["error"]);
                    return Err("Dikarya could not build a tree from these sequences.".into());
                }
                _ => {}
            }
            if since.elapsed() > PATIENCE {
                return Err("Dikarya is taking too long. Its own page may show the tree later.".into());
            }
            std::thread::sleep(pause);
            pause = (pause * 5 / 4).min(LONGEST_PAUSE);
            match self.call(&format!("jobs/{id}"), None) {
                Ok(text) => job = read(text),
                Err((true, _)) => {} // asked again after the next pause, until the time is up
                Err((false, why)) => return Err(why),
            }
        }
        let newick = self.call(&format!("jobs/{id}/files/tree.newick"), None).map_err(|e| e.1)?;
        if newick.trim_start().starts_with('(') { Ok(newick.trim().to_owned()) } else { Err("Dikarya’s tree could not be read.".into()) }
    }
}
