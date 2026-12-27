//! A search with everything its page can ask for afterwards, so that it can be drawn again later without this edition.
//!
//! How much is merged can be changed on a saved result too. So it doesn't hold the sums that the page showed, but which samples each match is in:
//! `web/assets/saved.js` adds those up, as `together` and `finds` do here.

use super::*;

/// The version of the file's shape. `web/assets/saved.js` has to go on reading every shape there ever was.
pub const SHAPE: u32 = 1;

impl Edition {
    /// Everything but the live names, which come from MycoMap.org (`current.rs`).
    pub fn whole(&self, bases: &str, difference: f64, asked: Omit) -> Result<Value, Refusal> {
        let found = self.find(bases, difference, asked)?;
        let pieces: Vec<&Value> = found["pieces"].as_array().into_iter().flatten().collect();
        let region = |p: &Value| p["region"].as_str().and_then(region_of).expect("a piece has a region");
        let matches = |p: &Value| p["matches"].as_array().cloned().unwrap_or_default();

        // For each match, its samples in the order that its list of samples has.
        let (mut held, mut numbers) = (Vec::new(), std::collections::BTreeSet::new());
        for p in &pieces {
            for m in matches(p).iter().filter(|m| m["samples"].as_i64() > Some(0)) {
                let id = m["id"].as_str().expect("a match has an ID");
                let samples: Vec<(usize, i64)> = self.all_samples_of(id, Some(region(p)))?.1.iter().map(|s| (s.number, s.reads)).collect();
                numbers.extend(samples.iter().map(|s| s.0));
                held.push((region(p), id.to_owned(), samples));
            }
        }
        let place: HashMap<usize, usize> = numbers.iter().enumerate().map(|(i, n)| (*n, i)).collect();
        let mut by_region: BTreeMap<&str, Map<String, Value>> = BTreeMap::new();
        for (region, id, samples) in held {
            let (at, reads): (Vec<usize>, Vec<i64>) = samples.iter().map(|(n, reads)| (place[n], *reads)).unzip();
            by_region.entry(REGIONS[region]).or_default().insert(id, json!({"at": at, "reads": reads}));
        }
        let samples: Vec<&Sample> = numbers.iter().map(|n| &self.sampled[*n]).collect();
        let mut columns = self.columns(&samples);
        columns.insert("id".into(), json!({"values": samples.iter().map(|s| &s.id).collect::<Vec<_>>(), "at": (0..samples.len()).collect::<Vec<_>>()}));

        // What counts as one study: `group` of the samples, and of a study when all its samples here have the same. A NEON study has one for each site.
        let mut named = Listed::new();
        let at: Vec<usize> = samples.iter().map(|s| named.number(s.group)).collect();
        columns.insert("group".into(), json!({"values": named.list.iter().map(|g| &self.groups[*g]).collect::<Vec<_>>(), "at": at}));
        let mut groups: HashMap<usize, std::collections::BTreeSet<usize>> = HashMap::new();
        samples.iter().for_each(|s| { groups.entry(s.study).or_default().insert(s.group); });
        let studied: std::collections::BTreeSet<usize> = samples.iter().map(|s| s.study).collect();
        let studies = self.with(|db| {
            let mut title = db.prepare_cached("select json_extract(facts, '$.title') from study where id = ?")?;
            studied.iter().map(|s| {
                let title = title.query_row([&self.studied[*s]], |r| r.get::<_, Option<String>>(0)).optional()?.flatten();
                Ok((self.studied[*s].clone(), json!({"title": title, "group": if groups[s].len() == 1 { groups[s].first().map(|g| &self.groups[*g]) } else { None }})))
            }).collect::<rusqlite::Result<Map<String, Value>>>()
        })?;

        let ids: std::collections::BTreeSet<String> = pieces.iter().flat_map(|p| matches(p)).flat_map(|m| m["vouchers"].as_array().cloned().unwrap_or_default()).filter_map(|v| v["id"].as_str().map(str::to_owned)).collect();
        let records = self.finds(&[], &ids.iter().map(String::as_str).collect::<Vec<_>>())?["records"].take();

        // A read without a boundary was compared with every region. The page leaves out those of 18S and 28S without a match.
        let placed = !["unplaced", "conflict", "joined"].contains(&found["status"].as_str().unwrap_or(""));
        let mut shown: Vec<Vec<usize>> = pieces.iter().filter(|p| placed || region(p) < ITS || p["total"].as_u64() > Some(0)).map(|p| vec![region(p)]).collect();
        if placed && pieces.iter().filter(|p| region(p) < ITS).count() > 1 {
            shown.push((0..ITS).collect());
        }
        // The button that hides likely errors is only there if they were searched and a match is one.
        let hidden = found["likely_errors"] == "hide";
        let errors = pieces.iter().any(|p| matches(p).iter().any(|m| m["likely_error"] == true));
        let looked = distances::Looked::default();
        let (mut checked, mut distances) = (Map::new(), Map::new());
        for among in shown {
            let name = if let [one] = among[..] { REGIONS[one] } else { "both" };
            checked.insert(name.into(), self.together(&among, &[])?["checked"].take());
            for (what, hide) in [("show", false), ("hide", true)].into_iter().filter(|x| x.1 == hidden || errors && !hidden) {
                let counted = match self.distances(bases, if name == "both" { None } else { Some(among[0]) }, difference, Omit { errors: Some(hide), others: Some(found["non_fungi"] == "hide"), ..Omit::default() }, &looked) {
                    Ok(counted) => counted,
                    Err(Refusal::Bad(why) | Refusal::Missing(why)) => json!({"error": why}),
                    Err(other) => return Err(other),
                };
                distances.insert(format!("{name} {what}"), counted);
            }
        }
        // The spots on the maps only fit the land they were made for, and that changes when countries are added.
        let page = |name: &str| std::fs::read(self.folder.join("pages").join(name)).ok().and_then(|b| serde_json::from_slice::<Value>(&b).ok()).unwrap_or(Value::Null);
        Ok(json!({"format": SHAPE, "edition": self.name(), "specimens_read": self.specimens_read(), "difference": difference, "sequence": bases, "loci": !matches!(page("facts.json")["loci"], Value::Null | Value::Bool(false)),
            "search": found, "held": by_region, "samples": columns, "studies": studies, "records": records, "checked": checked, "distances": distances, "land": page("land.json")}))
    }
}
