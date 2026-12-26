//! The likely group of very many sequences, such as fungus, plant or nematode, from the words of 15 bases that each group's references share.
//!
//!     group REFERENCES < sequences.tsv > groups.tsv
//!     group REFERENCES SEGMENT OUT [SEGMENT OUT ...]
//!
//! The second form writes a byte for each sequence of a segment, in the order of their numbers: 0 for no group, and otherwise the group's place in the list that it
//! prints, counted from 1. The groups are in alphabetical order.
//!
//! REFERENCES: group, genus, "sure" or nothing, bases, one reference a line. Input: key, bases. Output, for each sequence: key, group or nothing, words that spoke for it, and words
//! that spoke for the group after it. Works on all cores.
//!
//! This only sorts sequences into groups. Names come from full comparisons (near.rs), which take thousands of times as long.
//!
//! A word speaks for a group when at least 4 in 5 of the genera that have it belong to that group, so a few references filed under the wrong organism do no harm.
//! Molds grow on plants, so GenBank holds hundreds of plant records with the DNA of a Cladosporium or an Aspergillus, from more genera of plants than there are
//! of such molds. A reference that isn't sure is therefore left out when half of its words are in sure references of another group, as types and specimens are.
//!
//! A sequence gets a group when at least 6 words speak for it, and at least 3 times as many as for any other group.

use its_search::{dna, segment::Segment};
use std::collections::HashMap;
use std::error::Error;
use std::io::{self, BufRead, BufReader, BufWriter, Write};

const WORD: usize = 15;
const LEAST: u32 = 6;
const TIMES: u32 = 3;
const CHUNK: usize = 1 << 20;

/// Calls `f` with every word of the sequence that holds only A, C, G and T.
fn words(bases: &[u8], mut f: impl FnMut(usize)) {
    let (mut word, mut long) = (0usize, 0);
    for b in bases {
        let code = match b {
            b'A' => 0,
            b'C' => 1,
            b'G' => 2,
            b'T' => 3,
            _ => {
                long = 0;
                continue;
            }
        };
        word = (word << 2 | code) & ((1 << (2 * WORD)) - 1);
        long += 1;
        if long >= WORD {
            f(word);
        }
    }
}

struct Reference {
    group: usize,
    genus: u64,
    sure: bool,
    bases: String,
}

/// The groups' names, and for each word the group it speaks for, counted from 1, or 0.
fn learn(input: impl BufRead) -> Result<(Vec<String>, Vec<u8>), Box<dyn Error>> {
    let (mut groups, mut genera, mut references) = (Vec::<String>::new(), HashMap::<(usize, String), u64>::new(), Vec::new());
    for line in input.lines() {
        let line = line?;
        let parts: Vec<&str> = line.split('\t').collect();
        let [name, genus, sure, bases] = parts[..] else { return Err("expected group, genus, sure or nothing, bases".into()) };
        let group = groups.iter().position(|x| x == name).unwrap_or_else(|| {
            groups.push(name.into());
            groups.len() - 1
        });
        let next = genera.len() as u64;
        let genus = *genera.entry((group, genus.into())).or_insert(next);
        references.push(Reference { group, genus, sure: sure == "sure", bases: bases.into() });
    }
    // In alphabetical order, so that a number means the same in every run with these groups.
    let mut order: Vec<usize> = (0..groups.len()).collect();
    order.sort_by_key(|g| &groups[*g]);
    for r in &mut references {
        r.group = order.iter().position(|g| *g == r.group).expect("every group is in the order");
    }
    groups.sort();
    if groups.len() > 255 || genera.len() >= 1 << 26 {
        return Err("too many groups or genera".into());
    }
    // The group of the sure references with a word. Where they differ, the last one stands, which is rare.
    let mut speaks = vec![0u8; 1 << (2 * WORD)];
    for r in references.iter().filter(|r| r.sure) {
        words(r.bases.as_bytes(), |w| speaks[w] = r.group as u8 + 1);
    }
    let (mut seen, mut left_out) = (Vec::<u64>::new(), vec![0; groups.len()]);
    for r in &references {
        let (mut all, mut others) = (0, 0);
        words(r.bases.as_bytes(), |w| {
            all += 1;
            others += (speaks[w] != 0 && speaks[w] != r.group as u8 + 1) as usize;
        });
        if !r.sure && others * 2 >= all {
            left_out[r.group] += 1;
        } else {
            words(r.bases.as_bytes(), |w| seen.push((w as u64) << 34 | (r.group as u64) << 26 | r.genus));
        }
    }
    eprintln!("references left out, because they hold the DNA of another group: {:?}", groups.iter().zip(&left_out).collect::<Vec<_>>());
    seen.sort_unstable();
    seen.dedup();
    speaks.fill(0);
    for same in seen.chunk_by(|a, b| a >> 34 == b >> 34) {
        for of in same.chunk_by(|a, b| a >> 26 == b >> 26) {
            if of.len() * 5 >= same.len() * 4 {
                speaks[(of[0] >> 34) as usize] = (of[0] >> 26 & 255) as u8 + 1;
            }
        }
    }
    Ok((groups, speaks))
}

