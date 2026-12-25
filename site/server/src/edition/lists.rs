//! Each study's repeated sequences in columns, one file for each fact, so that a study page can filter, sort and turn the pages of a list of
//! millions. A question reads only the columns it needs, for the one study. The search files need most of the server's memory, so of these files only
//! what the latest questions read stays there (`MOST_KEPT`).
//!
//! `studied/` of an edition holds, for the rows of the table `studied` in its order:
//!
//! ```text
//! reads.u32  number.u32  region.u8  here.u16           reads and samples in the study, and which sequence it is
//! samples.u32  studies.u16                              how widespread it is
//! flags.u8                                              the constants below
//! name.u32  alike.u8                                    its closest names (1 is the first of names.json, 0 none), and how alike: tenths of a percent over 90
//! names.json                                            [[source, [name, ...]], ...], names that are equally close, in the order of the alphabet
//! index.json                                            where each study's rows start, and the checksum of the datamine.sqlite they were made from
//! ```
//!
//! site/edition/study_lists.py makes the names and calls `write`.

use super::{Edition, Failure, Refusal, StudyRow, REGIONS};
use its_search::segment::MAX_SEQUENCES;
use memmap2::{Mmap, UncheckedAdvice};
use serde_json::{json, Value};
use std::collections::{HashMap, HashSet};
use std::fs::File;
use std::io::{BufReader, BufWriter, Read, Write};
use std::os::fd::AsRawFd;
use std::path::Path;
use std::sync::Mutex;

const LIKELY_ERROR: u8 = 1;
const IN_NEGATIVE: u8 = 2;
const IN_MOCK: u8 = 4;
const IN_OWN_NEGATIVE: u8 = 8;
const IN_OWN_POSITIVE: u8 = 16;

/// At least this alike, in tenths of a percent, a sequence is named by its closest reference (Stephen, 2026-12-24).
pub const SPECIES: u16 = 992;
const LOWEST: u16 = 900;
/// Where a name comes from. The last kind is a nearest relative that is too far for a species name.
pub const SOURCES: [&str; 4] = ["mycomap", "genbank", "unite", "nearest"];
const COLUMNS: [(&str, usize); 9] = [("reads.u32", 4), ("number.u32", 4), ("region.u8", 1), ("here.u16", 2), ("samples.u32", 4), ("studies.u16", 2), ("flags.u8", 1), ("name.u32", 4), ("alike.u8", 1)];
/// The places of the columns in that list.
const READS: usize = 0;
const NUMBER: usize = 1;
const REGION: usize = 2;
const HERE: usize = 3;
const SAMPLES: usize = 4;
const STUDIES: usize = 5;
const FLAGS: usize = 6;
const NAME: usize = 7;
const ALIKE: usize = 8;
/// A record of the file of names: the first half of a sequence's ID, its region, how alike in tenths of a percent, and its place in names.json from 1.
const NAMED: usize = 23;

/// Memory is given back in pieces of this size, which no page of a common system goes over.
const PAGE: usize = 1 << 16;
/// How many bytes of the columns may stay in memory. Without a limit, visitors who opened every study pushed out a third of the search files on a server
/// of 32 GB. The largest study has 0.2 GB.
const MOST_KEPT: usize = 1 << 30;

struct Group {
    source: usize,
    names: Vec<String>,
    /// The names in small letters, for looking up.
    plain: Vec<String>,
}

pub struct Lists {
    columns: Vec<(Mmap, File)>,
    /// The studies whose rows may be in memory, the one that was asked about last at the end.
    kept: Mutex<Vec<(usize, usize)>>,
    /// By the number of the study's first sample: its first row and how many it has.
    studies: HashMap<usize, (usize, usize)>,
    groups: Vec<Group>,
}

#[derive(Clone, Copy, PartialEq)]
pub enum Order { Reads, Here, Samples, Studies, Name }

