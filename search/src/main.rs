//! Command line: cut sequences into ITS pieces, build segments, search them.

use its_search::windows::Windows;
use its_search::align::Op;
use its_search::cut::{Edge, Flanks};
use its_search::{segment, shelves};
use its_search::{adjusted, align, dna, search};
use std::io::{self, BufRead, BufWriter, Read, Write};
use std::path::Path;

const HELP: &str = "\
its-search cut FLANKS < sequences.tsv > pieces.tsv
    Input: key, sequence. Output: key, status, region, left edge, right edge, bases.
its-search build SEGMENT [--no-index] < pieces.tsv > numbers.tsv
    Input: key, open ends (0 none, 1 left, 2 right, 3 both), bases. Output: key, number of the sequence in the segment.
its-search pack SEGMENT OUT
    Rewrites a file made before the index was packed. The sequences keep their numbers, so nothing else in an edition changes. Every entry is read back and compared.
its-search list SEGMENT > sequences.tsv
    Output: number, open ends, bases, for every sequence of the segment.
its-search split SEGMENT NAMES OUT < shelves
    Splits a file over shelves, such as main,errors. Input: a byte for each sequence in the file's own order, 0 for the first name, 1 for the next.
    Writes OUT.NAME.seg and OUT.NAME.places for each. The sequences keep their numbers; src/shelves.rs says how.
its-search find SEGMENT PERCENT [OPEN] < sequences.tsv
    Input: key, bases already cut to one region. Output: key, number, edits, ambiguous matches, overlap, open ends, bases.
its-search adjusted < pairs.tsv
    Input: key, two sequences. Output: key, differences and scored places by adjusted identity, and both sequences lined up.";

type Failure = Box<dyn std::error::Error>;

