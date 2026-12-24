//! The closest references of many sequences, by adjusted identity.
//!
//!     closest SEGMENT PERCENT LOOK < sequences.tsv > closest.tsv
//!
//! Input: key, bases of a complete region. Output, for each sequence with a reference no more than PERCENT different: key, differences,
//! scored places, and the numbers of all references that are equally close, with commas between. Works on all cores.
//!
//! The references are read into memory: on many cores, asking the system for each page of a file takes longer than the search.
//!
//! LOOK is how far to look by plain count, in percent. The website looks 10% away, which is too slow for millions of sequences.

use its_search::{adjusted::adjust, dna, search::{search, stay_on_one_thread}, segment::Segment};
use std::error::Error;
use std::io::{self, BufRead, BufWriter, Write};
use std::sync::{atomic::{AtomicUsize, Ordering}, Mutex};

const TOGETHER: usize = 1 << 16;
const TAKEN: usize = 64;

fn main() -> Result<(), Box<dyn Error>> {
    let args: Vec<String> = std::env::args().skip(1).collect();
    let [path, percent, look] = &args[..] else { return Err("closest SEGMENT PERCENT LOOK < sequences.tsv".into()) };
    let (references, limit, look) = (Segment::open(std::fs::read(path)?)?, percent.parse::<f64>()? / 100.0, look.parse::<f64>()? / 100.0);
    let one = |line: &str| -> Result<Option<String>, String> {
        let (key, bases) = line.split_once('\t').ok_or("expected key, bases")?;
        let q = dna::parse(bases.as_bytes()).map_err(|c| format!("{key}: '{c}' is not a base"))?;
        let mut t = Vec::new();
        let found: Vec<(usize, usize, usize)> = search(&references, &q, 0, look).0.into_iter().filter_map(|mut hit| {
            references.read(references.class_of(hit.id), hit.id, &mut t);
            let score = adjust(&q, &t, &mut hit.alignment);
            score.within(limit).then_some((score.edits, score.scored, hit.id))
        }).collect();
        // Shares are compared as products, because the overlap with a reference that is cut short is shorter.
        let Some(best) = found.iter().map(|c| (c.0, c.1)).min_by(|a, b| (a.0 * b.1).cmp(&(b.0 * a.1)).then(b.1.cmp(&a.1))) else { return Ok(None) };
        let equal: Vec<String> = found.iter().filter(|c| c.0 * best.1 == best.0 * c.1).map(|c| c.2.to_string()).collect();
        Ok(Some(format!("{key}\t{}\t{}\t{}\n", best.0, best.1, equal.join(","))))
    };
    stay_on_one_thread();
    let cores = std::thread::available_parallelism().map_or(1, |n| n.get());
    let (mut lines, mut out) = (io::stdin().lock().lines(), BufWriter::new(io::stdout().lock()));
    loop {
        let some = lines.by_ref().take(TOGETHER).collect::<Result<Vec<_>, _>>()?;
        if some.is_empty() {
            return Ok(out.flush()?);
        }
        let (next, done) = (AtomicUsize::new(0), Mutex::new(Vec::new()));
        std::thread::scope(|scope| {
            for _ in 0..cores {
                scope.spawn(|| loop {
                    let from = next.fetch_add(TAKEN, Ordering::Relaxed);
                    if from >= some.len() {
                        break;
                    }
                    let answers: Vec<_> = some[from..some.len().min(from + TAKEN)].iter().filter_map(|l| one(l).transpose()).collect();
                    done.lock().expect("no thread stops while holding it").push((from, answers));
                });
            }
        });
        let mut done = done.into_inner()?;
        done.sort_by_key(|d| d.0);
        for answer in done.into_iter().flat_map(|d| d.1) {
            out.write_all(answer?.as_bytes())?;
        }
    }
}