/// What to list of a study.
pub struct Wanted {
    pub region: Option<usize>,
    pub hide_errors: bool,
    /// Leave out what any negative control, this study's own negative controls, or any mock community held.
    pub hide: [bool; 3],
    pub min_here: u64,
    pub min_reads: u64,
    pub min_samples: u64,
    pub min_studies: u64,
    /// Words of a name. Each has to begin a word of one name.
    pub name: Option<String>,
    /// One of SOURCES, "species" (any but the last) or "none".
    pub named: Option<String>,
    /// Least identity to the closest reference, in tenths of a percent.
    pub alike: Option<u16>,
    /// Only these sequences: region and number.
    pub only: Option<HashSet<(usize, usize)>>,
    pub order: Order,
    pub upwards: bool,
}

impl Wanted {
    pub fn everything() -> Wanted {
        Wanted { region: None, hide_errors: false, hide: [false; 3], min_here: 0, min_reads: 0, min_samples: 0, min_studies: 0, name: None, named: None, alike: None, only: None, order: Order::Reads, upwards: false }
    }

    /// Whether only an edition with columns can answer.
    pub fn needs_columns(&self) -> bool {
        self.hide.contains(&true) || self.min_here + self.min_reads + self.min_samples + self.min_studies > 0 || self.name.is_some() || self.named.is_some()
            || self.alike.is_some() || self.only.is_some() || self.order != Order::Reads || self.upwards
    }
}

pub fn words(text: &str) -> Vec<String> {
    text.to_lowercase().split_whitespace().map(str::to_owned).collect()
}

/// Whether every word begins some word of the name, so that "psath cand" finds Psathyrella candolleana.
pub(super) fn fits(plain: &str, wanted: &[String]) -> bool {
    wanted.iter().all(|w| plain.split(' ').any(|p| p.starts_with(w.as_str())))
}

impl Lists {
    /// `sqlite` is the checksum of the edition's datamine.sqlite: numbers of another one would name other sequences.
    pub fn open(folder: &Path, sqlite: &str) -> Result<Lists, Failure> {
        let index: Value = serde_json::from_slice(&std::fs::read(folder.join("index.json"))?)?;
        if index["format"] != 1 || index["of"] != sqlite {
            return Err("it was made from another edition".into());
        }
        let rows = index["rows"].as_u64().ok_or("it doesn't say how many rows it has")? as usize;
        let columns = COLUMNS.iter().map(|(name, size)| {
            // SAFETY: the files of an edition never change.
            let file = File::open(folder.join(name))?;
            let map = unsafe { Mmap::map(&file)? };
            if map.len() == rows * size { Ok((map, file)) } else { Err(format!("{name} has {} bytes, not {}", map.len(), rows * size).into()) }
        }).collect::<Result<Vec<_>, Failure>>()?;
        let studies = index["studies"].as_object().ok_or("it lists no studies")?.iter().map(|(first, at)| {
            let (start, len) = (at[0].as_u64().ok_or("no start")? as usize, at[1].as_u64().ok_or("no length")? as usize);
            if start + len > rows { return Err("a study goes past the end".into()); }
            Ok((first.parse()?, (start, len)))
        }).collect::<Result<_, Failure>>()?;
        let names: Vec<(String, Vec<String>)> = serde_json::from_slice::<Value>(&std::fs::read(folder.join("names.json"))?)?.as_array().ok_or("names.json is not a list")?.iter()
            .map(|g| Ok((g[0].as_str().ok_or("no source")?.to_owned(), g[1].as_array().ok_or("no names")?.iter().filter_map(|n| n.as_str().map(str::to_owned)).collect()))).collect::<Result<_, Failure>>()?;
        let groups = names.into_iter().map(|(source, names)| {
            let source = SOURCES.iter().position(|s| *s == source).ok_or_else(|| format!("{source} is no source of names"))?;
            Ok(Group { source, plain: names.iter().map(|n| n.to_lowercase()).collect(), names })
        }).collect::<Result<_, Failure>>()?;
        Ok(Lists { columns, kept: Mutex::default(), studies, groups })
    }

    pub fn has_names(&self) -> bool {
        !self.groups.is_empty()
    }

