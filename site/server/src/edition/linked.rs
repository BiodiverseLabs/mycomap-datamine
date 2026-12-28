//! Which ITS1 and ITS2 were read in one molecule, by what MycoMap's specimens and GenBank's records hold. Nothing is chained: A with B and B with C says nothing of A and C.
//! And what MycoMap's curators set aside (site/edition/set_aside.py), which counts for nothing and is shown apart.

use super::*;

/// The most partners of one sequence, and records of one partner, that a page lists.
const MOST_PARTNERS: usize = 200;
const MOST_RECORDS: usize = 25;
const MOST_ASIDE: usize = 200;
const MOST_BRIEF: usize = 3;
/// A partner this unlike every other one, on both sides, may be of two fungi joined inside 5.8S during PCR.
const JOINED: f64 = 0.10;

pub(super) const ASIDE: [&str; 3] = ["select id, region, number, open_ends from sequence limit 1", "select number, id, facts from record limit 1", "select region, number, record from link limit 1"];

/// The records whose links count, and by specimen, whether each has this sequence and a whole one of the other region in one consensus.
struct Held {
    /// The specimens of all the records that count, whether or not they hold both.
    specimens: HashSet<String>,
    /// Each record that holds both: its specimen, its facts and the other sequences.
    both: Vec<(String, Value, Vec<[u8; 32]>)>,
    /// Records of MycoMap that hold both but are not validated, or are flagged as something else's.
    left_out: usize,
}

/// One sequence of the other region, and the records that hold both.
#[derive(Default)]
struct Partner {
    specimens: HashSet<String>,
    records: Vec<Value>,
    genbank: Option<genbank::Pair>,
}

impl Partner {
    /// What the best single source says, because sources are never added up. Several records of one specimen are one find.
    fn most(&self) -> usize {
        self.specimens.len().max(self.genbank.as_ref().map_or(0, |g| g.of.all))
    }

    /// Whether only one specimen or record has the link. A GenBank record of a specimen that MycoMap has is that same specimen.
    fn is_single(&self) -> bool {
        let g = self.genbank.unwrap_or_default();
        self.specimens.len() < 2 && g.of.all < 2 && g.environmental < 2
            && usize::from(!self.specimens.is_empty()) + usize::from(g.of.all > 0 && (self.specimens.is_empty() || g.on_mycomap == 0)) + usize::from(g.environmental > 0) < 2
    }
}

/// Whether a record is flagged as another organism's or another specimen's, as SOMETHING_ELSE of site/edition/voucher_files.py says.
pub(super) fn something_else(r: &Value) -> bool {
    let flags = r["flags"].as_str().unwrap_or("").to_lowercase().replace(['-', '_', ' '], "");
    ["contaminant", "nontarget", "wrong"].iter().any(|f| flags.contains(f))
}

fn mixed(bases: &[u8]) -> bool {
    dna::to_string(bases).bytes().any(|b| !b"ACGT".contains(&b))
}

/// How two whole sequences differ: the bases that count for adjusted identity, the places compared, and every base that differs. None beyond a fifth.
pub(super) fn differ(a: &[u8], b: &[u8]) -> Option<(usize, usize, usize)> {
    let k = a.len().max(b.len()) / 5;
    let mut found = align(a, 0, b, 0, 0, k).filter(|f| f.edits <= k)?;
    let score = adjust(a, b, &mut found);
    Some((score.edits, score.scored, found.edits))
}

/// Whether what was set aside with the same bases is more than a single read: made from two or more, or found in two MycoMap sequences. A record that
/// doesn't say how many reads it was made from, such as a Sanger sequence, is not known to be a single one.
fn read_again(records: &[Value]) -> bool {
    records.len() > 1 || records.iter().any(|r| r["reads"].as_i64().is_none_or(|n| n > 1))
}

impl Edition {
    pub(super) fn is_whole(&self, region: usize, number: usize) -> bool {
        self.vouchers[region].0[number / MAX_SEQUENCES].class_of(number % MAX_SEQUENCES).open == 0
    }

    /// The numbers of the whole specimen sequences with these bases. A record that changed since the edition was made has its own.
    fn whole_numbers(&self, region: usize, id: &[u8; 32]) -> Result<Vec<usize>, Refusal> {
        Ok(self.with(|db| db.prepare_cached("select number from specimen_sequence where id = ? and region = ? and open_ends = 0")?
            .query_map(params![&id[..], region + 1], |r| r.get(0))?.collect())?)
    }

