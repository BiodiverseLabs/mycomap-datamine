//! Which papers MycoMap Library holds, from the file that site/edition/library.py writes once a day. Pages never wait on Library:
//! without the file, or with a damaged one, papers open at their publisher. The same step writes, for Library, which studies are behind its papers.

use serde_json::Value;
use std::collections::HashMap;
use std::path::PathBuf;
use std::sync::{Arc, Mutex};
use std::time::SystemTime;

type Works = HashMap<String, u64>;

/// What library.py writes beside the answers.
const STUDIES: &str = "library-studies.json";

fn parse(text: &[u8]) -> Result<Works, String> {
    let answers: Value = serde_json::from_slice(text).map_err(|e| e.to_string())?;
    let works = answers["works"].as_object().ok_or("it has no list of works")?;
    Ok(works.iter().filter_map(|(id, number)| Some((id.clone(), number.as_u64()?))).collect())
}

#[derive(Default)]
pub struct Library {
    path: Option<PathBuf>,
    read: Mutex<(Option<SystemTime>, Arc<Works>)>,
}

impl Library {
    pub fn new(path: Option<PathBuf>) -> Library {
        Library { path, ..Library::default() }
    }

    /// The file with the studies behind Library's papers, for Library to read.
    pub fn studies(&self) -> Option<PathBuf> {
        self.path.as_ref().map(|path| path.with_file_name(STUDIES))
    }

    /// The answers in the file now. It is read again only when it has changed.
    fn works(&self) -> Arc<Works> {
        let Some(path) = &self.path else { return Arc::default() };
        let changed = std::fs::metadata(path).and_then(|m| m.modified()).ok();
        let mut read = self.read.lock().expect("no thread stops while reading");
        if read.0 != changed {
            let works = match std::fs::read(path).map_err(|e| e.to_string()).and_then(|t| parse(&t)) {
                Ok(works) => Arc::new(works),
                Err(e) => {
                    eprintln!("{}: {e}. Keeping the links to Library as they were", path.display());
                    read.1.clone()
                }
            };
            *read = (changed, works);
        }
        read.1.clone()
    }

    /// Gives every paper of these studies its number in Library, where it has one.
    pub fn link(&self, studies: &mut Value) {
        let works = self.works();
        let papers = studies.as_array_mut().into_iter().flatten().filter_map(|s| s["papers"].as_array_mut()).flatten();
        for p in papers {
            if let Some(number) = p["doi"].as_str().and_then(|doi| works.get(doi)) {
                p["library_id"] = (*number).into();
            }
        }
    }

    /// The same for the papers that GenBank's records and bulk sets name. Many give only a PubMed number, which library.py asks about as "pmid:N".
    pub fn link_genbank(&self, genbank: &mut Value) {
        let works = self.works();
        for list in ["/listed", "/sets/listed"] {
            for record in genbank.pointer_mut(list).and_then(Value::as_array_mut).into_iter().flatten() {
                let Some(paper) = record.get_mut("paper").filter(|p| p.is_object()) else { continue };
                let by_doi = paper["doi"].as_str().and_then(|doi| works.get(doi));
                let number = by_doi.or_else(|| paper["pubmed"].as_str().and_then(|n| works.get(&format!("pmid:{n}")))).copied();
                if let Some(number) = number {
                    paper["library_id"] = number.into();
                }
            }
        }
    }
}