    fn u8s(&self, column: usize, (start, len): (usize, usize)) -> &[u8] {
        &self.columns[column].0[start..start + len]
    }
    fn u16s(&self, column: usize, (start, len): (usize, usize)) -> impl Fn(usize) -> u64 + '_ {
        let bytes = &self.columns[column].0[2 * start..2 * (start + len)];
        move |i| u64::from(u16::from_le_bytes([bytes[2 * i], bytes[2 * i + 1]]))
    }
    fn u32s(&self, column: usize, (start, len): (usize, usize)) -> impl Fn(usize) -> u64 + '_ {
        let bytes = &self.columns[column].0[4 * start..4 * (start + len)];
        move |i| u64::from(u32::from_le_bytes(bytes[4 * i..4 * i + 4].try_into().expect("four bytes")))
    }

    /// Notes that a question read this study's rows, and gives back the memory of the studies that were asked about longest ago, down to `most` bytes.
    /// Another question may be reading those: it gets them from the disk again.
    fn keep(&self, at: (usize, usize), most: usize) {
        let row: usize = COLUMNS.iter().map(|c| c.1).sum();
        let gone: Vec<_> = {
            let mut kept = self.kept.lock().unwrap_or_else(|e| e.into_inner());
            kept.retain(|k| *k != at);
            kept.push(at);
            let mut bytes: usize = kept.iter().map(|k| k.1 * row).sum();
            let over = kept.iter().take_while(|k| { let more = bytes > most; bytes -= if more { k.1 * row } else { 0 }; more }).count();
            kept.drain(..over).collect()
        };
        for (start, len) in gone {
            for ((map, file), (_, size)) in self.columns.iter().zip(COLUMNS) {
                // Whole pages, with those at the ends, which a neighbour shares.
                let from = start * size / PAGE * PAGE;
                let to = ((start + len) * size).next_multiple_of(PAGE).min(map.len());
                if from < to {
                    // SAFETY: the map is of a file and nobody writes to it, so the same bytes come back when they are read again.
                    let _ = unsafe { map.unchecked_advise_range(UncheckedAdvice::DontNeed, from, to - from) };
                    // SAFETY: the file is open. This is a hint, and changes nothing in it.
                    unsafe { libc::posix_fadvise(file.as_raw_fd(), from as libc::off_t, (to - from) as libc::off_t, libc::POSIX_FADV_DONTNEED) };
                }
            }
        }
    }

    /// Which groups of names a question lets through, by their place from 1. None: any, and sequences without a name too.
    fn groups_of(&self, wanted: &Wanted) -> Option<Vec<bool>> {
        if wanted.name.is_none() && wanted.named.is_none() {
            return None;
        }
        let asked = words(wanted.name.as_deref().unwrap_or(""));
        let named = wanted.named.as_deref();
        let mut let_in = vec![named == Some("none") && asked.is_empty()];
        let_in.extend(self.groups.iter().map(|g| {
            let source = match named {
                None => true,
                Some("species") => SOURCES[g.source] != "nearest",
                // A nearest relative that is too far is no name of the sequence's own.
                Some("none") => SOURCES[g.source] == "nearest" && asked.is_empty(),
                Some(s) => SOURCES[g.source] == s,
            };
            source && (asked.is_empty() || g.plain.iter().any(|p| fits(p, &asked)))
        }));
        Some(let_in)
    }

    /// The rows of a study that fit, how many there are, and those of one page in the order that was asked for.
    fn pick(&self, at: (usize, usize), wanted: &Wanted, offset: usize, limit: usize) -> (usize, Vec<usize>) {
        let (regions, flags, alikes) = (self.u8s(REGION, at), self.u8s(FLAGS, at), self.u8s(ALIKE, at));
        let (reads, numbers, here, samples, studies, names) = (self.u32s(READS, at), self.u32s(NUMBER, at), self.u16s(HERE, at), self.u32s(SAMPLES, at), self.u16s(STUDIES, at), self.u32s(NAME, at));
        let groups = self.groups_of(wanted);
        let mut bad = if wanted.hide_errors { LIKELY_ERROR } else { 0 };
        for (hide, flag) in wanted.hide.iter().zip([IN_NEGATIVE, IN_OWN_NEGATIVE, IN_MOCK]) {
            bad |= if *hide { flag } else { 0 };
        }
        let least = wanted.alike.map(|a| (a - LOWEST) as u8);
        // The cheap and common tests come first. Columns that nobody asked about are never read.
        let fits = |i: usize| {
            wanted.region.is_none_or(|r| usize::from(regions[i]) == r)
                && (bad == 0 || flags[i] & bad == 0)
                && least.is_none_or(|a| alikes[i] >= a)
                && groups.as_ref().is_none_or(|g| g[names(i) as usize])
                && (wanted.min_reads == 0 || reads(i) >= wanted.min_reads)
                && (wanted.min_here == 0 || here(i) >= wanted.min_here)
                && (wanted.min_studies == 0 || studies(i) >= wanted.min_studies)
                && (wanted.min_samples == 0 || samples(i) >= wanted.min_samples)
                && wanted.only.as_ref().is_none_or(|o| o.contains(&(usize::from(regions[i]), numbers(i) as usize)))
        };
        // The rows lie in the order of their reads, the most first.
        if wanted.order == Order::Reads && !wanted.upwards {
            let (mut total, mut page) = (0, Vec::with_capacity(limit));
            for i in (0..at.1).filter(|i| fits(*i)) {
                if total >= offset && page.len() < limit {
                    page.push(i);
                }
                total += 1;
            }
            return (total, page);
        }
        // Smallest key first. Of equal ones the row with more reads comes first; a sequence without a name always comes last.
        let turned = |v: u64| if wanted.upwards { v } else { u64::from(u32::MAX) - v };
        let key = |i: usize| turned(match wanted.order {
            Order::Reads => reads(i),
            Order::Here => here(i),
            Order::Samples => samples(i),
            Order::Studies => studies(i),
            Order::Name => match names(i) {
                0 => return u64::from(u32::MAX),
                n => n,
            },
        });
        let mut all: Vec<(u32, u32)> = (0..at.1).filter(|i| fits(*i)).map(|i| (key(i) as u32, i as u32)).collect();
        let total = all.len();
        if offset >= total || limit == 0 {
            return (total, Vec::new());
        }
        let end = (offset + limit).min(total);
        if end < total {
            all.select_nth_unstable(end - 1);
        }
        all.truncate(end);
        if offset > 0 {
            all.select_nth_unstable(offset);
        }
        all[offset..].sort_unstable();
        (total, all[offset..].iter().map(|x| x.1 as usize).collect())
    }

    /// The names in a study that begin like this, those of the most sequences first, how many there are, and genera among them.
    fn names(&self, at: (usize, usize), asked: &str, limit: usize) -> (usize, Vec<Value>) {
        let asked = words(asked);
        let name = self.u32s(NAME, at);
        let mut counts = vec![0u32; self.groups.len() + 1];
        (0..at.1).for_each(|i| counts[name(i) as usize] += 1);
        let mut found: HashMap<&str, u32> = HashMap::new();
        let mut genera: HashMap<&str, u32> = HashMap::new();
        for (g, n) in self.groups.iter().zip(&counts[1..]).filter(|(g, n)| **n > 0 && SOURCES[g.source] != "nearest") {
            for (name, _) in g.names.iter().zip(&g.plain).filter(|(_, p)| fits(p, &asked)) {
                *found.entry(name).or_default() += n;
            }
            if let [one] = &asked[..] {
                // A sequence that fits several names of a genus is one of that genus's.
                let of: HashSet<&str> = g.names.iter().zip(&g.plain).filter(|(_, p)| p.starts_with(one.as_str())).filter_map(|(n, _)| n.split(' ').next()).collect();
                of.into_iter().for_each(|x| *genera.entry(x).or_default() += n);
            }
        }
        let sorted = |m: HashMap<&str, u32>| {
            let mut all: Vec<(String, u32)> = m.into_iter().map(|(n, c)| (n.to_owned(), c)).collect();
            all.sort_by(|a, b| b.1.cmp(&a.1).then_with(|| a.0.cmp(&b.0)));
            all
        };
        let (found, genera) = (sorted(found), sorted(genera));
        let total = found.len();
        (total, genera.into_iter().take(3).map(|(n, c)| json!({"name": n, "rank": "genus", "sequences": c}))
            .chain(found.into_iter().take(limit).map(|(n, c)| json!({"name": n, "rank": "species", "sequences": c}))).collect())
    }
}

