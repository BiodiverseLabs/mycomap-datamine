//! Keys for other servers, such as a tree builder, to read the API without a person signing in.
//!
//! The settings hold only each key's SHA-256, so a key can't be read from this server. A key opens the reading part of /api/v1 and nothing
//! else: what runs in a person's name, such as MycoBLAST, still needs that person.

use sha2::{Digest, Sha256};
use std::collections::VecDeque;
use std::sync::Mutex;
use std::time::{Duration, Instant};

const WINDOW: Duration = Duration::from_secs(60);
/// Requests with one key in `WINDOW`.
pub const MOST: usize = 120;

struct Key {
    name: String,
    hash: String,
    /// MycoMap.org's own: it opens the reports of sequencing runs and the DNA of a species' specimens and the tags of its sequences, and nothing else.
    reports: bool,
    asked: Mutex<VecDeque<Instant>>,
}

#[derive(Default)]
pub struct Keys(Vec<Key>);

#[derive(Debug, PartialEq)]
pub enum Pass {
    /// The key's name.
    Yes(String),
    /// MycoMap.org's key for the reports of sequencing runs and its species pages.
    Reports,
    No,
    TooMany,
}

impl Keys {
    /// Reads DATAMINE_API_KEYS: "dikarya:<SHA-256 of the key>", several with commas between them. And DATAMINE_REPORTS_KEY, the SHA-256 of MycoMap.org's key for the reports.
    pub fn from_env(get: impl Fn(&str) -> Option<String>) -> (Keys, Vec<String>) {
        let (mut keys, mut alerts) = (Vec::new(), Vec::new());
        for one in get("DATAMINE_API_KEYS").unwrap_or_default().split(',').map(str::trim).filter(|x| !x.is_empty()) {
            match one.split_once(':') {
                Some((name, hash)) if !name.trim().is_empty() && hash.trim().len() == 64 && hash.trim().bytes().all(|c| c.is_ascii_hexdigit()) => {
                    keys.push(Key { name: name.trim().to_owned(), hash: hash.trim().to_ascii_lowercase(), reports: false, asked: Mutex::default() });
                }
                _ => alerts.push("DATAMINE_API_KEYS has an entry that is not a name, a colon and a SHA-256: that key does not work".to_owned()),
            }
        }
        if let Some(hash) = get("DATAMINE_REPORTS_KEY").map(|h| h.trim().to_ascii_lowercase()).filter(|h| !h.is_empty()) {
            if hash.len() == 64 && hash.bytes().all(|c| c.is_ascii_hexdigit()) {
                keys.push(Key { name: "reports".into(), hash, reports: true, asked: Mutex::default() });
            } else {
                alerts.push("DATAMINE_REPORTS_KEY is not a SHA-256: MycoMap.org can't read the reports of sequencing runs".to_owned());
            }
        }
        (Keys(keys), alerts)
    }

    /// Checks an Authorization header.
    pub fn check(&self, header: &str) -> Pass {
        let Some((kind, key)) = header.split_once(' ') else { return Pass::No };
        if !kind.eq_ignore_ascii_case("bearer") {
            return Pass::No;
        }
        // Comparing hashes tells nothing about the key by how long it takes.
        let hash: String = Sha256::digest(key.trim()).iter().map(|b| format!("{b:02x}")).collect();
        let Some(key) = self.0.iter().find(|k| k.hash == hash) else { return Pass::No };
        let now = Instant::now();
        let mut asked = key.asked.lock().expect("no thread stops while holding it");
        while asked.front().is_some_and(|t| now.duration_since(*t) >= WINDOW) {
            asked.pop_front();
        }
        if asked.len() >= MOST {
            return Pass::TooMany;
        }
        asked.push_back(now);
        if key.reports { Pass::Reports } else { Pass::Yes(key.name.clone()) }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_key_works_by_its_hash_up_to_its_limit_and_nothing_else_does() {
        let hash: String = Sha256::digest("secret").iter().map(|b| format!("{b:02x}")).collect();
        let (keys, alerts) = Keys::from_env(|name| (name == "DATAMINE_API_KEYS").then(|| format!("dikarya:{hash}, broken, other:abc")));
        assert_eq!(alerts.len(), 2);
        for no in ["", "secret", "Basic secret", "Bearer ", "Bearer Secret", &format!("Bearer {hash}")] {
            assert_eq!(keys.check(no), Pass::No, "{no}");
        }
        for _ in 0..MOST {
            assert_eq!(keys.check("Bearer secret"), Pass::Yes("dikarya".into()));
        }
        assert_eq!(keys.check("bearer secret"), Pass::TooMany);
        assert_eq!(Keys::default().check("Bearer secret"), Pass::No);
    }
}
