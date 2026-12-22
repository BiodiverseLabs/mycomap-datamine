//! Checks the index against comparing with everything, and measures speed. See HELP.

use its_search::align::{align, distance, LEFT_OPEN};
use its_search::search::{edits_allowed, search, within, Work};
use its_search::segment::{self, Segment};
use memmap2::Mmap;
use std::sync::atomic::{AtomicUsize, Ordering};
use std::sync::Mutex;
use std::time::Instant;

const HELP: &str = "\
measure check SEGMENT PERCENT QUERIES [LENGTHS] [OPEN] [NUMBERS_FILE]
    Queries are sequences from the segment with 0 to 6 random edits, optionally from a length range such as 40-120, cut
    short at an open end (1 left, 2 right), or drawn from a file of sequence numbers. Compares every answer with the
    answer from aligning everything.
measure time SEGMENT PERCENT QUERIES [LENGTHS] [OPEN] [NUMBERS_FILE]
    The same queries, timed one after another.
measure grow SEGMENT COUNT OUT [--no-index]
    Writes a segment of COUNT sequences: the real complete ones, and copies of them with 1 to 6 random edits.";

type Failure = Box<dyn std::error::Error>;

/// A small repeatable random number generator (splitmix64).
struct Random(u64);

impl Random {
    fn below(&mut self, n: usize) -> usize {
        self.0 = self.0.wrapping_add(0x9E37_79B9_7F4A_7C15);
        let mut z = self.0;
        z = (z ^ z >> 30).wrapping_mul(0xBF58_476D_1CE4_E5B9);
        z = (z ^ z >> 27).wrapping_mul(0x94D0_49BB_1331_11EB);
        ((z ^ z >> 31) % n as u64) as usize
    }

    fn edit(&mut self, s: &mut Vec<u8>, edits: usize) {
        for _ in 0..edits {
            let at = self.below(s.len());
            match self.below(4) {
                0 => { s.remove(at); }
                1 => s.insert(at, 1 << self.below(4)),
                _ => s[at] = 1 << self.below(4),
            }
        }
    }
}

fn main() -> Result<(), Failure> {
    let args: Vec<String> = std::env::args().skip(1).collect();
    if args.len() < 4 {
        return Err(HELP.into());
    }
    let s = Segment::open(unsafe { Mmap::map(&std::fs::File::open(&args[1])?)? })?;
    if args[0] == "grow" {
        return grow(&s, args[2].parse()?, &args[3], args.len() < 5);
    }
    let limit = args[2].parse::<f64>()? / 100.0;
    let (low, high) = args.get(4).and_then(|r| r.split_once('-')).map_or(Ok((0, usize::MAX)), |(a, b)| a.parse().and_then(|a| Ok((a, b.parse()?))))?;
    let open: u8 = args.get(5).map_or(Ok(0), |o| o.parse())?;
    let from: Vec<usize> = match args.get(6) {
        Some(path) => std::fs::read_to_string(path)?.split_whitespace().map(|x| x.parse()).collect::<Result<_, _>>()?,
        None => (0..s.complete).collect(),
    };
    let from: Vec<usize> = from.into_iter().filter(|&id| id < s.complete && (low..=high).contains(&s.class_of(id).length)).collect();
    let mut random = Random(7);
    let queries: Vec<Vec<u8>> = (0..args[3].parse()?).map(|_| {
        let id = from[random.below(from.len())];
        let mut q = Vec::new();
        s.read(s.class_of(id), id, &mut q);
        if open != 0 {
            let keep = (q.len() * (50 + random.below(45)) / 100).max(its_search::search::MIN_OVERLAP).min(q.len());
            if open & LEFT_OPEN != 0 { q.drain(..q.len() - keep); } else { q.truncate(keep); }
        }
        let edits = random.below(7);
        random.edit(&mut q, edits);
        q
    }).collect();
    match args[0].as_str() {
        "check" => check(&s, &queries, open, limit),
        "time" => time(&s, &queries, open, limit),
        _ => return Err(HELP.into()),
    }
    Ok(())
}