impl Edition {
    pub fn has_lists(&self) -> bool {
        self.lists.is_some()
    }

    /// The number of a study's first sample, which is what the lists know it by.
    fn first_sample(&self, study: &str) -> Option<usize> {
        self.sampled.iter().position(|s| self.studied[s.study] == study)
    }

    /// Some of the sequences found in a study that fit, and how many there are in all. Only for an edition with columns.
    pub fn listed_in_study(&self, study: &str, wanted: &Wanted, offset: usize, limit: usize) -> Result<(usize, Vec<Value>), Refusal> {
        let lists = self.lists.as_ref().ok_or_else(|| Refusal::Bad("this edition can only be filtered by region and likely errors".into()))?;
        if !lists.has_names() && (wanted.name.is_some() || wanted.named.is_some() || wanted.alike.is_some()) {
            return Err(Refusal::Bad("this edition does not say what its sequences are closest to".into()));
        }
        let Some(at) = self.first_sample(study).and_then(|first| lists.studies.get(&first)).copied() else { return Ok((0, Vec::new())) };
        let (total, rows) = lists.pick(at, wanted, offset, limit);
        let (reads, number, here, name) = (lists.u32s(READS, at), lists.u32s(NUMBER, at), lists.u16s(HERE, at), lists.u32s(NAME, at));
        let (regions, alike) = (lists.u8s(REGION, at), lists.u8s(ALIKE, at));
        let rows = rows.into_iter().map(|i| {
            let row: StudyRow = (usize::from(regions[i]), number(i) as usize, here(i) as i64, reads(i) as i64);
            let mut row = self.found_row(row)?;
            if lists.has_names() {
                let group = (name(i) as usize).checked_sub(1).map(|g| &lists.groups[g]);
                row["closest_names"] = group.map_or(Value::Null, |g| json!(g.names));
                row["closest_identity"] = group.map_or(Value::Null, |_| json!(f64::from(u16::from(alike[i]) + LOWEST) / 10.0));
                row["closest_source"] = group.map_or(Value::Null, |g| SOURCES[g.source].into());
            }
            Ok(row)
        }).collect::<Result<_, Refusal>>();
        lists.keep(at, MOST_KEPT);
        Ok((total, rows?))
    }

