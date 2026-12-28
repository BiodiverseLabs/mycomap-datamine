//! Only what fits: a search among some samples, a list of every sequence that fits, and the studies to credit for either.

use super::questions::fold;
use super::tree::{country, Only};
use super::*;

/// What someone wants to see. Empty lists and zeros leave nothing out.
#[derive(Default, Clone, Debug, PartialEq)]
pub struct Narrow {
    pub regions: Vec<usize>,
    /// Conditions on samples, by the names in SAMPLE_FIELDS and "study". Country and state are asked of specimens too.
    pub only: Vec<(String, String)>,
    /// Counted among the samples that fit.
    pub min_samples: usize,
    pub min_studies: usize,
    /// Whether to leave out likely errors, and what is likely not a fungus. If nobody said, a search does what the server's settings say, and a list shows them.
    pub leave: Omit,
}

/// The same, by the numbers this edition uses.
pub(super) struct Fits<'a> {
    wish: &'a Narrow,
    only: Only,
    leave: Leave,
}

impl Fits<'_> {
    pub(super) fn leave(&self) -> Leave {
        self.leave
    }

    pub(super) fn looks_at(&self, region: usize) -> bool {
        self.wish.regions.is_empty() || self.wish.regions.contains(&region)
    }

    pub(super) fn sample(&self, s: &Sample) -> bool {
        self.only.holds(s)
    }

    /// Whether nothing is asked of samples and places.
    pub(super) fn any_sample(&self) -> bool {
        self.wish.only.is_empty() && self.wish.min_samples == 0 && self.wish.min_studies == 0
    }

    pub(super) fn record(&self, r: &Value) -> bool {
        self.wish.only.iter().all(|(field, wanted)| match field.as_str() {
            "country" => r["country"].as_str().is_some_and(|v| fold(&country(v)) == fold(&country(wanted))),
            "state" => r["state"].as_str().is_some_and(|v| fold(v) == fold(wanted)),
            _ => true,
        })
    }

    fn enough(&self, samples: usize, studies: usize) -> bool {
        samples >= self.wish.min_samples.max(1) && studies >= self.wish.min_studies
    }
}

/// A sequence that fits: the samples, studies and reads are those among the samples that fit.
pub struct Row {
    region: usize,
    number: usize,
    samples: usize,
    studies: usize,
    reads: i64,
}

/// How many sequences are read before others get a turn.
const STEP: usize = 20_000;