/// The group of a sequence, counted from 1, or 0, and the words for it and for the group after it.
fn group_of(bases: &[u8], speaks: &[u8], votes: &mut [u32]) -> (usize, u32, u32) {
    votes.fill(0);
    words(bases, |w| votes[speaks[w] as usize] += 1);
    let (mut best, mut most, mut second) = (0, 0, 0);
    for (g, n) in votes.iter().enumerate().skip(1) {
        if *n > most {
            (best, second, most) = (g, most, *n);
        } else {
            second = second.max(*n);
        }
    }
    (if most >= LEAST && most >= TIMES * second { best } else { 0 }, most, second)
}

fn of(lines: &[String], groups: &[String], speaks: &[u8]) -> Result<String, String> {
    let (mut out, mut votes) = (String::new(), vec![0u32; groups.len() + 1]);
    for line in lines {
        let (key, bases) = line.split_once('\t').ok_or("expected key, bases")?;
        let (g, most, second) = group_of(bases.as_bytes(), speaks, &mut votes);
        out += &format!("{key}\t{}\t{most}\t{second}\n", if g == 0 { "" } else { &groups[g - 1] });
    }
    Ok(out)
}

/// A byte for each sequence of a segment.
fn of_segment(path: &str, groups: usize, speaks: &[u8]) -> Result<Vec<u8>, Box<dyn Error>> {
    let segment = Segment::open(std::fs::read(path)?)?;
    let mut out = vec![0u8; segment.len];
    let size = segment.len.div_ceil(std::thread::available_parallelism()?.get()).max(1);
    std::thread::scope(|scope| {
        for (i, part) in out.chunks_mut(size).enumerate() {
            let segment = &segment;
            scope.spawn(move || {
                let (mut masks, mut votes) = (Vec::new(), vec![0u32; groups + 1]);
                for (k, place) in part.iter_mut().enumerate() {
                    let id = i * size + k;
                    segment.read(segment.class_of(id), id, &mut masks);
                    *place = group_of(dna::to_string(&masks).as_bytes(), speaks, &mut votes).0 as u8;
                }
            });
        }
    });
    Ok(out)
}

fn main() -> Result<(), Box<dyn Error>> {
    let args: Vec<String> = std::env::args().skip(1).collect();
    let (path, files) = args.split_first().ok_or("group REFERENCES [SEGMENT OUT ...]")?;
    if files.len() % 2 != 0 {
        return Err("give each SEGMENT an OUT".into());
    }
    let (groups, speaks) = learn(BufReader::new(std::fs::File::open(path)?))?;
    if !files.is_empty() {
        for pair in files.chunks(2) {
            std::fs::write(&pair[1], of_segment(&pair[0], groups.len(), &speaks)?)?;
        }
        println!("{}", groups.join("\n"));
        return Ok(());
    }
    let cores = std::thread::available_parallelism()?.get();
    let (mut lines, mut out) = (io::stdin().lock().lines(), BufWriter::new(io::stdout().lock()));
    loop {
        let some: Vec<String> = lines.by_ref().take(CHUNK).collect::<Result<_, _>>()?;
        if some.is_empty() {
            break;
        }
        let parts: Vec<Result<String, String>> = std::thread::scope(|scope| {
            let running: Vec<_> = some.chunks(some.len().div_ceil(cores)).map(|part| scope.spawn(|| of(part, &groups, &speaks))).collect();
            running.into_iter().map(|t| t.join().expect("a thread failed")).collect()
        });
        for part in parts {
            out.write_all(part?.as_bytes())?;
        }
    }
    out.flush()?;
    Ok(())
}