    /// The species names among a study's sequences, for the search box of its page.
    pub fn names_in_study(&self, study: &str, asked: &str, limit: usize) -> Result<(usize, Vec<Value>), Refusal> {
        let lists = self.lists.as_ref().filter(|l| l.has_names()).ok_or_else(|| Refusal::Bad("this edition does not say what its sequences are closest to".into()))?;
        let at = self.first_sample(study).and_then(|first| lists.studies.get(&first)).copied();
        Ok(at.map_or((0, Vec::new()), |at| {
            let found = lists.names(at, asked, limit);
            lists.keep(at, MOST_KEPT);
            found
        }))
    }

    /// The public sequences whose ID begins like this.
    pub fn numbers_of(&self, id: &str) -> Result<HashSet<(usize, usize)>, Refusal> {
        let ends = ["0", "f"].map(|end| super::unhex(&format!("{id}{}", end.repeat(64 - id.len()))));
        Ok(self.with(|db| db.prepare_cached("select region - 1, number from sequence where id between ? and ? and collection = 1")?
            .query_map([&ends[0], &ends[1]], |r| Ok((r.get(0)?, r.get(1)?)))?.collect())?)
    }

    /// Writes the columns of this edition into `out`. `names` is the folder that site/edition/study_lists.py made: names.json, and named.bin in the
    /// order of the IDs. Prints what it did.
    pub fn write_lists(&self, names: Option<&Path>, out: &Path) -> Result<(), Failure> {
        if !self.by_study {
            return Err("the edition has no table of each study's sequences".into());
        }
        std::fs::create_dir(out)?;
        // The facts of each sequence, in memory by region, segment and place in the segment.
        let lengths = self.samples.each_ref().map(|parts| parts.0.iter().map(|p| p.len).collect::<Vec<_>>());
        let starts = lengths.each_ref().map(|l| l.iter().scan(0, |sum, n| { let start = *sum; *sum += n; Some(start) }).collect::<Vec<usize>>());
        let place = |region: usize, number: usize| -> Result<usize, Failure> {
            let (part, at) = (number / MAX_SEQUENCES, number % MAX_SEQUENCES);
            if lengths[region].get(part).is_none_or(|n| at >= *n) {
                return Err(format!("{} has no sequence {number}", REGIONS[region]).into());
            }
            Ok(starts[region][part] + at)
        };
        #[derive(Clone, Copy, Default)]
        struct Facts { samples: u32, name: u32, studies: u16, flags: u8, alike: u8 }
        let mut facts = lengths.each_ref().map(|l| vec![Facts::default(); l.iter().sum()]);
        let db = rusqlite::Connection::open_with_flags(format!("file:{}?immutable=1", self.folder.join("datamine.sqlite").display()), rusqlite::OpenFlags::SQLITE_OPEN_READ_ONLY | rusqlite::OpenFlags::SQLITE_OPEN_URI)?;
        let mut all = db.prepare("select region - 1, number, samples, studies, negatives, mocks from summary")?;
        let mut rows = all.query([])?;
        while let Some(r) = rows.next()? {
            let region: usize = r.get(0)?;
            let f = &mut facts[region][place(region, r.get(1)?)?];
            (f.samples, f.studies) = (r.get(2)?, r.get(3)?);
            f.flags = if r.get::<_, i64>(4)? > 0 { IN_NEGATIVE } else { 0 } | if r.get::<_, i64>(5)? > 0 { IN_MOCK } else { 0 };
        }
        let mut wanted = 0u64;
        let mut met = 0u64;
        if let Some(names) = names {
            std::fs::copy(names.join("names.json"), out.join("names.json"))?;
            let mut file = BufReader::with_capacity(1 << 20, File::open(names.join("named.bin"))?);
            let mut record = [0u8; NAMED];
            let mut next = |record: &mut [u8; NAMED]| -> Result<bool, Failure> {
                match file.read_exact(record) {
                    Ok(()) => { wanted += 1; Ok(true) }
                    Err(e) if e.kind() == std::io::ErrorKind::UnexpectedEof => Ok(false),
                    Err(e) => Err(e.into()),
                }
            };
            // Both lists are in the order of the IDs, then of the regions.
            let mut more = next(&mut record)?;
            let mut all = db.prepare("select id, region, number from sequence where collection = 1 and open_ends = 0 order by id, region")?;
            let mut rows = all.query([])?;
            while let (true, Some(r)) = (more, rows.next()?) {
                let region: u8 = r.get(1)?;
                let id = r.get_ref(0)?.as_blob()?;
                let here = [&id[..16], &[region]].concat();
                while more && record[..17] < here[..] {
                    more = next(&mut record)?;
                }
                if more && record[..17] == here[..] {
                    let region = usize::from(region) - 1;
                    let at = place(region, r.get(2)?)?;
                    let alike = u16::from_le_bytes([record[17], record[18]]);
                    facts[region][at].name = u32::from_le_bytes(record[19..23].try_into()?);
                    facts[region][at].alike = alike.checked_sub(LOWEST).filter(|a| *a <= 100).ok_or("a name is less than 90% or more than 100% alike")? as u8;
                    met += 1;
                }
            }
            while more {
                more = next(&mut record)?;
            }
        } else {
            std::fs::write(out.join("names.json"), "[]")?;
        }
        // What each study's own controls held, which the pages know by ID.
        let mut own: HashMap<usize, HashMap<(usize, usize), u8>> = HashMap::new();
        for (study, about) in self.controls.as_object().into_iter().flatten() {
            let Some(first) = self.first_sample(study) else { continue };
            let held = own.entry(first).or_default();
            for (id, counts) in about["sequences"].as_object().into_iter().flatten() {
                let flags = if counts[1].as_i64() > Some(0) { IN_OWN_NEGATIVE } else { 0 } | if counts[3].as_i64() > Some(0) { IN_OWN_POSITIVE } else { 0 };
                for at in self.numbers_of(id).map_err(|e| format!("{e:?}"))? {
                    held.insert(at, flags);
                }
            }
        }
        let mut files = COLUMNS.iter().map(|(name, _)| Ok(BufWriter::with_capacity(1 << 20, File::create(out.join(name))?))).collect::<Result<Vec<_>, Failure>>()?;
        let mut studies: Vec<(usize, usize, usize)> = Vec::new();
        let mut written = 0;
        let mut all = db.prepare("select study, reads, region - 1, number, samples, likely_error from studied order by study, reads desc, region, number")?;
        let mut rows = all.query([])?;
        while let Some(r) = rows.next()? {
            let (study, region, number): (usize, usize, usize) = (r.get(0)?, r.get(2)?, r.get(3)?);
            if studies.last().is_none_or(|s| s.0 != study) {
                studies.push((study, written, 0));
            }
            studies.last_mut().expect("one was just added").2 += 1;
            let f = facts[region][place(region, number)?];
            let flags = f.flags | if r.get::<_, Option<i64>>(5)? == Some(1) { LIKELY_ERROR } else { 0 } | own.get(&study).and_then(|o| o.get(&(region, number))).copied().unwrap_or(0);
            files[READS].write_all(&r.get::<_, u32>(1)?.to_le_bytes())?;
            files[NUMBER].write_all(&u32::try_from(number)?.to_le_bytes())?;
            files[REGION].write_all(&[region as u8])?;
            files[HERE].write_all(&r.get::<_, u16>(4)?.to_le_bytes())?;
            files[SAMPLES].write_all(&f.samples.to_le_bytes())?;
            files[STUDIES].write_all(&f.studies.to_le_bytes())?;
            files[FLAGS].write_all(&[flags])?;
            files[NAME].write_all(&f.name.to_le_bytes())?;
            files[ALIKE].write_all(&[f.alike])?;
            written += 1;
        }
        for f in &mut files {
            f.flush()?;
        }
        let studies: serde_json::Map<String, Value> = studies.into_iter().map(|(study, start, len)| (study.to_string(), json!([start, len]))).collect();
        std::fs::write(out.join("index.json"), json!({"format": 1, "of": self.manifest["files"]["datamine.sqlite"]["sha256"], "rows": written, "studies": studies}).to_string())?;
        println!("{written} rows of {} studies; {met} of {wanted} names are of sequences in the edition", studies.len());
        Ok(())
    }
}