    fn held_with(&self, region: usize, id: &[u8; 32], ids: &mut HashMap<usize, [u8; 32]>) -> Result<Held, Refusal> {
        let other = 1 - region;
        let mut held = Held { specimens: HashSet::new(), both: Vec::new(), left_out: 0 };
        for number in self.whole_numbers(region, id)? {
            let found: Vec<(Value, Vec<usize>)> = self.with(|db| {
                let records: Vec<i64> = db.prepare_cached("select record from link where region = ? and number = ? order by record")?.query_map(params![region + 1, number], |r| r.get(0))?.collect::<Result<_, _>>()?;
                let (mut one, mut has) = (db.prepare_cached("select facts from record where number = ?")?, db.prepare_cached("select number from link where record = ? and region = ?")?);
                records.into_iter().map(|record| {
                    let facts = serde_json::from_str(&one.query_row([record], |r| r.get::<_, String>(0))?).expect("facts are JSON");
                    Ok((facts, has.query_map(params![record, other + 1], |r| r.get(0))?.collect::<Result<_, _>>()?))
                }).collect()
            })?;
            for (facts, numbers) in found.into_iter().filter(|(r, _)| r["source"] == "mycomap") {
                let mut others = Vec::new();
                for n in numbers.into_iter().filter(|n| self.is_whole(other, *n)) {
                    others.push(*ids.entry(n).or_insert_with(|| {
                        let mut t = Vec::new();
                        self.read(other, VOUCHERS, n, &mut t);
                        identify(&dna::to_string(&t))
                    }));
                }
                if marks(&facts) & VALIDATED == 0 || something_else(&facts) {
                    held.left_out += usize::from(!others.is_empty());
                    continue;
                }
                let specimen = specimen_of(&facts).to_owned();
                held.specimens.insert(specimen.clone());
                if !others.is_empty() {
                    held.both.push((specimen, facts, others));
                }
            }
        }
        Ok(held)
    }

    fn whole_bases(&self, region: usize, id: &[u8; 32]) -> Result<Vec<u8>, Refusal> {
        let mut t = Vec::new();
        if let Some(n) = self.whole_numbers(region, id)?.first() {
            self.read(region, VOUCHERS, *n, &mut t);
        } else if let Some(on) = self.on_genbank(region, id)? {
            self.read(region, GENBANK, on.number, &mut t);
        }
        Ok(t)
    }

