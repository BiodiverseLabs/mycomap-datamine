//! What MycoMap.org knows about a species, for the page of a sequence whose specimens carry its name.
//!
//! It comes from the addresses that feed MycoMap.org's own species page, which anyone can read. Nothing about the person looking at the
//! page is sent. Answers are kept for a day, so MycoMap.org is asked about each name rarely.
use std::collections::HashMap;
use std::sync::Mutex;
use std::time::{Duration, Instant};

use serde_json::{json, Value};

const KEPT: Duration = Duration::from_secs(24 * 3600);
/// An answer with a part missing is asked for again sooner.
const KEPT_PARTLY: Duration = Duration::from_secs(300);
const MOST_KEPT: usize = 5000;

pub struct Species {
    site: String,
    agent: ureq::Agent,
    kept: Mutex<HashMap<String, (Instant, Duration, Value)>>,
}

impl Species {
    pub fn new(site: &str) -> Species {
        let agent = ureq::Agent::config_builder()
            .http_status_as_error(false)
            .max_redirects(0)
            .timeout_global(Some(Duration::from_secs(8)))
            .user_agent("MycoMap-DataMine (+https://datamine.mycomap.org)")
            .build()
            .into();
        Species { site: site.trim_end_matches('/').to_owned(), agent, kept: Mutex::default() }
    }

    /// The totals, author and DNA name check of a name, and its pages on MycoMap's other sites. Parts that MycoMap.org doesn't have, or that can't be read now, are null.
    /// None if the text is not a name.
    pub fn about(&self, name: &str) -> Option<Value> {
        if !is_name(name) {
            return None;
        }
        if let Some((at, keep, value)) = self.kept.lock().expect("no thread stops while holding it").get(name) {
            if at.elapsed() < *keep {
                return Some(value.clone());
            }
        }
        let ([stats, lineage, check], elsewhere) = std::thread::scope(|threads| {
            let elsewhere = threads.spawn(move || self.elsewhere(name));
            (["stats", "lineage", "dna-name-check"].map(|part| threads.spawn(move || self.read(name, part))).map(|t| t.join().ok().flatten()), elsewhere.join().ok().flatten())
        });
        let whole = stats.is_some() && lineage.is_some() && check.is_some() && elsewhere.is_some();
        let records = stats.as_ref().and_then(|s| s["totalObservations"].as_u64()).unwrap_or(0);
        let value = json!({
            "name": name,
            "totals": stats.filter(|_| records > 0).map(|s| json!({"records": records, "states": s["uniqueStates"], "contributors": s["uniqueContributors"]})),
            "author": lineage.and_then(|l| l["authority"].as_str().map(str::to_owned)),
            "name_check": check.filter(|c| c["status"] == "ok").map(|c| name_check(&c)),
            "elsewhere": elsewhere,
        });
        let mut kept = self.kept.lock().expect("no thread stops while holding it");
        if kept.len() >= MOST_KEPT {
            kept.retain(|_, (at, keep, _)| at.elapsed() < *keep);
        }
        if kept.len() < MOST_KEPT {
            kept.insert(name.to_owned(), (Instant::now(), if whole { KEPT } else { KEPT_PARTLY }, value.clone()));
        }
        Some(value)
    }

    fn read(&self, name: &str, part: &str) -> Option<Value> {
        let read = self.ask(&format!("/api/species/{}/{part}", encoded(name))).and_then(|answer| answer.ok_or_else(|| "status 404".to_owned()));
        read.map_err(|e| eprintln!("species: {part}: {e}")).ok()
    }

    /// The Atlas map of a species and its original description in Library, each null if there is none. None if MycoMap.org can't say now.
    fn elsewhere(&self, name: &str) -> Option<Value> {
        let links = if name.contains(' ') { self.ask(&format!("/api/species-links?name={}", encoded(name))) } else { Ok(None) };
        // It answers 404 for a species that it doesn't have.
        let links = links.map_err(|e| eprintln!("species: links: {e}")).ok()?.unwrap_or_default();
        let page = |field: &str, site: &str| links[field].as_str().filter(|url| url.starts_with(site)).map(str::to_owned);
        Some(json!({"atlas": page("atlasUrl", "https://atlas.mycomap.org/"), "library": page("libraryUrl", "https://library.mycomap.org/")}))
    }

    /// What MycoMap.org answers at an address. None: it has nothing there.
    fn ask(&self, path: &str) -> Result<Option<Value>, String> {
        let mut answer = self.agent.get(format!("{}{path}", self.site)).call().map_err(|e| e.to_string())?;
        match answer.status().as_u16() {
            200 => {
                let text = answer.body_mut().with_config().limit(4 << 20).read_to_vec().map_err(|e| e.to_string())?;
                serde_json::from_slice::<Value>(&text).map(Some).map_err(|e| e.to_string())
            }
            404 => Ok(None),
            status => Err(format!("status {status}")),
        }
    }
}

/// What the page says about the check: the two verdicts, and only what their sentences need.
fn name_check(answer: &Value) -> Value {
    let (r, m, n) = (&answer["result"], &answer["result"]["metric1"], &answer["result"]["metric2"]);
    let held = &m["held"][0];
    json!({
        "computed_at": answer["computedAt"], "records": r["records"],
        "type": {
            "verdict": m["key"], "status": m["type"]["status"], "nearest": m["type"]["nearestName"],
            "held": if held.is_object() { json!({"status": held["status"], "institution": held["institution"], "catalog": held["catalog"]}) } else { Value::Null },
            "cannot_separate_from": m["cannotSeparateFrom"],
        },
        "marker": {"verdict": n["key"], "gap": n["gap"], "nearest": n["nearestSpecies"]["name"], "shares_with": n["shares"][0]["name"]},
    })
}

/// A scientific name or a temporary code, such as "Lactarius sp. 'IN1'".
fn is_name(name: &str) -> bool {
    name.len() <= 150 && name.starts_with(|c: char| c.is_ascii_uppercase()) && name.chars().all(|c| c.is_alphanumeric() || " .-'\"()&,×’‘".contains(c))
}

fn encoded(text: &str) -> String {
    text.bytes().map(|b| if b.is_ascii_alphanumeric() || b"-_.~".contains(&b) { (b as char).to_string() } else { format!("%{b:02X}") }).collect()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn only_a_name_is_looked_up_and_it_cannot_change_the_address() {
        for name in ["Lactarius imperceptus", "Lactarius sp. 'IN1'", "Lactarius \"sp-IN04\"", "Russula brevipes var. acrior"] {
            assert!(is_name(name), "{name}");
        }
        for text in ["", "lactarius", "A/../../admin", "A?x=1", "A%2F", "A\nB", &"A".repeat(151)] {
            assert!(!is_name(text), "{text}");
        }
        assert_eq!(encoded("Lactarius sp. 'IN1'"), "Lactarius%20sp.%20%27IN1%27");
    }
}