/// An identity such as "99.2", in tenths of a percent.
pub fn tenths(text: &str) -> Option<u16> {
    let n = (text.trim().trim_end_matches('%').parse::<f64>().ok()? * 10.0).round();
    (f64::from(LOWEST)..=1000.0).contains(&n).then_some(n as u16)
}


#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_studies_asked_about_longest_ago_give_back_their_memory_and_read_the_same_later() {
        let folder = std::env::temp_dir().join(format!("datamine-lists-{}", std::process::id()));
        std::fs::create_dir_all(&folder).unwrap();
        let rows = 60_000;
        let columns = COLUMNS.iter().map(|(name, size)| {
            std::fs::write(folder.join(name), (0..rows * size).map(|i| (i % 251) as u8).collect::<Vec<_>>()).unwrap();
            let file = File::open(folder.join(name)).unwrap();
            (unsafe { Mmap::map(&file) }.unwrap(), file)
        }).collect();
        let lists = Lists { columns, kept: Mutex::default(), studies: HashMap::new(), groups: Vec::new() };
        let (a, b, c) = ((0, 20_000), (20_000, 20_000), (40_000, 20_000));
        let read = |at| (0..20_000).map(lists.u32s(SAMPLES, at)).collect::<Vec<_>>();
        let before = [a, b, c].map(read);
        let two = 2 * 20_000 * COLUMNS.iter().map(|c| c.1).sum::<usize>();
        for at in [a, b, a, c] {
            lists.keep(at, two);
        }
        assert_eq!(*lists.kept.lock().unwrap(), [a, c], "b was asked about longest ago");
        lists.keep(b, 0);
        assert!(lists.kept.lock().unwrap().is_empty());
        assert_eq!([a, b, c].map(read), before);
        std::fs::remove_dir_all(folder).unwrap();
    }
}