    /// The sequences of the other region that were read together with this one, those of the most specimens first. Null for 18S and 28S.
    /// Each source has its own counts, which are never added up.
    pub(super) fn linked(&self, region: usize, id: &[u8; 32], bases: &[u8], open: u8) -> Result<Value, Refusal> {
        if region >= ITS {
            return Ok(Value::Null);
        }
        let other = 1 - region;
        let on = if open == 0 { self.on_genbank(region, id)? } else { None };
        let sources = |of_this: usize, held: Option<&Held>| {
            let mut all = json!({"mycomap": {"specimens": of_this, "specimens_with_this": held.map_or(0, |h| h.specimens.len()), "left_out": held.map_or(0, |h| h.left_out)}});
            if self.genbank.is_some() {
                let g = on.unwrap_or_default();
                all["genbank"] = json!({"records": g.both, "records_with_this": g.records, "environmental": g.environmental_both, "environmental_with_this": g.environmental,
                    "specimens": g.both_of.named.map(|n| n.0), "types": g.both_of.named.map(|n| n.1)});
            }
            all
        };
        let nothing = |why: &str, held: Option<&Held>| json!({"region": REGIONS[other], "why_none": why, "total": 0, "partners": [], "sources": sources(0, held)});
        if open != 0 {
            return Ok(nothing("partial", None));
        }
        let mut ids = HashMap::new();
        let held = self.held_with(region, id, &mut ids)?;
        let pairs = on.map_or(Ok(Vec::new()), |on| self.genbank_pairs(region, on.number))?;
        if held.both.is_empty() && pairs.is_empty() {
            let why = if !held.specimens.is_empty() { "no_full_length" } else if held.left_out > 0 { "left_out" } else { "no_specimen" };
            return Ok(nothing(why, Some(&held)));
        }
        let mut partners: HashMap<[u8; 32], Partner> = HashMap::new();
        for (specimen, facts, others) in &held.both {
            for o in others.iter().collect::<HashSet<_>>() {
                let p = partners.entry(*o).or_default();
                p.specimens.insert(specimen.clone());
                p.records.push(facts.clone());
            }
        }
        for pair in pairs {
            partners.entry(self.genbank_id(other, pair.number)).or_default().genbank = Some(pair);
        }
        let of_this = held.both.iter().map(|b| b.0.as_str()).collect::<HashSet<_>>().len();
        let mut order: Vec<([u8; 32], Partner)> = partners.into_iter().collect();
        order.sort_by(|a, b| {
            let strength = |p: &Partner| (p.most(), p.specimens.len(), p.genbank.and_then(|g| g.of.named), p.genbank.map_or(0, |g| g.environmental));
            strength(&b.1).cmp(&strength(&a.1)).then(a.0.cmp(&b.0))
        });
        let total = order.len();
        let all: Vec<Vec<u8>> = order.iter().map(|p| self.whole_bases(other, &p.0)).collect::<Result<_, _>>()?;
        let (mut list, mut back) = (Vec::new(), HashMap::new());
        for (i, (partner, p)) in order.iter().enumerate().take(MOST_PARTNERS) {
            let theirs = self.held_with(other, partner, &mut back)?;
            let of_partner = theirs.both.iter().map(|b| b.0.as_str()).collect::<HashSet<_>>().len();
            let their = self.on_genbank(other, partner)?;
            // One specimen or record among several, on either side, is weak evidence, and never hidden.
            let g = p.genbank.unwrap_or_default();
            let more = |mycomap: usize, on: &Option<genbank::On>| mycomap > p.specimens.len() || on.is_some_and(|o| o.both_of.all > g.of.all || o.environmental_both > g.environmental);
            let weak = p.is_single() && (more(of_this, &on) || more(of_partner, &their));
            let joined = if weak { self.may_be_joined(region, bases, id, &all, i, &theirs, their)? } else { Value::Null };
            let samples: Option<(i64, i64)> = match self.public_numbers(other, partner)?.first() {
                Some(n) => self.with(|db| db.prepare_cached("select samples, studies from summary where region = ? and number = ?")?.query_row(params![other + 1, n], |r| Ok((r.get(0)?, r.get(1)?))).optional())?,
                None => None,
            };
            let mut names: BTreeMap<&str, HashSet<&str>> = BTreeMap::new();
            for r in p.records.iter().filter(|r| marks(r) & NAMED != 0) {
                names.entry(r["name"].as_str().unwrap_or("")).or_default().insert(specimen_of(r));
            }
            let mut names: Vec<(&str, usize)> = names.into_iter().map(|(n, s)| (n, s.len())).collect();
            names.sort_by_key(|n| std::cmp::Reverse(n.1));
            let records: Vec<Value> = p.records.iter().take(MOST_RECORDS).map(|r| {
                let mut out = brief(r);
                out["url"] = r["url"].clone();
                out["record_number"] = r["record_number"].clone();
                out
            }).collect();
            // From the first partner of the list. Null when more than a fifth of the bases differ.
            let apart = if i == 0 { Some((0, 0, 0)) } else { differ(&all[0], &all[i]) };
            let mut found = json!({"mycomap": {"specimens": p.specimens.len(), "of_this": of_this, "of_partner": of_partner, "record_count": p.records.len(), "records": records}});
            if let (Some(pair), Some(on), Some(their)) = (&p.genbank, &on, &their) {
                found["genbank"] = json!({"record_count": pair.records, "of_this": on.both, "of_partner": their.both, "environmental": pair.environmental, "on_mycomap": pair.on_mycomap,
                    "specimens": pair.of.named.map(|n| n.0), "types": pair.of.named.map(|n| n.1), "specimens_of_this": on.both_of.named.map(|n| n.0), "specimens_of_partner": their.both_of.named.map(|n| n.0),
                    "records": self.genbank_records_of(region, on, their, MOST_RECORDS)?});
            }
            list.push(json!({
                "id": hex(partner), "length": all[i].len(), "mixed": mixed(&all[i]), "weak": weak, "possible_join": joined,
                "differences": apart.map(|d| d.0), "all_differences": apart.map(|d| d.2),
                "names": names.iter().take(MOST_NAMES).collect::<Vec<_>>(), "name_count": names.len(),
                "samples": samples.map_or(0, |s| s.0), "studies": samples.map_or(0, |s| s.1),
                "sources": found,
            }));
        }
        Ok(json!({"region": REGIONS[other], "why_none": null, "total": total, "total_unmixed": if mixed(bases) { 0 } else { all.iter().filter(|b| !mixed(b)).count() }, "mixed": mixed(bases), "partners": list,
            "sources": sources(of_this, Some(&held))}))
    }

