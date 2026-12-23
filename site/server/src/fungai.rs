//! FungAI on the home page: MycoMap.org's assistant, asked from here.
//!
//! There is one FungAI and it runs on MycoMap.org, which has its instructions, its data, its limits and its costs. This server passes a
//! signed-in person's question on, says who is asking, and hands the answer back as it is written. It proves itself with a key of its
//! own, apart from the one for MycoBLAST. Nothing a person asks is kept here.

use serde_json::{json, Map, Value};
use std::collections::HashMap;
use std::io::Read;
use std::pin::Pin;
use std::sync::{Arc, Mutex};
use std::task::{Context, Poll};
use std::time::Duration;
use tokio::sync::mpsc;

/// Answers being written at once, for everyone and for one person. Each has a thread.
const MOST_RUNNING: usize = 40;
const MOST_EACH: usize = 3;
/// MycoMap.org answers at once and then sends something at least every 15 seconds.
const FIRST_WORD: Duration = Duration::from_secs(30);
const LONGEST_ANSWER: Duration = Duration::from_secs(600);
/// What a question may consist of. MycoMap.org checks each part; anything else is not passed on.
const PARTS: [&str; 4] = ["userMessage", "messages", "sessionId", "images"];
const DOWN: &str = "FungAI can’t be reached right now. Try again in a moment.";

