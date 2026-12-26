//! The nearest references of a few thousand sequences, by adjusted identity: not only the closest ones, as closest.rs, but the next ones too.
//!
//!     near SEGMENT PERCENT LOOK TOP [whole] < sequences.tsv > near.tsv
//!
//! Input: key, bases of a complete region. Output, nearest first: key, number of the reference, differences, scored places, bases. At most TOP lines for each
//! sequence, but all the references as close as the last one of them, up to ten times TOP. Works on all cores.
//!
//! With `whole`, only references that hold the complete region: a short piece fits many sequences without a difference.
//! PERCENT is the limit by adjusted identity, and LOOK is how far to look by plain count, in percent.

use its_search::{adjusted::adjust, dna, search::{search, stay_on_one_thread}, segment::Segment};
use std::error::Error;
use std::io::{self, BufRead, BufWriter, Write};
use std::sync::{atomic::{AtomicUsize, Ordering}, Mutex};

fn main() -> Result<(), Box<dyn Error>> {
    let args: Vec<String> = std::env::args().skip(1).collect();
    let (path, percent, look, top, whole) = match &args[..] {
        [path, percent, look, top] => (path, percent, look, top, false),
        [path, percent, look, top, word] if word == "whole" => (path, percent, look, top, true),
        _ => return Err("near SEGMENT PERCENT LOOK TOP [whole] < sequences.tsv".into()),
    };
    let segment = Segment::open(std::fs::read(path)?)?;
    let (limit, look, top) = (percent.parse::<f64>()? / 100.0, look.parse::<f64>()? / 100.0, top.parse::<usize>()?);
    if top == 0 {
        return Err("TOP must be 1 or more".into());
    }
    let lines: Vec<String> = io::stdin().lock().lines().collect::<Result<_, _>>()?;
    let one = |line: &str| -> Result<String, String> {
        let (key, bases) = line.split_once('\t').ok_or("expected key, bases")?;
        let q = dna::parse(bases.as_bytes()).map_err(|c| format!("{key}: '{c}' is not a base"))?;
        let mut t = Vec::new();
        let mut found: Vec<(usize, usize, usize)> = search(&segment, &q, 0, look).0.into_iter().filter(|hit| !whole || segment.class_of(hit.id).open == 0).filter_map(|mut hit| {
            segment.read(segment.class_of(hit.id), hit.id, &mut t);
            let score = adjust(&q, &t, &mut hit.alignment);
            score.within(limit).then_some((score.edits, score.scored, hit.id))
        }).collect();
        // Shares are compared as products, as in closest.rs.
        found.sort_by(|a, b| (a.0 * b.1).cmp(&(b.0 * a.1)).then(a.2.cmp(&b.2)));
        if let Some(last) = found.get(top - 1).copied() {
            let ties = found.iter().take_while(|f| f.0 * last.1 <= last.0 * f.1).count();
            found.truncate(ties.min(10 * top));
        }
        Ok(found.iter().map(|(edits, scored, id)| {
            segment.read(segment.class_of(*id), *id, &mut t);
            format!("{key}\t{id}\t{edits}\t{scored}\t{}\n", dna::to_string(&t))
        }).collect())
    };
    stay_on_one_thread();
    let cores = std::thread::available_parallelism().map_or(1, |n| n.get());
    let (next, done) = (AtomicUsize::new(0), Mutex::new(vec![String::new(); lines.len()]));
    std::thread::scope(|scope| -> Result<(), Box<dyn Error>> {
        let workers: Vec<_> = (0..cores).map(|_| scope.spawn(|| -> Result<(), String> {
            loop {
                let i = next.fetch_add(1, Ordering::Relaxed);
                let Some(line) = lines.get(i) else { return Ok(()) };
                let text = one(line)?;
                done.lock().unwrap()[i] = text;
            }
        })).collect();
        for w in workers {
            w.join().expect("a thread stopped")?;
        }
        Ok(())
    })?;
    let mut out = BufWriter::new(io::stdout().lock());
    for text in done.into_inner()? {
        out.write_all(text.as_bytes())?;
    }
    Ok(())
}