    /// Whether a rare link looks like two strands that joined inside 5.8S, as Pairs in chimeras/evidence.py judges it: this sequence has other partners,
    /// the partner has too, and neither half is like any of them. Null when one of the two is known from this link alone, which says nothing.
    fn may_be_joined(&self, region: usize, bases: &[u8], id: &[u8; 32], partners: &[Vec<u8>], at: usize, theirs: &Held, on: Option<genbank::On>) -> Result<Value, Refusal> {
        let ours: Vec<[u8; 32]> = theirs.both.iter().flat_map(|b| &b.2).filter(|o| *o != id).copied().collect::<HashSet<_>>().into_iter().collect();
        let more = on.map_or(Ok(Vec::new()), |on| self.genbank_pairs(1 - region, on.number))?;
        let mut others: Vec<Vec<u8>> = ours.iter().map(|o| self.whole_bases(region, o)).collect::<Result<_, _>>()?;
        others.extend(more.iter().take(MOST_PARTNERS).map(|pair| {
            let mut t = Vec::new();
            self.read(region, GENBANK, pair.number, &mut t);
            t
        }).filter(|t| t != bases));
        if partners.len() < 2 || others.is_empty() {
            return Ok(Value::Null);
        }
        let near = |a: &[u8], b: &[u8]| differ(a, b).is_some_and(|(edits, of, _)| (edits as f64) < JOINED * of as f64);
        if partners.iter().enumerate().any(|(i, p)| i != at && near(&partners[at], p)) {
            return Ok(false.into());
        }
        Ok((!others.iter().any(|o| near(bases, o))).into())
    }

    // ------------------------------------------------------------ set aside on MycoMap

