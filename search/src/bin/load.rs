//! Measures searches over many segments at once, with files that may not fit in memory. See HELP.

use its_search::search::search_closest;
use its_search::segment::{self, Segment};
use its_search::dna;
use memmap2::Mmap;
use std::sync::atomic::{AtomicUsize, Ordering};
use std::sync::Mutex;
use std::time::Instant;

const HELP: &str = "\
load QUERIES PERCENT USERS THREADS plain|random|batch SEGMENT...
    QUERIES has one sequence a line, complete unless a tab and its open ends follow (1 left, 2 right). USERS searches run at the same time, and each one spreads its segments over
    THREADS threads. plain leaves reading to the system's defaults, random turns off reading ahead, and batch also asks for
    all the pages of a step together. MOST in the environment is how many matches are lined up (200), as a page would show. Prints one line of JSON: times in ms, and pages read from disk per search.";

type Failure = Box<dyn std::error::Error>;

/// Pages this process had to wait for, and bytes it read from disk.
fn disk() -> (u64, u64) {
    let stat = std::fs::read_to_string("/proc/self/stat").unwrap_or_default();
    let faults = stat.rsplit(')').next().and_then(|s| s.split_whitespace().nth(9)?.parse().ok()).unwrap_or(0);
    let io = std::fs::read_to_string("/proc/self/io").unwrap_or_default();
    let read = io.lines().find_map(|l| l.strip_prefix("read_bytes: ")?.parse().ok()).unwrap_or(0);
    (faults, read)
}

fn main() -> Result<(), Failure> {
    let args: Vec<String> = std::env::args().skip(1).collect();
    if args.len() < 6 {
        return Err(HELP.into());
    }
    let queries: Vec<(Vec<u8>, u8)> = std::fs::read_to_string(&args[0])?.lines()
        .map(|l| {
        let (bases, open) = l.split_once('\t').unwrap_or((l, "0"));
        Ok::<_, Failure>((dna::parse(bases.as_bytes()).map_err(|c| format!("'{c}' is not a base"))?, open.parse()?))
    }).collect::<Result<_, _>>()?;
    let limit = args[1].parse::<f64>()? / 100.0;
    let (users, threads): (usize, usize) = (args[2].parse()?, args[3].parse()?);
    let mode = args[4].as_str();
    let most = std::env::var("MOST").map_or(Ok(200), |m| m.parse())?;
    let segments: Vec<Segment<Mmap>> = args[5..].iter().map(|path| {
        let mut segment = segment::open_file(path.as_ref())?;
        if mode != "batch" {
            segment.hint = |_, _| {};
        }
        if mode == "plain" {
            segment = Segment::open(unsafe { Mmap::map(&std::fs::File::open(path)?)? })?;
        }
        Ok::<_, Failure>(segment)
    }).collect::<Result<_, _>>()?;

    let one = |(q, open): &(Vec<u8>, u8)| -> (usize, usize) {
        let next = AtomicUsize::new(0);
        let sums = Mutex::new((0, 0));
        let work = || while let Some(s) = segments.get(next.fetch_add(1, Ordering::Relaxed)) {
            let found = search_closest(s, q, *open, limit, most);
            let mut sums = sums.lock().unwrap();
            sums.0 += found.total();
            sums.1 += found.work.compared;
        };
        if threads == 1 {
            work();
        } else {
            std::thread::scope(|scope| for _ in 0..threads { scope.spawn(work); });
        }
        sums.into_inner().unwrap()
    };
    let (next, results) = (AtomicUsize::new(0), Mutex::new(Vec::new()));
    let (before, start) = (disk(), Instant::now());
    std::thread::scope(|scope| for _ in 0..users {
        scope.spawn(|| while let Some(q) = queries.get(next.fetch_add(1, Ordering::Relaxed)) {
            let start = Instant::now();
            let (hits, compared) = one(q);
            let ms = start.elapsed().as_secs_f64() * 1000.0;
            results.lock().unwrap().push((ms, hits, compared));
        });
    });
    let (after, wall) = (disk(), start.elapsed().as_secs_f64());
    let results = results.into_inner().unwrap();
    let n = results.len();
    let share = |mut v: Vec<f64>, p: usize| { v.sort_by(f64::total_cmp); v[(n * p / 100).min(n - 1)] };
    let ms = |p| share(results.iter().map(|r| r.0).collect(), p);
    println!("{{\"mode\":\"{mode}\",\"percent\":{},\"users\":{users},\"threads\":{threads},\"segments\":{},\"sequences\":{},\"gb\":{:.2},\"searches\":{n},\
\"p50\":{:.2},\"p95\":{:.2},\"p99\":{:.2},\"max\":{:.2},\"per_second\":{:.2},\"faults\":{:.0},\"mb_read\":{:.2},\"hits_p50\":{},\"hits_p95\":{},\"compared_p50\":{},\"compared_p95\":{}}}",
        args[1], segments.len(), segments.iter().map(|s| s.len).sum::<usize>(), segments.iter().map(|s| s.size()).sum::<usize>() as f64 / 1e9,
        ms(50), ms(95), ms(99), ms(100), n as f64 / wall, (after.0 - before.0) as f64 / n as f64, (after.1 - before.1) as f64 / 1e6 / n as f64,
        share(results.iter().map(|r| r.1 as f64).collect(), 50), share(results.iter().map(|r| r.1 as f64).collect(), 95),
        share(results.iter().map(|r| r.2 as f64).collect(), 50), share(results.iter().map(|r| r.2 as f64).collect(), 95));
    Ok(())
}
