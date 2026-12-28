//! What MycoMap.org says right now about its records: name, validation, flags and state or country.
//!
//! An edition holds a copy of these, which is only as new as the edition. A page shows the copy at once, asks here for the records it lists,
//! and corrects them. Only the public numbers of observations and sequences are sent to MycoMap.org, nothing about the person or their
//! search. If it doesn't answer, the page keeps what the edition has.
use std::collections::{BTreeMap, BTreeSet, HashMap, VecDeque};
use std::sync::Mutex;
use std::time::{Duration, Instant};

use serde_json::{json, Value};

use crate::mycoblast::{embedded, place};
use crate::trees::Refused;

/// Short, so that someone who validates a record and searches again sees it.
const KEPT: Duration = Duration::from_secs(60);
const MOST_KEPT: usize = 50_000;
/// Most observations and sequences asked for at once. A page with more asks for the closest ones.
pub const MOST_ASKED: usize = 2000;
/// Longer lists make an address that MycoMap.org refuses.
const BATCH: usize = 200;
/// Requests at the same time for one page.
const AT_ONCE: usize = 4;
/// Everyone here reaches mycomap.org from one address, which has 1,500 requests in 15 minutes. MycoBLAST and the species facts need some too.
const MOST_REQUESTS: usize = 400;
const WINDOW: Duration = Duration::from_secs(15 * 60);

pub struct Current {
    site: String,
    agent: ureq::Agent,
    kept: Mutex<HashMap<String, (Instant, Value)>>,
    sent: Mutex<VecDeque<Instant>>,
}

impl Current {
    pub fn new(site: &str) -> Current {
        let agent = ureq::Agent::config_builder()
            .http_status_as_error(false)
            .max_redirects(0)
            .timeout_global(Some(Duration::from_secs(15)))
            .user_agent("MycoMap-DataMine (+https://datamine.mycomap.org)")
            .build()
            .into();
        Current { site: site.trim_end_matches('/').to_owned(), agent, kept: Mutex::default(), sent: Mutex::default() }
    }

    /// `about` for a search as `Edition::whole` gives it: the records that its page would ask for (`web/assets/live.js`), the closest ones first.
    /// `merged` are the records of matches past those it lists, if any.
    pub fn about_search(&self, search: &Value, merged: &Value) -> Value {
        let mut matches: Vec<&Value> = search["pieces"].as_array().into_iter().flatten().flat_map(|p| p["matches"].as_array().into_iter().flatten()).collect();
        matches.sort_by_key(|m| m["differences"].as_u64());
        let (mut seen, mut asked) = (BTreeSet::new(), Vec::new());
        for r in matches.iter().flat_map(|m| m["vouchers"].as_array().into_iter().flatten()).chain(merged.as_array().into_iter().flatten()) {
            let Some(id) = r["id"].as_str().filter(|id| is_sequence(id)) else { continue };
            let key = asked_as(id, r["observation"].as_str().unwrap_or(""));
            if seen.insert(key) {
                asked.push(key);
            }
        }
        asked.truncate(MOST_ASKED);
        if asked.is_empty() {
            return json!({"complete": true, "found": {}});
        }
        self.about(json!({"records": asked}).to_string().as_bytes()).unwrap_or_else(|_| json!({"complete": false, "found": {}}))
    }

    /// The reads of each observation ("inat:1", "mo:2") or sequence ("MM3") asked for, as MycoMap.org has them now. One that could not be
    /// looked up is missing from `found`, and `complete` is then false.
    pub fn about(&self, body: &[u8]) -> Result<Value, Refused> {
        let bad = || Refused(400, "bad_request", format!("the request has records: 1 to {MOST_ASKED} of inat:<number>, mo:<number> or MM<number>"));
        let ask: Value = serde_json::from_slice(body).map_err(|_| bad())?;
        let asked: BTreeSet<&str> = ask["records"].as_array().ok_or_else(bad)?.iter().map(|r| r.as_str().filter(|r| kind(r).is_some())).collect::<Option<_>>().ok_or_else(bad)?;
        if asked.is_empty() || asked.len() > MOST_ASKED {
            return Err(bad());
        }
        let mut found = BTreeMap::new();
        let mut missing: [Vec<&str>; 2] = Default::default();
        {
            let kept = self.kept.lock().expect("no thread stops while holding it");
            for key in &asked {
                match kept.get(*key).filter(|(at, _)| at.elapsed() < KEPT) {
                    Some((_, reads)) => _ = found.insert(key.to_string(), reads.clone()),
                    None => missing[usize::from(key.starts_with("MM"))].push(key),
                }
            }
        }
        let batches: Vec<(&str, &[&str])> = ["observations", "ids"].into_iter().zip(&missing).flat_map(|(what, keys)| keys.chunks(BATCH).map(move |some| (what, some))).collect();
        let answers: Vec<Option<Vec<Value>>> = std::thread::scope(|threads| {
            // Each thread takes every AT_ONCEth batch, and the answers go back in order.
            let asking: Vec<_> = (0..AT_ONCE).map(|first| { let batches = &batches; threads.spawn(move || batches.iter().skip(first).step_by(AT_ONCE).map(|(what, some)| self.read(what, some)).collect::<Vec<_>>()) }).collect();
            let mut answers: Vec<_> = asking.into_iter().map(|t| t.join().unwrap_or_default().into_iter()).collect();
            (0..batches.len()).map(|i| answers[i % AT_ONCE].next().flatten()).collect()
        });
        let complete = answers.iter().all(Option::is_some);
        let mut kept = self.kept.lock().expect("no thread stops while holding it");
        if kept.len() >= MOST_KEPT {
            kept.retain(|_, (at, _)| at.elapsed() < KEPT);
        }
        for ((_, some), sequences) in batches.iter().zip(answers).filter_map(|(b, a)| Some((b, a?))) {
            // An observation that MycoMap.org has no sequence of any more has an empty list.
            let mut reads: HashMap<&str, Vec<Value>> = some.iter().map(|k| (*k, Vec::new())).collect();
            for s in &sequences {
                for key in names_of(s) {
                    if let Some(list) = reads.get_mut(key.as_str()) {
                        list.push(read_of(s));
                    }
                }
            }
            for (key, list) in reads {
                let list = Value::from(list);
                if kept.len() < MOST_KEPT {
                    kept.insert(key.to_owned(), (Instant::now(), list.clone()));
                }
                found.insert(key.to_owned(), list);
            }
        }
        Ok(json!({"complete": complete, "found": found}))
    }