    /// Where a sequence that MycoMap set aside stands, for one that is nowhere else: its region, number and open ends.
    pub(super) fn find_aside(&self, low: &[u8], high: &[u8], region: Option<usize>) -> Result<Vec<(Vec<u8>, usize, usize, u8)>, Refusal> {
        if self.set_aside.is_none() {
            return Ok(Vec::new());
        }
        let found: Vec<(Vec<u8>, usize, usize, u8)> = self.with(|db| db.prepare_cached("select id, region - 1, number, open_ends from aside.sequence where id between ? and ? order by id, region, open_ends")?
            .query_map(params![low, high], |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?, r.get(3)?)))?.collect())?;
        // One whose records all came back since is not there any more.
        let mut kept = Vec::new();
        for row in found.into_iter().filter(|r| region.is_none_or(|x| x == r.1)) {
            if !self.aside_records(row.1, &row.0.clone().try_into().expect("32 bytes"))?.is_empty() {
                kept.push(row);
            }
        }
        Ok(kept)
    }

    /// The records set aside with exactly these bases. One that MycoMap took back since the edition was made is a specimen's again, and not here.
    /// One that most likely came from another well says nothing about its specimen, so it is only in the list to download (Stephen, 2026-12-28).
    fn aside_records(&self, region: usize, id: &[u8; 32]) -> Result<Vec<Value>, Refusal> {
        Ok(self.with(|db| {
            let mut back = db.prepare_cached("select 1 from record where id = ?")?;
            let facts: Vec<String> = db.prepare_cached("select r.facts from aside.sequence s join aside.link l on l.region = s.region and l.number = s.number join aside.record r on r.number = l.record
                where s.id = ? and s.region = ? order by r.number")?.query_map(params![&id[..], region + 1], |r| r.get(0))?.collect::<Result<_, _>>()?;
            let mut kept = Vec::new();
            for r in facts.iter().map(|f| serde_json::from_str::<Value>(f).expect("facts are JSON")) {
                if !back.exists([r["id"].as_str()])? && !is_carryover(db, &r)? {
                    kept.push(r);
                }
            }
            Ok(kept)
        })?)
    }

    /// What MycoMap's curators set aside with exactly these bases. It is in no other count. `vouchers` are the specimens' records with the same bases:
    /// one of them may be where the DNA of a sequence on the wrong specimen came from. Null when the edition can't say.
    pub(super) fn aside_with(&self, region: usize, id: &[u8; 32], vouchers: &[Value]) -> Result<Value, Refusal> {
        if self.set_aside.is_none() || region >= ITS {
            return Ok(Value::Null);
        }
        let records = self.aside_records(region, id)?;
        let total = records.len();
        let list: Vec<Value> = records.into_iter().take(MOST_ASIDE).map(|mut r| {
            if r["relation"] == "was filed under" {
                let mut told = HashSet::new();
                r["same_dna_on"] = vouchers.iter().filter(|v| v["source"] == "mycomap" && marks(v) & VALIDATED != 0 && !something_else(v) && v["observation"] != r["observation"] && told.insert(specimen_of(v)))
                    .take(3).map(|v| json!({"id": v["id"], "name": v["name"], "url": v["url"], "observation": v["observation"], "record_number": v["record_number"]})).collect();
            }
            r
        }).collect();
        Ok(json!({"total": total, "records": list}))
    }

    /// The records set aside with exactly the bases of a match, in short, with the way to each one's specimen. Null when there are none.
    pub(super) fn aside_brief(&self, region: usize, id: &[u8; 32]) -> Result<Value, Refusal> {
        if self.set_aside.is_none() || region >= ITS {
            return Ok(Value::Null);
        }
        let records = self.aside_records(region, id)?;
        if records.is_empty() {
            return Ok(Value::Null);
        }
        let brief = |r: &Value| ["id", "url", "relation", "reasons", "observation", "observation_url", "reads"].into_iter().filter(|k| !r[*k].is_null()).map(|k| (k.to_owned(), r[k].clone())).collect::<Map<_, _>>();
        Ok(json!({"total": records.len(), "records": records.iter().take(MOST_BRIEF).map(brief).collect::<Vec<_>>()}))
    }

    /// What was set aside near a pasted sequence and read more than once, for the matches of a search (Stephen, 2026-12-28). It has no place, sample
    /// or study to go by, so a search among some of those leaves it out. So does one without the shelf that public samples have it on.
    pub(super) fn aside_repeated(&self, region: usize, wanted: Wanted, q: &[u8], ends: u8, limit: f64, only: Option<&narrow::Fits>) -> Result<Vec<Close>, Refusal> {
        let Some(parts) = self.set_aside.as_ref().filter(|_| region < ITS && only.is_none_or(|o| o.any_sample())) else { return Ok(Vec::new()) };
        let (mut kept, mut t) = (Vec::new(), Vec::new());
        for c in search_adjusted_parts(&parts[region], q, ends, limit) {
            self.read(region, SET_ASIDE, c.hit.id, &mut t);
            let id = identify(&dna::to_string(&t));
            if read_again(&self.aside_records(region, &id)?) && self.unseen(region, wanted, &id)?.is_empty() {
                kept.push(c);
            }
        }
        Ok(kept)
    }

    /// The sequences set aside near a pasted one that aren't among its matches, by adjusted identity, the closest first. Null when the edition holds none.
    pub(super) fn aside_near(&self, region: usize, q: &[u8], ends: u8, limit: f64, only: Option<&narrow::Fits>) -> Result<Value, Refusal> {
        let Some(parts) = self.set_aside.as_ref().filter(|_| region < ITS) else { return Ok(Value::Null) };
        let mut found = search_adjusted_parts(&parts[region], q, ends, limit);
        found.sort_by_key(|c| (c.score.edits, c.hit.alignment.edits, c.hit.id));
        let (mut list, mut total, mut told, mut t) = (Vec::new(), 0, HashSet::new(), Vec::new());
        for c in &found {
            self.read(region, SET_ASIDE, c.hit.id, &mut t);
            let bases = dna::to_string(&t);
            let id = identify(&bases);
            if !told.insert(id) {
                continue;
            }
            let records = self.aside_records(region, &id)?;
            if records.is_empty() || only.is_none_or(|o| o.any_sample()) && read_again(&records) {
                continue;
            }
            total += 1;
            if list.len() < MOST_ASIDE {
                list.push(json!({"id": hex(&id), "complete": c.hit.open == 0, "differences": c.score.edits, "compared": c.score.scored, "bases": bases, "record_count": records.len(), "records": records.into_iter().take(MOST_RECORDS).collect::<Vec<_>>()}));
            }
        }
        Ok(json!({"total": total, "matches": list}))
    }
}