/// The same question answered by aligning the query with every complete sequence.
fn everything(s: &Segment<Mmap>, q: &[u8], open: u8, limit: f64) -> Vec<(usize, usize)> {
    let (k, mut t, mut out) = (edits_allowed(q.len(), limit), Vec::new(), Vec::new());
    for class in s.classes.iter().filter(|c| c.open == 0) {
        for id in class.ids.clone() {
            s.read(class, id, &mut t);
            if open == 0 && distance(q, &t, k).is_none() {
                continue;
            }
            let center = if open & LEFT_OPEN != 0 { t.len() as i64 - q.len() as i64 } else { 0 };
            if let Some(a) = align(q, open, &t, 0, center, k) {
                if within(&a, limit) && (open == 0 || a.span() >= its_search::search::MIN_OVERLAP) {
                    out.push((id, a.edits));
                }
            }
        }
    }
    out
}

fn check(s: &Segment<Mmap>, queries: &[Vec<u8>], open: u8, limit: f64) {
    let (next, tally) = (AtomicUsize::new(0), Mutex::new([0usize; 4]));
    std::thread::scope(|scope| {
        for _ in 0..std::thread::available_parallelism().map_or(1, |n| n.get()) {
            scope.spawn(|| while let Some(q) = queries.get(next.fetch_add(1, Ordering::Relaxed)) {
                let truth = everything(s, q, open, limit);
                let mut found: Vec<_> = search(s, q, open, limit).0.iter().filter(|h| h.open == 0).map(|h| (h.id, h.alignment.edits)).collect();
                found.sort_unstable();
                let missed = truth.iter().filter(|x| found.binary_search_by_key(&x.0, |f| f.0).is_err()).count();
                let differ = found.iter().filter(|x| truth.binary_search(x).is_err()).count();
                let mut t = tally.lock().unwrap();
                for (sum, x) in t.iter_mut().zip([truth.len(), missed, differ, usize::from(missed + differ > 0)]) {
                    *sum += x;
                }
            });
        }
    });
    let [truth, missed, differ, wrong] = tally.into_inner().unwrap();
    println!("{} queries at {}%: {truth} true matches, {missed} missed, {differ} wrong or with other edit counts, {wrong} queries affected", queries.len(), limit * 100.0);
}

fn time(s: &Segment<Mmap>, queries: &[Vec<u8>], open: u8, limit: f64) {
    let (mut times, mut hits, mut work) = (Vec::new(), Vec::new(), Vec::<Work>::new());
    for q in queries {
        let start = Instant::now();
        let (h, w) = search(s, q, open, limit);
        times.push(start.elapsed().as_secs_f64() * 1000.0);
        hits.push(h.len());
        work.push(w);
    }
    times.sort_by(f64::total_cmp);
    hits.sort_unstable();
    let middle = |f: fn(&Work) -> usize| { let mut v: Vec<_> = work.iter().map(f).collect(); v.sort_unstable(); (v[v.len() / 2], v[v.len() - 1]) };
    let n = times.len();
    println!("{} sequences, {:.0} bytes each, {}% different: median {:.2} ms, 95% {:.2} ms, slowest {:.2} ms; hits median {} max {}; lookups {:?}, compared {:?}, scanned {:?}, scans {}",
        s.len, s.size() as f64 / s.len as f64, limit * 100.0, times[n / 2], times[n * 95 / 100], times[n - 1], hits[n / 2], hits[n - 1],
        middle(|w| w.lookups), middle(|w| w.compared), middle(|w| w.scanned), work.iter().filter(|w| w.scanned > 0).count());
}

fn grow(s: &Segment<Mmap>, count: usize, out: &str, index: bool) -> Result<(), Failure> {
    let (mut random, mut t) = (Random(11), Vec::new());
    let mut all = Vec::with_capacity(count);
    for i in 0..count {
        let id = i % s.complete;
        s.read(s.class_of(id), id, &mut t);
        if i >= s.complete {
            let edits = 1 + random.below(6);
            random.edit(&mut t, edits);
            t.iter_mut().for_each(|m| *m &= m.wrapping_neg()); // reads rarely hold ambiguity codes, so keep one base of each
        }
        all.push((t.as_slice().into(), 0));
    }
    let start = Instant::now();
    let (bytes, _) = segment::build(&all, index)?;
    println!("built in {:.1} s, {:.0} bytes a sequence", start.elapsed().as_secs_f64(), bytes.len() as f64 / count as f64);
    Ok(segment::save(std::path::Path::new(out), &bytes)?)
}