    fn read(&self, what: &str, keys: &[&str]) -> Option<Vec<Value>> {
        {
            let mut sent = self.sent.lock().expect("no thread stops while holding it");
            while sent.front().is_some_and(|t| t.elapsed() >= WINDOW) {
                sent.pop_front();
            }
            if sent.len() >= MOST_REQUESTS {
                eprintln!("current: {MOST_REQUESTS} requests in 15 minutes, so MycoMap.org is not asked");
                return None;
            }
            sent.push_back(Instant::now());
        }
        let list: Vec<&str> = keys.iter().map(|k| k.trim_start_matches("MM")).collect();
        let answer = self.agent.get(format!("{}/api/mycomap/sequences/batch?{what}={}", self.site, list.join(","))).call();
        let read = answer.map_err(|e| e.to_string()).and_then(|mut r| match r.status().as_u16() {
            200 => r.body_mut().with_config().limit(32 << 20).read_to_vec().map_err(|e| e.to_string()).and_then(|b| serde_json::from_slice::<Value>(&b).map_err(|e| e.to_string())),
            status => Err(format!("status {status}")),
        });
        match read {
            Ok(mut answer) => match answer["sequences"].take() {
                Value::Array(sequences) => Some(sequences),
                _ => None,
            },
            Err(e) => {
                eprintln!("current: {e}");
                None
            }
        }
    }
}

/// What a key names, or None if it is not one we ask about. Nothing else reaches the address.
fn kind(key: &str) -> Option<&str> {
    let (what, number) = key.split_once(':').or_else(|| key.strip_prefix("MM").map(|n| ("MM", n)))?;
    (["inat", "mo", "MM"].contains(&what) && (1..=12).contains(&number.len()) && number.bytes().all(|b| b.is_ascii_digit())).then_some(what)
}

/// Whether a record is one of MycoMap.org's sequences, such as MM944601, and not a GenBank type.
pub(crate) fn is_sequence(id: &str) -> bool {
    kind(id) == Some("MM")
}

/// What MycoMap.org is asked about a sequence by: its observation if it has one, because observations are validated, not sequences.
pub(crate) fn asked_as<'a>(id: &'a str, observation: &'a str) -> &'a str {
    if matches!(kind(observation), Some("inat" | "mo")) { observation } else { id }
}

/// A number, which some answers write as text. 0 stands for none.
fn number(v: &Value) -> Option<String> {
    v.as_u64().map(|n| n.to_string()).or_else(|| v.as_str().filter(|s| s.parse::<u64>().is_ok()).map(str::to_owned)).filter(|n| n != "0")
}

/// Every key that a sequence answers to.
fn names_of(s: &Value) -> impl Iterator<Item = String> + '_ {
    [("MM", "id"), ("inat:", "inatObservationId"), ("mo:", "moObservationId")].into_iter().filter_map(|(mark, field)| Some(format!("{mark}{}", number(&s[field])?)))
}

/// A sequence's own standing decides, and its record's only if it has none: the same rule as in the edition.
fn read_of(s: &Value) -> Value {
    let at = embedded(&s["location"]);
    let flags = s["flags"].as_array().map(|f| f.iter().filter_map(Value::as_str).collect::<Vec<_>>().join(", ")).unwrap_or_default();
    json!({
        "record": number(&s["id"]).map(|n| format!("MM{n}")),
        "name": s["scientificName"].as_str().map(str::trim).filter(|n| !n.is_empty()),
        "flags": flags,
        "standing": match s["validationStatus"].as_str() { Some("rejected") => "rejected", Some("verified") => "validated", _ if s["validated"] == true => "validated", _ => "" },
        "place": place(&at["region"], &at["country"]),
        "trashed": s["approvalStatus"] == "trash" || s["categoryName"].as_str().is_some_and(|c| c.eq_ignore_ascii_case("ONT Trashcan")),
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn only_a_record_number_is_asked_for() {
        for key in ["inat:405238695", "mo:536875", "MM944601"] {
            assert!(kind(key).is_some(), "{key}");
        }
        for key in ["", "inat:", "inat:1&ids=2", "gb:OP743416", "MM", "MM1,2", "mo:-1", "MM1234567890123", "inat:1:2"] {
            assert!(kind(key).is_none(), "{key}");
        }
    }

    #[test]
    fn a_sequences_own_standing_decides_and_then_its_records() {
        let of = |own: Value, record: bool| read_of(&json!({"id": "5", "validationStatus": own, "validated": record}))["standing"] == "validated";
        assert!(of("verified".into(), false) && of("not_assessed".into(), true) && of(Value::Null, true));
        assert!(!of("rejected".into(), true) && !of("not_assessed".into(), false));
    }
}
