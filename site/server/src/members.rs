//! The API keys of MycoMap members. They are asked for, approved and switched off on mycomap.org, like those of Atlas and Vision, and this
//! server asks there whether a key it was sent is good. mycomap.org's side is described in its docs/datamine-keys.md.
//!
//! Answers are kept for a short time by the key's SHA-256, never the key itself, so a key that is switched off there stops here within a
//! minute. While mycomap.org can't be reached, a key that was good a few minutes ago goes on working.
//!
//! Until December 2026 people made their keys here. `carry_over` sends what was kept of those to mycomap.org, once, so that they go on working.

use crate::account::{hash, Account, Rate};
use serde_json::{json, Value};
use std::collections::HashMap;
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};
use tokio::sync::Mutex as Turn;

/// Keys that mycomap.org is asked about in a minute for one address, not counting those that were good a moment ago.
const STRANGERS: usize = 30;
/// Real ones have 46 letters.
const LONGEST: usize = 100;
const MOST_KEPT: usize = 10_000;
/// Keys in one carry-over.
const MOST_CARRIED: usize = 1000;

/// How long things last. Tests have shorter ones.
#[derive(Clone, Copy)]
pub struct Times {
    /// That a key is good. mycomap.org promises its members that a key stops within a minute.
    pub good: Duration,
    /// That it is not. Short, so that a key works soon after it is approved.
    pub bad: Duration,
    /// How long a key that was good goes on working while mycomap.org can't say.
    pub without: Duration,
    /// Before mycomap.org is asked again after it could not say. The carry-over waits longer each time.
    pub again: Duration,
}

impl Default for Times {
    fn default() -> Times {
        Times { good: Duration::from_secs(60), bad: Duration::from_secs(10), without: Duration::from_secs(600), again: Duration::from_secs(5) }
    }
}

#[derive(Clone, Debug, PartialEq)]
pub enum Verdict {
    /// The number of the owner's account on mycomap.org, the same one that a sign-in gives.
    Good(String),
    /// Why not, for whoever sent it.
    Bad(&'static str),
    /// mycomap.org can't be asked right now.
    Unsure,
    TooMany,
}

struct Known {
    verdict: Verdict,
    /// When mycomap.org said so.
    said: Instant,
    /// Until when it is not asked again, and whether that is because it could not say.
    until: Instant,
    failed: bool,
}

pub struct Members {
    site: String,
    secret: Option<String>,
    agent: ureq::Agent,
    times: Times,
    known: Mutex<HashMap<String, Known>>,
    /// A script often starts with many requests at once. The first asks, and the others wait here for its answer.
    turns: Vec<Turn<()>>,
    strangers: Rate,
    told: Mutex<Option<Instant>>,
}

impl Members {
    /// The secret is the one that MycoBLAST uses too, DATAMINE_MYCOBLAST_KEY. Without it no member's key can be checked.
    pub fn from_env(get: impl Fn(&str) -> Option<String>) -> (Members, Option<String>) {
        let site = get("DATAMINE_MYCOBLAST_SITE").filter(|s| !s.trim().is_empty()).unwrap_or_else(|| "https://mycomap.org".into());
        let secret = get("DATAMINE_MYCOBLAST_KEY").map(|k| k.trim().to_owned()).filter(|k| !k.is_empty());
        let alert = secret.is_none().then(|| "DATAMINE_MYCOBLAST_KEY is not set, so the API keys that people get on mycomap.org don't work here".to_owned());
        (Members::new(&site, secret, Times::default()), alert)
    }

    pub fn new(site: &str, secret: Option<String>, times: Times) -> Members {
        let agent = ureq::Agent::config_builder()
            .http_status_as_error(false)
            .max_redirects(0) // the secret goes to mycomap.org and nowhere else
            .timeout_global(Some(Duration::from_secs(5)))
            .user_agent("MycoMap-DataMine (+https://datamine.mycomap.org)")
            .build()
            .into();
        Members { site: site.trim_end_matches('/').to_owned(), secret, agent, times, known: Mutex::default(), turns: (0..64).map(|_| Turn::default()).collect(), strangers: Rate::new(STRANGERS), told: Mutex::default() }
    }

    /// Whose key this is. `address` is where the request came from.
    pub async fn whose(self: &Arc<Self>, key: &str, address: &str) -> Verdict {
        const UNKNOWN: Verdict = Verdict::Bad("This key is not known here.");
        // Whatever can't be a member's key costs mycomap.org nothing.
        if self.secret.is_none() || !key.starts_with("dm_") || key.len() > LONGEST || !key.bytes().all(|c| c.is_ascii_graphic()) {
            return UNKNOWN;
        }
        let hash = hash(key);
        if let Some(verdict) = self.remembered(&hash) {
            return verdict;
        }
        let turn = usize::from_str_radix(&hash[..4], 16).unwrap_or(0) % self.turns.len();
        let _turn = self.turns[turn].lock().await;
        if let Some(verdict) = self.remembered(&hash) {
            return verdict;
        }
        if !self.was_good(&hash) && !self.strangers.allows(address) {
            return Verdict::TooMany;
        }
        let (this, key) = (self.clone(), key.to_owned());
        let asked = Instant::now();
        let answer = tokio::task::spawn_blocking(move || this.ask(&key)).await.unwrap_or_else(|_| Err("the question stopped halfway".into()));
        self.remember(hash, answer, asked)
    }

    /// What is known of a key without asking.
    fn remembered(&self, hash: &str) -> Option<Verdict> {
        let known = self.known.lock().expect("no thread stops while holding it");
        let k = known.get(hash).filter(|k| Instant::now() < k.until)?;
        Some(if k.failed { self.meanwhile(k) } else { k.verdict.clone() })
    }

