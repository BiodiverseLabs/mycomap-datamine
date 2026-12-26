//! Makes made-up data of a larger size for a speed test. The test copies this file to search/src/bin.
//!   grow pick SEGMENT N SEED              N complete sequences of 120 to 400 bases, one a line
//!   grow copy SEGMENT OUT SEED LOW HIGH   the same number of sequences, each with LOW to HIGH percent of its bases changed

use its_search::{dna, segment};
use std::path::Path;

struct Random(u64);
impl Random {
    fn next(&mut self) -> u64 {
        self.0 = self.0.wrapping_add(0x9E37_79B9_7F4A_7C15);
        let z = (self.0 ^ self.0 >> 30).wrapping_mul(0xBF58_476D_1CE4_E5B9);
        let z = (z ^ z >> 27).wrapping_mul(0x94D0_49BB_1331_11EB);
        z ^ z >> 31
    }
    fn below(&mut self, n: usize) -> usize {
        (self.next() % n as u64) as usize
    }
}

fn main() -> Result<(), Box<dyn std::error::Error>> {
    let a: Vec<String> = std::env::args().skip(1).collect();
    let a: Vec<&str> = a.iter().map(String::as_str).collect();
    let old = segment::Segment::open(std::fs::read(a.get(1).ok_or("see the top of grow.rs")?)?)?;
    let mut s = Vec::new();
    match a[..] {
        ["pick", _, n, seed] => {
            let mut random = Random(seed.parse()?);
            let ids = old.complete_ids(120..401);
            if ids.is_empty() {
                return Err("no complete sequences of 120 to 400 bases".into());
            }
            for _ in 0..n.parse()? {
                let id = ids.start + random.below(ids.len());
                old.read(old.class_of(id), id, &mut s);
                println!("{}", dna::to_string(&s));
            }
        }
        ["copy", _, out, seed, low, high] => {
            let mut random = Random(seed.parse()?);
            let (low, high): (f64, f64) = (low.parse()?, high.parse()?);
            let mut made = Vec::with_capacity(old.len);
            for class in &old.classes {
                for id in class.ids.clone() {
                    old.read(class, id, &mut s);
                    let share = (low + (high - low) * random.below(1000) as f64 / 1000.0) / 100.0;
                    for _ in 0..((s.len() as f64 * share).round() as usize).max(1) {
                        let at = random.below(s.len());
                        match random.below(10) {
                            0 => s.insert(at, 1 << random.below(4)),
                            1 if s.len() > 40 => { s.remove(at); }
                            _ => s[at] = 1 << random.below(4),
                        }
                    }
                    made.push((s.as_slice().to_vec(), class.open));
                }
            }
            drop(old);
            let (bytes, _) = segment::build(&made, true)?;
            segment::save(Path::new(out), &bytes)?;
        }
        _ => return Err("see the top of grow.rs".into()),
    }
    Ok(())
}