impl Edition {
    fn fits<'a>(&self, wish: &'a Narrow) -> Result<Fits<'a>, Refusal> {
        if wish.leave.errors == Some(true) && !self.flags_errors {
            return Err(Refusal::Bad("this edition does not say which sequences are likely errors".into()));
        }
        if wish.leave.others == Some(true) && !self.says_fungal && self.kinds.is_none() {
            return Err(Refusal::Bad("this edition does not say which sequences are likely not fungi".into()));
        }
        self.known_place(&wish.only.iter().map(|(a, b)| (a.as_str(), b.as_str())).collect::<Vec<_>>())?;
        let only = self.only(&wish.only);
        // A word that no sample has is more likely a misspelling than an answer. Places were looked up in the whole catalog.
        for (field, wanted) in wish.only.iter().filter(|x| !["country", "state"].contains(&x.0.as_str())) {
            let this = self.only(&[(field.clone(), wanted.clone())]);
            if !self.sampled.iter().any(|s| this.holds(s)) {
                return Err(Refusal::Missing(format!("no sample searched so far has the {field} {wanted:?}. The names in use are at /api/v1/samples/totals")));
            }
        }
        Ok(Fits { wish, only, leave: self.leaves(wish.leave) })
    }

    /// Whether a public sequence is likely not a fungus.
    fn is_other(&self, region: usize, number: usize) -> Result<bool, Refusal> {
        Ok(self.fungal(region, Some(number))? == "not fungal")
    }

    /// Refuses a wish that this edition can't answer, before any work is done for it.
    pub fn can_narrow(&self, wish: &Narrow) -> Result<(), Refusal> {
        self.fits(wish).map(|_| ())
    }

    /// `find` among what fits.
    pub fn find_narrowed(&self, bases: &str, limit: f64, wish: &Narrow) -> Result<Value, Refusal> {
        let plain = Omit { set_aside: wish.leave.set_aside, genbank: wish.leave.genbank, ..Omit::default() };
        if *wish == (Narrow { leave: plain, ..Narrow::default() }) {
            return self.find(bases, limit, plain);
        }
        self.find_fitting(bases, limit, self.wanted(self.leaves(wish.leave)), Some(&self.fits(wish)?), wish.leave)
    }

    /// Drops the matches that don't fit. A public sequence with too few samples stays if a fitting specimen has it, so that its counts are shown.
    pub(super) fn keep_fitting(&self, region: usize, q: &[u8], only: &Fits, vouchers: &mut Vec<Close>, samples: &mut Vec<Close>) -> Result<(), Refusal> {
        let (mut t, mut on_specimens) = (Vec::new(), HashSet::new());
        let mut kept = Vec::new();
        for c in vouchers.drain(..) {
            if self.with(|db| records_of(db, region, c.hit.id))?.iter().any(|r| only.record(r)) {
                self.read(region, VOUCHERS, c.hit.id, &mut t);
                on_specimens.insert(identify(&dna::to_string(&t)));
                kept.push(c);
            }
        }
        *vouchers = kept;
        let is_pasted = |number: usize| { let mut t = Vec::new(); self.read(region, SAMPLES, number, &mut t); t == q };
        let mut kept = Vec::new();
        for c in samples.drain(..) {
            let n = self.count(region, c.hit.id, &only.only, !only.wish.only.is_empty())?;
            let mut fits = only.enough(n.samples, n.studies) && (is_pasted(c.hit.id)
                || !(only.leave.errors && c.hit.open == 0 && self.flagged(region, Some(c.hit.id))? == true) && !(only.leave.others && self.is_other(region, c.hit.id)?));
            if !fits && !on_specimens.is_empty() {
                self.read(region, SAMPLES, c.hit.id, &mut t);
                fits = on_specimens.contains(&identify(&dna::to_string(&t)));
            }
            if fits {
                kept.push(c);
            }
        }
        *samples = kept;
        Ok(())
    }

    /// How many samples could have shown a sequence of a region: those that fit and have reads of it.
    pub(super) fn checked_among(&self, region: usize, only: Option<&Fits>) -> Value {
        let (samples, studies) = match only {
            None => self.checked[region],
            Some(only) => {
                let mut could = Tally::new(self);
                self.sampled.iter().filter(|s| s.reads[region] > 0 && only.sample(s)).for_each(|s| could.add(s));
                (could.samples, could.studies())
            }
        };
        json!({"samples": samples, "studies": studies})
    }

    /// Opens what a long job reads the specimens from, because the files of changed ones are removed when newer ones came.
    pub fn hold_open(&self) {
        let nested = self.with(|_| self.with(|db| db.query_row("select count(*) from (select 1 from record limit 1)", [], |r| r.get::<_, i64>(0))));
        nested.expect("the edition's database answers");
    }

    /// Every public sequence that fits, those in the most samples first, and the numbers of the studies they were found in.
    /// `rest` is called now and then, to let others go first; it can also stop the work.
    pub fn every(&self, wish: &Narrow, most: usize, rest: &dyn Fn() -> Result<(), Refusal>) -> Result<(Vec<Row>, HashSet<usize>), Refusal> {
        let only = self.fits(wish)?;
        let (mut rows, mut credited, mut total) = (Vec::new(), HashSet::new(), 0usize);
        let study = wish.only.iter().find(|x| x.0 == "study").filter(|_| self.by_study)
            .and_then(|x| self.sampled.iter().position(|s| self.studied[s.study].eq_ignore_ascii_case(&x.1)));
        let mut add = |row: Row, studies: &HashSet<usize>| -> Result<(), Refusal> {
            if only.enough(row.samples, row.studies) && !(wish.leave.errors == Some(true) && self.flagged(row.region, Some(row.number))? == true)
                && !(wish.leave.others == Some(true) && self.is_other(row.region, row.number)?) {
                total += 1;
                credited.extend(studies);
                if total <= most {
                    rows.push(row);
                }
            }
            Ok(())
        };
        for region in (0..ALL).filter(|r| only.looks_at(*r)) {
            if let Some(first) = study {
                // One study's sequences are listed in a table of their own.
                let mut numbers: Vec<usize> = self.with(|db| db.prepare_cached("select number from studied where study = ? and region = ?")?.query_map(params![first, region + 1], |r| r.get(0))?.collect())?;
                if self.has_one_sample {
                    // Those of one sample are not in that table.
                    let of_study = self.sampled[first].study;
                    for sample in (0..self.sampled.len()).filter(|n| self.sampled[*n].study == of_study) {
                        numbers.extend(self.with(|db| db.prepare_cached("select number from one.single where sample = ? and region = ?")?.query_map(params![sample, region + 1], |r| r.get(0))?.collect::<rusqlite::Result<Vec<usize>>>())?);
                    }
                }
                for some in numbers.chunks(STEP) {
                    rest()?;
                    for number in some {
                        let n = self.count(region, *number, &only.only, true)?;
                        add(Row { region, number: *number, samples: n.samples, studies: n.studies, reads: n.reads }, &HashSet::from([self.sampled[first].study]))?;
                    }
                }
                continue;
            }
            for (part, segment) in self.samples[region].0.iter().enumerate() {
                for from in (0..segment.len).step_by(STEP) {
                    rest()?;
                    let range = params![region + 1, segment::number(part, from), segment::number(part, (from + STEP).min(segment.len)) - 1];
                    if wish.only.is_empty() {
                        let some: Vec<Row> = self.with(|db| db.prepare_cached("select number, samples, studies, reads from summary where region = ? and number between ? and ?")?
                            .query_map(range, |r| Ok(Row { region, number: r.get(0)?, samples: r.get(1)?, studies: r.get(2)?, reads: r.get(3)? }))?.collect())?;
                        for row in some {
                            add(row, &HashSet::new())?;
                        }
                        continue;
                    }
                    let some: Vec<(usize, usize, i64)> = self.with(|db| {
                        let mut ask = db.prepare_cached("select number, sample, reads from found where region = ? and number between ? and ? order by number")?;
                        let mut found = ask.query(range)?;
                        let mut fitting = Vec::new();
                        while let Some(r) = found.next()? {
                            let sample: usize = r.get(1)?;
                            if only.sample(&self.sampled[sample]) {
                                fitting.push((r.get(0)?, sample, r.get(2)?));
                            }
                        }
                        Ok(fitting)
                    })?;
                    for of_one in some.chunk_by(|a, b| a.0 == b.0) {
                        let studies: HashSet<usize> = of_one.iter().map(|x| self.sampled[x.1].study).collect();
                        add(Row { region, number: of_one[0].0, samples: of_one.len(), studies: count_studies(of_one.iter().map(|x| &self.sampled[x.1])), reads: of_one.iter().map(|x| x.2).sum() }, &studies)?;
                    }
                }
            }
        }
        if total > most {
            return Err(Refusal::Bad(format!("{total} sequences fit, and one export holds up to {most}. Ask for more samples or studies, one region, or a smaller place")));
        }
        if wish.only.is_empty() {
            // Which studies hold them was not looked up one by one, so all that were searched are credited.
            credited.extend(self.sampled.iter().filter(|s| (0..ALL).any(|r| only.looks_at(r) && s.reads[r] > 0)).map(|s| s.study));
        }
        rows.sort_by_key(|r| (std::cmp::Reverse(r.samples), std::cmp::Reverse(r.reads), r.region, r.number));
        Ok((rows, credited))
    }

    /// One of those with all a list says about it, and its bases.
    pub fn every_row(&self, row: &Row) -> Result<Value, Refusal> {
        let mut out = self.found_row((row.region, row.number, row.samples as i64, row.reads))?;
        let mut bases = Vec::new();
        self.samples[row.region].read(row.number, &mut bases);
        out["studies_here"] = row.studies.into();
        out["bases"] = dna::to_string(&bases).into();
        Ok(out)
    }

    // ------------------------------------------------------------ credits

    /// The studies whose samples hold any of some sequences, by number, among the samples that fit.
    pub fn studies_holding(&self, sequences: &[(usize, String)], wish: &Narrow) -> Result<HashSet<usize>, Refusal> {
        let only = self.fits(wish)?;
        Ok(self.holding(sequences)?.keys().map(|n| &self.sampled[*n]).filter(|s| only.sample(s)).map(|s| s.study).collect())
    }

    /// The studies one sequence was found in, by number.
    pub fn studies_with(&self, id: &str, region: Option<usize>) -> Result<HashSet<usize>, Refusal> {
        Ok(self.all_samples_of(id, region)?.1.iter().map(|s| s.sample.study).collect())
    }

    /// The studies of the samples that fit, by number.
    pub fn studies_fitting(&self, wish: &Narrow) -> Result<HashSet<usize>, Refusal> {
        let only = self.fits(wish)?;
        Ok(self.sampled.iter().filter(|s| only.sample(s)).map(|s| s.study).collect())
    }

    /// What is known about some studies, by accession: title, submitter and papers.
    pub fn credits(&self, studies: &HashSet<usize>) -> Result<Vec<Value>, Refusal> {
        let ids: std::collections::BTreeSet<&str> = studies.iter().map(|n| self.studied[*n].as_str()).collect();
        Ok(self.with(|db| {
            let mut one = db.prepare_cached("select facts from study where id = ?")?;
            ids.iter().map(|id| {
                let known: Value = one.query_row([id], |r| r.get::<_, String>(0)).optional()?.map_or(Value::Null, |t| serde_json::from_str(&t).expect("facts are JSON"));
                Ok(json!({"study": id, "title": known["title"], "submitter": known["center"], "bioproject": known["bioproject"], "papers": known["papers"].as_array().cloned().unwrap_or_default()}))
            }).collect()
        })?)
    }
}
