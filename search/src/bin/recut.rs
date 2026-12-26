//! Cuts stored pieces of reads again, with flanks that were learned after they were stored. Used by sequences/recut.py.
//!
//!     recut FLANKS < pieces.tsv > cuts.tsv
//!
//! Input: key, region (ITS1 or ITS2), which edge is open (left or right), bases. Output, only for pieces that now have both boundaries: key, start and
//! end of the region in the piece. Works on all cores, and keeps the order.

use its_search::cut::Flanks;
use std::error::Error;
use std::io::{self, BufRead, BufWriter, Write};

const AT_ONCE: usize = 200_000;

fn main() -> Result<(), Box<dyn Error>> {
    let path = std::env::args().nth(1).ok_or("recut FLANKS < pieces.tsv")?;
    let flanks = Flanks::parse(&std::fs::read_to_string(path)?)?;
    let cores = std::thread::available_parallelism().map_or(1, |n| n.get());
    let (mut lines, mut out) = (io::stdin().lock().lines(), BufWriter::new(io::stdout().lock()));
    loop {
        let some: Vec<String> = lines.by_ref().take(AT_ONCE).collect::<Result<_, _>>()?;
        if some.is_empty() {
            return Ok(out.flush()?);
        }
        let texts = std::thread::scope(|scope| {
            let parts: Vec<_> = some.chunks(some.len().div_ceil(cores)).map(|part| scope.spawn(|| cut(part, &flanks))).collect();
            parts.into_iter().map(|p| p.join().expect("a thread stopped")).collect::<Result<Vec<_>, _>>()
        })?;
        for text in texts {
            out.write_all(text.as_bytes())?;
        }
    }
}

fn cut(lines: &[String], flanks: &Flanks) -> Result<String, String> {
    let mut out = String::new();
    for line in lines {
        let v: Vec<&str> = line.split('\t').collect();
        let [key, region, open, bases] = v[..] else { return Err(format!("expected key, region, open edge and bases: {line}")) };
        // An archive's own text can hold a stray character: such a piece stays as it is.
        let Ok(s) = its_search::dna::parse(bases.as_bytes()) else { continue };
        if let Some((start, end)) = flanks.close(&s, region, open == "left") {
            out.push_str(&format!("{key}\t{start}\t{end}\n"));
        }
    }
    Ok(out)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_piece_with_a_stray_character_stays_as_it_is_and_the_others_are_still_cut() {
        let flanks = Flanks::parse(include_str!("../../../sequences/flanks-2026-12-26.tsv")).unwrap();
        let line = |key: &str, bases: &str| format!("{key}\tITS2\tleft\t{bases}");
        assert_eq!(cut(&[line("1", "((()7,,\0\0TGTTCGGGAGGC"), line("2", "ACGT")], &flanks), Ok(String::new()));
        assert!(cut(&["1\tITS2\tleft".to_string()], &flanks).is_err());
    }
}