fn main() -> Result<(), Failure> {
    let args: Vec<String> = std::env::args().skip(1).collect();
    let arg = |i: usize| args.get(i).map(String::as_str).ok_or(HELP);
    let rows = io::stdin().lock().lines();
    let mut out = BufWriter::new(io::stdout().lock());
    match args.first().map(String::as_str) {
        Some("cut") => {
            // A list of ITS boundaries, or one of 18S and 28S windows.
            let list = std::fs::read_to_string(arg(1)?)?;
            let (flanks, windows) = if list.contains("\n18S_") { (None, Some(Windows::parse(&list)?)) } else { (Some(Flanks::parse(&list)?), None) };
            for row in rows {
                let row = row?;
                let (key, bases) = row.split_once('\t').ok_or("expected key, sequence")?;
                let s = parse(key, bases)?;
                let placement = flanks.as_ref().map(|f| f.place(&s)).or_else(|| windows.as_ref().map(|w| w.place(&s))).expect("one of the two was read");
                let s = if placement.reversed { dna::reverse_complement(&s) } else { s };
                if placement.pieces.is_empty() {
                    writeln!(out, "{key}\t{}\t\t\t\t", placement.status)?;
                }
                for p in &placement.pieces {
                    writeln!(out, "{key}\t{}\t{}\t{}\t{}\t{}", placement.status, p.region, edge(p.left), edge(p.right), dna::to_string(&s[p.start..p.end]))?;
                }
            }
        }
        Some("build") => {
            let (mut keys, mut input) = (Vec::new(), Vec::new());
            for row in rows {
                let row = row?;
                let mut v = row.split('\t');
                let (Some(key), Some(open), Some(bases)) = (v.next(), v.next(), v.next()) else { return Err("expected key, open ends, bases".into()) };
                input.push((parse(key, bases)?, open.parse()?));
                keys.push(key.to_owned());
            }
            let (bytes, numbers) = segment::build(&input, args.get(2).is_none_or(|a| a != "--no-index"))?;
            segment::save(Path::new(arg(1)?), &bytes)?;
            for (key, number) in keys.iter().zip(numbers) {
                writeln!(out, "{key}\t{number}")?;
            }
        }
        Some("pack") => {
            // Read at once: `open_file` is for reading here and there, and would go through all of it 4 KB at a time.
            let old = segment::Segment::open(std::fs::read(arg(1)?)?)?;
            let bytes = old.repacked()?;
            let new = segment::Segment::open(&bytes[..])?;
            let end = old.seek(u64::MAX);
            if new.seek(u64::MAX) != end || !new.postings(0..end).eq(old.postings(0..end)) {
                return Err("the packed index does not hold the same entries".into());
            }
            segment::save(Path::new(arg(2)?), &bytes)?;
        }
        Some("list") => {
            let segment = segment::Segment::open(std::fs::read(arg(1)?)?)?;
            let mut bases = Vec::new();
            for id in 0..segment.len {
                let class = segment.class_of(id);
                segment.read(class, id, &mut bases);
                writeln!(out, "{id}\t{}\t{}", class.open, dna::to_string(&bases))?;
            }
        }
        Some("split") => {
            // Read at once: `open_file` is for reading here and there, and would go through all of it 4 KB at a time.
            let whole = segment::Segment::open(std::fs::read(arg(1)?)?)?;
            let names: Vec<&str> = arg(2)?.split(',').collect();
            let (stem, mut shelf_of) = (arg(3)?, Vec::new());
            drop(rows); // it holds the input
            io::stdin().lock().read_to_end(&mut shelf_of)?;
            for (name, (bytes, places)) in names.iter().zip(shelves::split(&whole, &shelf_of, names.len())?) {
                let to = |kind: &str| std::path::PathBuf::from(format!("{stem}.{name}.{kind}"));
                segment::save(&to("seg"), &bytes)?;
                segment::save(&to("places"), &places.to_bytes())?;
                writeln!(out, "{name}\t{}", places.len)?;
            }
        }
        Some("find") => {
            let segment = segment::open_file(arg(1)?.as_ref())?;
            let limit = arg(2)?.parse::<f64>()? / 100.0;
            let open = args.get(3).map_or(Ok(0), |o| o.parse())?;
            for row in rows {
                let row = row?;
                let (key, bases) = row.split_once('\t').ok_or("expected key, bases")?;
                let mut t = Vec::new();
                for h in search::search(&segment, &parse(key, bases)?, open, limit).0 {
                    segment.read(segment.class_of(h.id), h.id, &mut t);
                    let a = &h.alignment;
                    let compatible = a.ops.iter().filter(|o| **o == Op::Compatible).count();
                    writeln!(out, "{key}\t{}\t{}\t{compatible}\t{}\t{}\t{}", h.id, a.edits, a.span(), h.open, dna::to_string(&t))?;
                }
            }
        }
        Some("adjusted") => {
            for row in rows {
                let row = row?;
                let v: Vec<&str> = row.split('\t').collect();
                let [key, q, t] = v[..] else { return Err("expected key, two sequences".into()) };
                let (q, t) = (parse(key, q)?, parse(key, t)?);
                let mut a = align::align(&q, 0, &t, 0, 0, q.len().max(t.len())).ok_or("nothing to line up")?;
                let score = adjusted::adjust(&q, &t, &mut a);
                let (mut i, mut j, mut lines) = (a.q_start, a.t_start, [String::new(), String::new()]);
                for o in &a.ops {
                    lines[0].push(if *o == Op::OnlyTarget { '-' } else { i += 1; dna::letter(q[i - 1]) as char });
                    lines[1].push(if *o == Op::OnlyQuery { '-' } else { j += 1; dna::letter(t[j - 1]) as char });
                }
                writeln!(out, "{key}\t{}\t{}\t{}\t{}", score.edits, score.scored, lines[0], lines[1])?;
            }
        }
        _ => return Err(HELP.into()),
    }
    Ok(())
}

fn parse(key: &str, bases: &str) -> Result<Vec<u8>, String> {
    dna::parse(bases.as_bytes()).map_err(|c| format!("{key}: '{c}' is not a base"))
}

fn edge(e: Edge) -> &'static str {
    match e {
        Edge::Closed => "closed",
        Edge::Open => "open",
        Edge::Missed => "missed",
    }
}