/// Why a question was not passed on: a status, a code and a sentence for the person.
#[derive(Debug, PartialEq)]
pub struct Refused(pub u16, pub &'static str, pub String);

fn refuse<T>(status: u16, code: &'static str, message: impl Into<String>) -> Result<T, Refused> {
    Err(Refused(status, code, message.into()))
}

pub struct Fungai {
    site: String,
    key: Option<String>,
    /// While it is being tried out: the accounts that have it. For anyone else it is not switched on.
    only: Option<Vec<String>>,
    agent: ureq::Agent,
    running: Mutex<HashMap<String, usize>>,
}

/// One answer's place among those being written, given back when it ends in any way.
struct Turn {
    fungai: Arc<Fungai>,
    person: String,
}

impl Drop for Turn {
    fn drop(&mut self) {
        let mut running = self.fungai.running.lock().unwrap_or_else(|e| e.into_inner());
        if let Some(n) = running.get_mut(&self.person) {
            *n -= 1;
            if *n == 0 {
                running.remove(&self.person);
            }
        }
    }
}

/// An answer as it arrives.
pub struct Words(mpsc::Receiver<Result<Vec<u8>, std::io::Error>>);

impl futures_core::Stream for Words {
    type Item = Result<Vec<u8>, std::io::Error>;

    fn poll_next(mut self: Pin<&mut Self>, context: &mut Context<'_>) -> Poll<Option<Self::Item>> {
        self.0.poll_recv(context)
    }
}

impl Fungai {
    /// Reads DATAMINE_FUNGAI_KEY, DATAMINE_FUNGAI_ONLY and, for tests, DATAMINE_FUNGAI_SITE. Without a key the home page has no FungAI box.
    pub fn from_env(get: impl Fn(&str) -> Option<String>) -> Fungai {
        let site = get("DATAMINE_FUNGAI_SITE").filter(|s| !s.trim().is_empty()).unwrap_or_else(|| "https://mycomap.org".into());
        Fungai::new(&site, get("DATAMINE_FUNGAI_KEY").map(|k| k.trim().to_owned()).filter(|k| !k.is_empty()))
            .only(&get("DATAMINE_FUNGAI_ONLY").unwrap_or_default())
    }

    /// Keeps it to these MycoMap account numbers, with commas between. Nothing means everyone; anything else, however wrong, never does.
    pub fn only(mut self, accounts: &str) -> Fungai {
        self.only = Some(accounts.trim()).filter(|a| !a.is_empty()).map(|a| a.split(',').map(|id| id.trim().to_owned()).collect());
        self
    }

    fn on_for(&self, person: Option<&str>) -> bool {
        self.key.is_some() && self.only.as_ref().is_none_or(|only| person.is_some_and(|p| only.iter().any(|id| id == p)))
    }

    pub fn new(site: &str, key: Option<String>) -> Fungai {
        let agent = ureq::Agent::config_builder()
            .http_status_as_error(false)
            .max_redirects(0) // the key goes to mycomap.org and nowhere else
            .timeout_recv_response(Some(FIRST_WORD))
            .timeout_global(Some(LONGEST_ANSWER))
            .user_agent("MycoMap-DataMine (+https://datamine.mycomap.org)")
            .build()
            .into();
        Fungai { site: site.trim_end_matches('/').to_owned(), key, only: None, agent, running: Mutex::default() }
    }

    /// Whether the home page shows the box, and whether this person can ask.
    pub fn ready(&self, person: Option<&str>) -> Value {
        json!({"ready": self.on_for(person), "signed_in": person.is_some()})
    }

    fn post(&self, path: &str, person: &str, body: &Value) -> Result<ureq::http::Response<ureq::Body>, Refused> {
        let Some(key) = &self.key else { return refuse(503, "not_set_up", "FungAI is not switched on here yet.") };
        let answer = self.agent.post(format!("{}/api/fungai/chat/{path}", self.site)).header("content-type", "application/json")
            .header("accept-encoding", "identity") // packed text would arrive in lumps
            .header("x-datamine-key", key).header("x-datamine-user", person).send(body.to_string());
        let mut answer = answer.map_err(|e| {
            eprintln!("fungai: {path}: {e}");
            Refused(502, "down", DOWN.into())
        })?;
        let status = answer.status().as_u16();
        if status == 200 {
            return Ok(answer);
        }
        let said: Value = answer.body_mut().with_config().limit(1 << 16).read_to_string().ok().and_then(|t| serde_json::from_str(&t).ok()).unwrap_or(Value::Null);
        eprintln!("fungai: {path} answered {status}: {}", said["code"].as_str().unwrap_or("no code"));
        let theirs = |otherwise: &str| said["error"].as_str().unwrap_or(otherwise).to_owned();
        match status {
            _ if said["code"] == "account_unavailable" => refuse(403, "account_unavailable", "MycoMap.org can’t find your account or it is closed. Sign out of DataMine and sign in again."),
            400 | 413 => refuse(400, "bad_request", theirs("FungAI could not read that question.")),
            429 => refuse(429, "too_many", theirs("You’ve asked FungAI a lot of questions in a short time. Please wait a few minutes and try again.")),
            401 | 403 | 404 => refuse(502, "key_refused", "MycoMap.org did not accept DataMine’s question, so FungAI can’t answer here right now."),
            _ => refuse(502, "down", DOWN),
        }
    }

    fn person<'a>(&self, person: Option<&'a str>) -> Result<&'a str, Refused> {
        if !self.on_for(person) {
            return refuse(503, "not_set_up", "FungAI is not switched on here yet.");
        }
        person.map_or_else(|| refuse(403, "sign_in_needed", "Asking FungAI here needs a MycoMap sign-in."), Ok)
    }

    fn turn(self: &Arc<Self>, person: &str) -> Result<Turn, Refused> {
        let mut running = self.running.lock().unwrap_or_else(|e| e.into_inner());
        if running.get(person).is_some_and(|n| *n >= MOST_EACH) {
            return refuse(429, "too_many", "FungAI is still answering your other questions. Wait for one to finish.");
        }
        if running.values().sum::<usize>() >= MOST_RUNNING {
            return refuse(503, "busy", "FungAI is answering many people. Try again in a minute.");
        }
        *running.entry(person.to_owned()).or_default() += 1;
        Ok(Turn { fungai: self.clone(), person: person.to_owned() })
    }

    /// Asks a question. The answer is MycoMap.org's own stream of events, passed on as it comes. When the person leaves, the connection to
    /// MycoMap.org is dropped at its next word or sign of life, at most 15 seconds later, and it then stops writing the answer.
    pub async fn ask(self: &Arc<Self>, person: Option<&str>, body: &[u8]) -> Result<Words, Refused> {
        let person = self.person(person)?;
        let Ok(Value::Object(mut asked)) = serde_json::from_slice(body) else { return refuse(400, "bad_request", "The question is a JSON object.") };
        let mut question: Map<String, Value> = PARTS.iter().filter_map(|p| Some(((*p).to_owned(), asked.remove(*p)?))).collect();
        question.insert("site".into(), "datamine".into());
        let turn = self.turn(person)?;
        let (this, person) = (self.clone(), person.to_owned());
        let (started, start) = tokio::sync::oneshot::channel();
        let (words, heard) = mpsc::channel(16);
        std::thread::spawn(move || {
            let _turn = turn;
            let answer = match this.post("stream", &person, &question.into()) {
                Ok(answer) => answer,
                Err(why) => return drop(started.send(Err(why))),
            };
            if started.send(Ok(())).is_err() {
                return;
            }
            let (mut from, mut part) = (answer.into_body().into_reader(), [0; 8192]);
            loop {
                let sent = match from.read(&mut part) {
                    Ok(0) => return,
                    Ok(n) => words.blocking_send(Ok(part[..n].to_vec())),
                    Err(e) => {
                        eprintln!("fungai: the answer broke off: {e}");
                        let _ = words.blocking_send(Err(e));
                        return;
                    }
                };
                if sent.is_err() {
                    return; // nobody is listening any more
                }
            }
        });
        start.await.unwrap_or_else(|_| refuse(502, "down", DOWN))?;
        Ok(Words(heard))
    }

    /// Passes on whether an answer helped: 1, -1, or 0 to take it back.
    pub fn rate(&self, person: Option<&str>, answer: u64, body: &[u8]) -> Result<Value, Refused> {
        let person = self.person(person)?;
        let said: Value = serde_json::from_slice(body).unwrap_or(Value::Null);
        let Some(rating) = said["rating"].as_i64().filter(|r| (-1..=1).contains(r)) else { return refuse(400, "bad_request", "rating is 1, 0 or -1.") };
        self.post(&format!("{answer}/feedback"), person, &json!({"rating": rating, "sessionId": said["sessionId"].as_str(), "site": "datamine"}))?;
        Ok(json!({"ok": true}))
    }
}