    /// The verdict on a key while mycomap.org can't give one.
    fn meanwhile(&self, k: &Known) -> Verdict {
        if matches!(k.verdict, Verdict::Good(_)) && k.said.elapsed() < self.times.without { k.verdict.clone() } else { Verdict::Unsure }
    }

    fn was_good(&self, hash: &str) -> bool {
        self.known.lock().expect("no thread stops while holding it").get(hash).is_some_and(|k| matches!(k.verdict, Verdict::Good(_)) && k.said.elapsed() < self.times.without)
    }

    fn remember(&self, hash: String, answer: Result<Verdict, String>, asked: Instant) -> Verdict {
        let mut known = self.known.lock().expect("no thread stops while holding it");
        if known.len() >= MOST_KEPT {
            known.retain(|_, k| k.said.elapsed() < self.times.without);
            if known.len() >= MOST_KEPT {
                known.clear();
            }
        }
        match answer {
            Ok(verdict) => {
                let keep = if matches!(verdict, Verdict::Good(_)) { self.times.good } else { self.times.bad };
                known.insert(hash, Known { verdict: verdict.clone(), said: asked, until: asked + keep, failed: false });
                verdict
            }
            Err(why) => {
                self.tell(&format!("mycomap.org could not check a key: {why}"));
                let k = known.entry(hash).or_insert(Known { verdict: Verdict::Unsure, said: asked, until: asked, failed: true });
                (k.until, k.failed) = (Instant::now() + self.times.again, true);
                self.meanwhile(k)
            }
        }
    }

    /// Writes to the log at most once a minute: while mycomap.org is down, every request could.
    fn tell(&self, what: &str) {
        let mut told = self.told.lock().expect("no thread stops while holding it");
        if told.is_none_or(|t| t.elapsed() >= Duration::from_secs(60)) {
            *told = Some(Instant::now());
            eprintln!("{what}");
        }
    }

    fn post(&self, path: &str, body: &Value) -> Result<(u16, Value), String> {
        let secret = self.secret.as_deref().ok_or("DATAMINE_MYCOBLAST_KEY is not set")?;
        let mut answer = self.agent.post(format!("{}/api/service-keys/{path}", self.site)).header("authorization", format!("Bearer {secret}")).header("content-type", "application/json")
            .send(body.to_string()).map_err(|e| e.to_string())?;
        let text = answer.body_mut().read_to_string().map_err(|e| e.to_string())?;
        Ok((answer.status().as_u16(), serde_json::from_str(&text).unwrap_or_default()))
    }

    /// Only a clear answer is a verdict. Everything else, such as a wrong secret or an error page, says nothing about the key.
    fn ask(&self, key: &str) -> Result<Verdict, String> {
        let (status, said) = self.post("introspect", &json!({"key": key}))?;
        match (status, said["active"].as_bool()) {
            (200, Some(true)) => match said["userId"].as_str().filter(|id| !id.is_empty() && said["service"] == "datamine") {
                Some(id) => Ok(Verdict::Good(id.to_owned())),
                None => Err("it called a key good without saying whose it is".into()),
            },
            (200, Some(false)) => Ok(Verdict::Bad(match said["reason"].as_str() {
                Some("pending") => "This key is waiting for approval on MycoMap.org.",
                Some("disabled") => "This key was switched off by an administrator of MycoMap.org.",
                Some("revoked") => "This key was revoked on MycoMap.org.",
                Some("account_inactive") => "The MycoMap account that this key belongs to is closed.",
                Some("wrong_service") => "This key is for another MycoMap site, not for DataMine.",
                _ => "This key is not known here.",
            })),
            _ => Err(format!("it answered {status}")),
        }
    }

    // ------------------------------------------------------------ keys that were made here

    /// Sends the keys that were made here to mycomap.org. Those it took are checked there from then on, and never here again, or a key that is
    /// switched off there would go on working. Those of people it has no account for stay here and go on working. An error means: try again later.
    pub fn carry_over(&self, account: &Account) -> Result<(), String> {
        let keys = account.keys_made_here()?;
        let (all, mut taken) = (keys.len(), 0);
        for some in keys.chunks(MOST_CARRIED) {
            match self.carry(account, some)? {
                Some(n) => taken += n,
                // One that it can't read makes it refuse them all, so they go one by one.
                None => for one in some {
                    taken += self.carry(account, std::slice::from_ref(one))?.unwrap_or(0);
                },
            }
        }
        if all > 0 {
            eprintln!("{taken} of {all} API keys that were made here are on mycomap.org now{}", if taken < all { ". It did not take the others: they go on working here, and are sent again at the next start" } else { "" });
        }
        Ok(())
    }

    /// How many of these it has now. None: it refused them.
    fn carry(&self, account: &Account, keys: &[Value]) -> Result<Option<usize>, String> {
        let (status, said) = self.post("carry-over", &json!({"keys": keys}))?;
        if status == 400 {
            return Ok(None);
        }
        let (Some(new), Some(before), Some(strangers)) = (said["carried"].as_u64(), said["already"].as_u64(), said["noAccount"].as_array().filter(|_| status == 200)) else {
            return Err(format!("it answered {status}"));
        };
        let there: Vec<&str> = keys.iter().filter(|k| !strangers.contains(&k["person"])).filter_map(|k| k["hash"].as_str()).collect();
        if new + before != there.len() as u64 {
            return Err(format!("it was sent {} keys and speaks of {}", there.len(), new + before));
        }
        account.keys_are_there(&there)?;
        Ok(Some(there.len()))
    }

    /// How long to wait before the carry-over is tried again.
    pub fn wait(&self, tries: u32) -> Duration {
        self.times.again * 2u32.pow(tries.min(7))
    }

    pub fn is_on(&self) -> bool {
        self.secret.is_some()
    }
}
