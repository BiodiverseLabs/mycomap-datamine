//! One edition: a folder that site/edition/build.py made and that never changes. Every answer comes from it, and from the specimens that
//! changed on MycoMap.org since it was made (`News`).

use its_search::align::{align, Alignment, Op, Pattern, LEFT_OPEN, RIGHT_OPEN};
use its_search::cut::{Edge, Flanks, Piece, Placement};
use its_search::adjusted::Adjusted;
use its_search::adjusted::adjust;
use its_search::search::{in_parts, search_adjusted_parts, search_adjusted_shelves, search_parts, search_shelves, Close, Hit, Matches, OVERRUNS};
use its_search::shelves::{Part, Places, Shelves, Wanted, EVERY, MAIN, MOST_SHELVES};
use its_search::segment::{self, Parts, MAX_SEQUENCES};
use its_search::dna;
use its_search::windows::{Windows, WINDOWS};
use memmap2::Mmap;
use rusqlite::{params, Connection, OpenFlags, OptionalExtension};
use serde_json::{json, Map, Value};
use sha2::{Digest, Sha256};
use std::collections::{BTreeMap, HashMap, HashSet};
use std::os::unix::fs::MetadataExt;
use std::path::{Path, PathBuf};
use std::sync::{Arc, Mutex, OnceLock, RwLock};

pub mod distances;
pub mod institutions;
mod genbank;
mod linked;
mod reads;
pub mod lists;
pub mod neon;
pub mod narrow;
pub mod questions;
mod species_dna;
pub mod tree;
pub mod verified;
pub mod whole;

pub type Failure = Box<dyn std::error::Error + Send + Sync>;

/// Shortest and longest sequence a search takes, and the most sequences in one request.
pub const SHORTEST: usize = 50;
pub const LONGEST: usize = 5000;
pub const MOST_SEQUENCES: usize = 100;
/// The tables of datamine.sqlite that no daily update of the specimens changes.
const SAMPLE_TABLES: [&str; 5] = ["summary", "found", "studied", "sample", "study"];
/// Largest share of scored places that may differ in a search.
pub const WIDEST: f64 = 0.05;
/// Most matches listed for one region. The total is always given.
pub const MOST_LISTED: usize = 1000;
/// Most kinds of material named for one match, the most common first.
const MOST_MATERIALS: usize = 3;
/// Most samples a sequence's own answer describes. The rest are asked for.
const FIRST_SAMPLES: usize = 100;
/// What a sequence's page filters, maps and counts its samples by.
const SAMPLE_FIELDS: [&str; 11] = ["map", "state", "country", "collected_from", "collected_to", "material", "material_group", "habitat", "host", "host_common_name", "instrument"];

/// Most names listed as the closest ones, and how many are enough to stop looking farther away.
const MOST_NAMES: usize = 6;
const ENOUGH_NAMES: usize = 4;
/// Most voucher sequences kept when every one is compared.
const MOST_FAR: usize = 40;

const VOUCHERS: usize = 0;
const SAMPLES: usize = 1;
/// What MycoMap's curators set aside (site/edition/set_aside.py). It is in no table of the edition's but its own.
const SET_ASIDE: usize = 2;
/// What the raw reads of specimens hold (site/edition/specimen_reads.py), in tables of its own too.
const FROM_READS: usize = 3;
/// GenBank's records, and its bulk amplicon sets (site/edition/from_genbank.py), each in files of their own too.
const GENBANK: usize = 4;
const GENBANK_SETS: usize = 5;
/// Every region an edition can hold, as site/edition/regions.py numbers them from 1. The windows of 18S and 28S are only in editions made with them.
pub const REGIONS: [&str; 11] = ["ITS1", "ITS2", "18S_V2", "18S_V4", "18S_V5", "18S_V5S", "18S_V7V8", "18S_V9", "28S_D1", "28S_D2", "28S_AGF"];
const ALL: usize = REGIONS.len();
/// The two regions of ITS, which can be told apart from the windows of other genes because they come first.
pub const ITS: usize = 2;
/// The search files of a source that has its own, by region. A region without one is empty.
type Apart = [Parts<Mmap>; ALL];
/// What the table `fungal` says of a sequence of 18S or 28S.
const FUNGAL: [&str; 3] = ["fungal", "unclear", "not fungal"];

/// A region by its name, in capitals or not.
pub fn region_of(name: &str) -> Option<usize> {
    REGIONS.iter().position(|r| r.eq_ignore_ascii_case(name))
}

const VALIDATED: i64 = 1;
const TYPE: i64 = 2;
const FUNGARIUM: i64 = 4;
/// Validated, unflagged and named to a genus: the records whose names are counted.
const NAMED: i64 = 8;
/// A specimen sequence of the edition that no record has any more.
const GONE: i64 = 128;
/// Words in the names of Oxford Nanopore's sequencers.
const NANOPORE: [&str; 5] = ["MinION", "GridION", "PromethION", "Flongle", "Nanopore"];

/// An edition with the specimens as they are now. The larger part is shared by all that follow each other as specimens change.
pub struct Edition {
    base: Arc<Base>,
    /// By region: the edition's own specimen sequences, then those of the records that changed since.
    vouchers: [Parts<Mmap>; ALL],
    /// All marks of the records behind each voucher sequence, by region, part and place in the part.
    marks: [Vec<Vec<u8>>; ALL],
    /// The folder with the records that changed since, and when MycoMap.org was asked for them.
    news: Option<(PathBuf, String)>,
    connections: Mutex<Vec<Connection>>,
}

impl std::ops::Deref for Edition {
    type Target = Base;
    fn deref(&self) -> &Base {
        &self.base
    }
}

/// What stays the same for as long as the edition is switched on.
pub struct Base {
    pub folder: PathBuf,
    pub manifest: Value,
    /// Every study in the catalog, as pages/studies.json lists them, and how many of its samples had their sequences counted.
    pub studies: Vec<Value>,
    /// Each study's own control samples, from pages/controls.json. Null in an edition made without them.
    controls: Value,
    flanks: Flanks,
    /// Where the windows of 18S and 28S begin and end, in an edition that has them.
    windows: Option<Windows>,
    samples: [Shelves<Mmap>; ALL], // by region
    /// The names of the shelves that the sequences are split over (its_search::shelves). The first holds what isn't on another.
    shelves: Vec<String>,
    /// The shelves that the server's settings leave on the disk. They are searched only when someone asks.
    aside: Wanted,
    sampled: Vec<Sample>, // by number
    /// The studies, the states and countries, and what was sampled, that the samples point at.
    studied: Vec<String>,
    /// What counts as one study: studies that deposited the same samples again together, each NEON site by itself, and otherwise the study.
    groups: Vec<String>,
    /// The institution behind each group, by number. None: the archive doesn't say.
    institutions: Vec<Option<usize>>,
    places: Vec<(Option<String>, Option<String>)>,
    materials: Vec<String>,
    /// The values of each of SAMPLE_FIELDS.
    values: [Vec<Value>; SAMPLE_FIELDS.len()],
    /// For each region, the answer to `checked`.
    out_of: [Value; ALL],
    /// Whether the edition lists each study's sequences in a table of their own, as those made since 2026-12-23 do.
    by_study: bool,
    /// Whether the edition says which sequences are probably one-base machine errors.
    pub flags_errors: bool,
    /// Whether it says where sequences stand out (site/edition/ecology.py).
    pub has_ecology: bool,
    /// Whether it says which sequences could be chimeras (site/edition/chimeras.py).
    has_chimeras: bool,
    /// Whether it also holds the sequences read twice or more in one sample only.
    has_one_sample: bool,
    /// The sequences that MycoMap's curators set aside, by region, if the edition holds them.
    set_aside: Option<Apart>,
    /// The sequences of GenBank's records and of its bulk amplicon sets, by region, if the edition holds them.
    genbank: Option<Apart>,
    genbank_sets: Option<Apart>,
    /// Whether GenBank's files say how many specimens and types the records of a link are of.
    genbank_finds: bool,
    /// What MycoMap.org files the records of earlier names under today (site/edition/synonymy.py).
    synonymy: genbank::Synonymy,
    /// The same from MycoMap.org's longer list, which is private: it is held here alone, and never in a file of the edition.
    longer_synonymy: RwLock<genbank::Synonymy>,
    /// The sequences that the raw reads of specimens hold, by region, if the edition has them.
    reads: Option<Apart>,
    /// Each study's sequences in columns (site/edition/study_lists.py), for filters that the table can't answer quickly.
    lists: Option<lists::Lists>,
    /// What each NEON sample holds (site/edition/neon.py), for the page /neon.
    neon: Option<neon::Neon>,
    /// Why some of a study's samples are not searched, by study (site/edition/not_searched.py). Null in an edition made without it.
    not_searched: Value,
    /// How many samples had their reads of each region counted, and how many studies those are from.
    checked: [(usize, usize); ALL],
    /// Whether the edition says which sequences of 18S and 28S are fungal.
    says_fungal: bool,
    /// The likely groups of ITS sequences (site/edition/groups.py): their names, and by region and part a byte for each sequence.
    kinds: Option<(Vec<String>, [Vec<Mmap>; ITS])>,
    /// Read or worked out when first asked for: pages/names.json, the settings and each sample's own, and the widespread sequences without a specimen.
    names: OnceLock<Value>,
    /// What the home page loads, as JSON: the names without each genus's sequences, and pages/pilot.json without a line for each sample.
    home: OnceLock<[String; 2]>,
    settings: OnceLock<(Vec<String>, Vec<Option<u32>>)>,
    wide: OnceLock<Vec<questions::Wide>>,
    genera: OnceLock<Vec<(String, Vec<u32>)>>,
    /// Where each sample was taken, by number.
    spots: OnceLock<Vec<[f32; 2]>>,
    /// What the latest searches found among the public sequences of ITS. The distance chart asks for the same right after its search.
    recent: distances::Recent,
}

/// What a person asked for cannot be answered, and why.
#[derive(Debug, PartialEq)]
pub enum Refusal {
    Bad(String),
    Missing(String),
    /// A short ID that fits several sequences.
    Several(Vec<String>),
}

impl From<rusqlite::Error> for Refusal {
    fn from(e: rusqlite::Error) -> Self {
        // The database is read-only and was checked before it was switched on, so this is a damaged disk or a bug.
        panic!("the edition's database failed: {e}")
    }
}

fn read_json(path: PathBuf) -> Result<Value, Failure> {
    let text = std::fs::read(&path).map_err(|e| format!("{}: {e}", path.display()))?;
    Ok(serde_json::from_slice(&text)?)
}

fn hex(bytes: &[u8]) -> String {
    bytes.iter().map(|b| format!("{b:02x}")).collect()
}

fn unhex(text: &str) -> Vec<u8> {
    (0..text.len() / 2).map(|i| u8::from_str_radix(&text[2 * i..2 * i + 2], 16).unwrap_or(0)).collect()
}

/// The DataMine ID of a sequence: SHA-256 of its bases.
pub fn identify(bases: &str) -> [u8; 32] {
    Sha256::digest(bases.as_bytes()).into()
}

/// An ID as people write it: "DM a11a 9e76 e9fd", or the first 12 to 64 characters of the SHA-256.
pub fn parse_id(text: &str) -> Option<String> {
    let mut id: String = text.chars().filter(|c| !c.is_whitespace() && *c != '_' && *c != '-').collect::<String>().to_ascii_lowercase();
    if let Some(rest) = id.strip_prefix("dm") {
        id = rest.to_owned();
    }
    ((12..=64).contains(&id.len()) && id.bytes().all(|c| c.is_ascii_hexdigit())).then_some(id)
}

fn edge(e: Edge) -> &'static str {
    match e {
        Edge::Closed => "closed",
        Edge::Open => "open",
        Edge::Missed => "missed",
    }
}

/// The ends of a piece as the search takes them.
fn open_ends(left: Edge, right: Edge) -> u8 {
    let side = |found, bit| match found {
        Edge::Closed => 0,
        Edge::Open => bit,
        Edge::Missed => bit * OVERRUNS,
    };
    side(left, LEFT_OPEN) | side(right, RIGHT_OPEN)
}

/// The region of a piece, which was cut by one of the lists above.
fn number_of(p: &Piece) -> usize {
    region_of(p.region).expect("both cutters name regions known here")
}

/// The field of a sample's facts with its reads of a region.
fn reads_field(region: &str) -> String {
    format!("{}_reads", region.to_ascii_lowercase())
}

fn round(value: f64) -> f64 {
    (value * 1e6).round() / 1e6
}

struct Found {
    collection: usize,
    hit: Hit,
    score: Adjusted,
}

/// The matches of one search: every one in the voucher collection, the closest public ones, and the numbers of the other public ones
/// with their differences. Differences are those that count for adjusted identity.
struct Near {
    found: Vec<Found>,
    rest: HashMap<usize, usize>,
}

/// A voucher sequence near another one, and where along that other one its bases differ.
struct Neighbour {
    id: usize,
    edits: usize,
    compared: usize,
    at: Vec<usize>,
}

impl Neighbour {
    fn new(id: usize, a: &Alignment) -> Neighbour {
        let (mut here, mut at) = (a.q_start, Vec::new());
        for op in &a.ops {
            if matches!(op, Op::Changed | Op::OnlyQuery | Op::OnlyTarget) {
                at.push(here);
            }
            here += usize::from(!matches!(op, Op::OnlyTarget));
        }
        Neighbour { id, edits: a.edits, compared: a.span(), at }
    }
}

/// One name among the neighbours, at its closest.
struct Name {
    name: String,
    edits: usize,
    record: Value,
    specimens: HashSet<String>,
    places: Vec<String>,
}

/// The likely groups in an edition: their names, and by region and part a byte for each sequence. A byte is a place in the list of names.
fn kinds(names: Value, folder: &Path, samples: &[Shelves<Mmap>; ALL]) -> Result<(Vec<String>, [Vec<Mmap>; ITS]), Failure> {
    let names = names["names"].as_array().ok_or("the likely groups have no names")?.iter().filter_map(|n| n.as_str().map(str::to_owned)).collect();
    let mut found = [const { Vec::new() }; ITS];
    for (r, parts) in found.iter_mut().enumerate() {
        for (i, segment) in samples[r].0.iter().enumerate() {
            let name = format!("samples.{}{}.seg.groups", REGIONS[r], if i == 0 { String::new() } else { format!(".{i}") });
            // Sequences of one sample (site/edition/one_sample.py) have no groups.
            let Ok(file) = std::fs::File::open(folder.join(&name)) else { break };
            // Safety: an edition's files never change.
            let marks = unsafe { Mmap::map(&file)? };
            if marks.len() != segment.len {
                return Err(format!("{name} is for another file").into());
            }
            parts.push(marks);
        }
    }
    Ok((names, found))
}

/// What the tables of ecology.sqlite and chimeras.sqlite must answer.
const ECOLOGY: [&str; 2] = ["select region, id, facts from ecology limit 1", "select region, kind, position, class, studies from ecology_sampled limit 1"];
const CHIMERAS: [&str; 1] = ["select region, id, studies, explained, without_parents, run, copies, edits, left_parent, right_parent, left_copies, right_copies, join_from, join_to, copy_of from chimera limit 1"];

/// The sequences read twice or more in one sample and found in no other (site/edition/one_sample.py). Their search files go on where those of the
/// others end, so their numbers do too, and these views put them behind the tables of datamine.sqlite. `single` holds the one sample of each.
const ONE_SAMPLE: &str = "one_sample.sqlite";
const ONE_SAMPLE_VIEWS: &str = "
    create temp view summary as select region, number, samples, studies, reads, negatives, mocks from main.summary
        union all select region, number, 1, 1, reads, negatives, mocks from one.single;
    create temp view found as select region, number, sample, reads from main.found union all select region, number, sample, reads from one.single;";
const SAMPLE_SEQUENCES: &str = "select id, region, collection, number, open_ends from main.sequence where collection = 1";
const ONE_SAMPLE_SEQUENCES: &str = "select id, region, 1, number, open_ends from one.one_sequence";

/// Whether the edition has an extra file and it can be read. One that is missing or can't be read only leaves its part out of the sequence page.
fn has_extra(folder: &Path, name: &str, questions: &[&str]) -> bool {
    let file = folder.join(name);
    let readable = || -> rusqlite::Result<()> {
        let db = Connection::open_with_flags(format!("file:{}?immutable=1", file.display()), OpenFlags::SQLITE_OPEN_READ_ONLY | OpenFlags::SQLITE_OPEN_NO_MUTEX | OpenFlags::SQLITE_OPEN_URI)?;
        questions.iter().try_for_each(|q| db.prepare(q)?.exists([]).map(|_| ()))
    };
    file.exists() && readable().inspect_err(|e| eprintln!("{name} is left out: {e}")).is_ok()
}

/// The shelf of the sequences that are flagged as likely errors.
const LIKELY_ERRORS: &str = "likely_errors";
/// The shelf of those that are likely not fungi, but for the likely errors among them. What is unclear is not on it.
const OTHER: &str = "other";
/// What is left on the disk unless DATAMINE_ON_DISK says otherwise: names of shelves, and "loci" for 18S and 28S. "none" keeps all in memory,
/// and then every shelf is searched. site/deploy/lib.sh reads the same setting to load the rest. 18S and 28S are searched as ever, only slower.
const ON_DISK: &str = "likely_errors,other,loci";

/// What a search leaves out.
#[derive(Clone, Copy, PartialEq, Debug)]
pub struct Leave {
    pub errors: bool,
    /// What is likely a plant, an animal or other life that isn't a fungus.
    pub others: bool,
}

/// The same as someone asked for it. Where they said nothing, the server's settings decide.
#[derive(Clone, Copy, PartialEq, Debug, Default)]
pub struct Omit {
    pub errors: Option<bool>,
    pub others: Option<bool>,
    /// Whether to list what MycoMap's curators set aside and isn't among the matches too, such as what was read only once.
    pub set_aside: bool,
    /// Whether to look on GenBank too, in the same way.
    pub genbank: bool,
}

impl Edition {
    pub fn open(folder: &Path) -> Result<Edition, Failure> {
        Self::open_with(folder, &std::env::var("DATAMINE_ON_DISK").ok().filter(|v| !v.trim().is_empty()).unwrap_or(ON_DISK.into()))
    }

    /// `on_disk` names the shelves that are searched only when someone asks.
    pub fn open_with(folder: &Path, on_disk: &str) -> Result<Edition, Failure> {
        // The real folder, so that switching the "current" link never mixes two editions in one process.
        let folder = folder.canonicalize().map_err(|e| format!("{}: {e}", folder.display()))?;
        let manifest = read_json(folder.join("manifest.json"))?;
        if manifest["format"] != 1 {
            return Err(format!("this program reads edition format 1, not {}", manifest["format"]).into());
        }
        let open = |file: String| segment::open_file(&folder.join(file));
        let shelves: Vec<String> = manifest["shelves"].as_array().map_or(vec!["main".into()], |list| list.iter().filter_map(|s| s.as_str().map(str::to_owned)).collect());
        if shelves.is_empty() || shelves.len() > MOST_SHELVES {
            return Err("the manifest names no shelves, or too many".into());
        }
        let on_disk: Vec<&str> = on_disk.split(',').map(str::trim).collect();
        let aside = shelves.iter().enumerate().skip(1).filter(|(_, name)| on_disk.contains(&name.as_str())).fold(0, |all, (i, _)| all | 1 << i);
        // A segment holds up to 67 million sequences. What does not fit goes on in samples.ITS2.1.seg, samples.ITS2.2.seg and so on.
        let parts = |region: &str| -> Result<_, String> {
            // Each is whole, or split over shelves: samples.ITS2.1.main.seg and so on, each with its list of places.
            let part = |stem: String| -> Option<Result<Part<Mmap>, String>> {
                if manifest["files"].get(format!("{stem}.seg")).is_some() {
                    return Some(open(format!("{stem}.seg")).map(Part::whole));
                }
                manifest["files"].get(format!("{stem}.{}.seg", shelves[MAIN]))?;
                Some(shelves.iter().enumerate().map(|(i, shelf)| {
                    let places = folder.join(format!("{stem}.{shelf}.places"));
                    let places = std::fs::read(&places).map_err(|e| format!("{}: {e}", places.display())).and_then(|b| Places::from_bytes(&b))?;
                    Ok((i, places, open(format!("{stem}.{shelf}.seg"))?))
                }).collect::<Result<Vec<_>, String>>().and_then(Part::split).map_err(|e| format!("{stem}: {e}")))
            };
            let stems = std::iter::once(format!("samples.{region}")).chain((1..).map(|i| format!("samples.{region}.{i}")));
            Ok(Shelves(stems.map_while(part).collect::<Result<_, _>>()?))
        };
        // An edition always has ITS. It has a window of another gene when there is a file for it. Specimens have ITS only.
        let holds = |file: String| manifest["files"].get(file).is_some();
        let (mut vouchers, mut samples) = ([const { Parts(Vec::new()) }; ALL], [const { Shelves(Vec::new()) }; ALL]);
        for (r, region) in REGIONS.iter().enumerate() {
            if r < ITS {
                vouchers[r] = Parts(vec![open(format!("vouchers.{region}.seg"))?]);
            }
            samples[r] = parts(region)?;
            if r < ITS && samples[r].0.is_empty() {
                return Err(format!("the edition has no samples.{region}.seg").into());
            }
        }
        let windows = if holds("windows.tsv".into()) { Some(Windows::parse(&std::fs::read_to_string(folder.join("windows.tsv"))?)?) } else { None };
        let studies = match read_json(folder.join("pages/studies.json"))? {
            Value::Array(list) => list,
            _ => return Err("pages/studies.json is not a list".into()),
        };
        let mut studies = studies;
        let has_one_sample = holds(ONE_SAMPLE.into());
        let (has_ecology, has_chimeras) = (has_extra(&folder, "ecology.sqlite", &ECOLOGY), has_extra(&folder, "chimeras.sqlite", &CHIMERAS));
        // A source with files of its own: its search files and what they are of. Only GenBank has any of 18S and 28S, and an edition can lack those.
        let apart = |stem: &str, questions: &[&str]| -> Result<Option<Apart>, Failure> {
            let file = |r: usize| format!("{stem}.{}.seg", REGIONS[r]);
            if !(0..ITS).all(|r| holds(file(r))) || !has_extra(&folder, &format!("{stem}.sqlite"), questions) {
                return Ok(None);
            }
            let mut parts = [const { Parts(Vec::new()) }; ALL];
            for r in (0..ALL).filter(|r| holds(file(*r))) {
                parts[r].0.push(open(file(r))?);
            }
            Ok(Some(parts))
        };
        let set_aside = apart("aside", &linked::ASIDE)?;
        let reads = apart("reads", &reads::READS)?;
        let (genbank, genbank_sets) = (apart("genbank", &genbank::RECORDS)?, apart("genbank-sets", &linked::ASIDE)?);
        let genbank_finds = genbank.is_some() && genbank::Finds::are_in(&Connection::open_with_flags(folder.join("genbank.sqlite"), OpenFlags::SQLITE_OPEN_READ_ONLY)?)?;
        // The lists are an extra too: without them a study's sequences can only be filtered by region and likely errors.
        let lists = folder.join("studied").exists().then(|| lists::Lists::open(&folder.join("studied"), manifest["files"]["datamine.sqlite"]["sha256"].as_str().unwrap_or(""))).and_then(|l| {
            l.inspect_err(|e| eprintln!("studied/ is left out: {e}")).ok()
        });
        let neon = folder.join("neon").exists().then(|| neon::Neon::open(&folder.join("neon"))).and_then(|n| n.inspect_err(|e| eprintln!("neon/ is left out: {e}")).ok());
        let not_searched = folder.join("pages/not-searched.json");
        let not_searched = if not_searched.exists() { read_json(not_searched)? } else { Value::Null };
        let synonymy = folder.join(genbank::SYNONYMY);
        let synonymy = if synonymy.exists() { genbank::Synonymy::read(&read_json(synonymy)?) } else { Default::default() };
        // Editions of 2026-12-26 to 28 have the names in groups.json, where the study catalog keeps something else.
        let named = ["pages/likely-groups.json", "pages/groups.json"].into_iter().filter(|n| holds((*n).into())).map(|n| read_json(folder.join(n))).collect::<Result<Vec<_>, _>>()?.into_iter().find(|n| n["names"].is_array());
        let kinds = named.map(|n| kinds(n, &folder, &samples)).transpose()?;
        let mut edition = Edition { marks: std::array::from_fn(|r| vouchers[r].0.iter().map(|part| vec![0; part.len]).collect()), vouchers, news: None, connections: Mutex::new(Vec::new()), base: Arc::new(Base {
            flanks: Flanks::parse(&std::fs::read_to_string(folder.join("flanks.tsv"))?)?,
            controls: if folder.join("pages/controls.json").exists() { read_json(folder.join("pages/controls.json"))? } else { Value::Null },
            folder, manifest, studies: Vec::new(), samples, shelves, aside, sampled: Vec::new(), studied: Vec::new(), groups: Vec::new(), institutions: Vec::new(), places: Vec::new(), materials: Vec::new(), values: Default::default(), out_of: Default::default(), by_study: false, flags_errors: false, has_ecology, has_chimeras, has_one_sample, set_aside, reads, genbank, genbank_sets, genbank_finds, synonymy, longer_synonymy: Default::default(), lists, neon, not_searched, checked: [(0, 0); ALL], windows, says_fungal: false, kinds,
            names: OnceLock::new(), home: OnceLock::new(), genera: OnceLock::new(), settings: OnceLock::new(), wide: OnceLock::new(), spots: OnceLock::new(), recent: Default::default(),
        }) };
        let (mut studied, mut places, mut materials) = (Listed::new(), Listed::new(), Listed::new());
        let mut groups = Listed::new();
        let fields_of = REGIONS.map(reads_field);
        let (mut sampled, mut values, mut gaps) = (Vec::new(), SAMPLE_FIELDS.map(|_| Listed::new()), false);
        edition.with(|db| {
            let mut all = db.prepare("select number, id, study, facts from sample order by number")?;
            let mut rows = all.query([])?;
            while let Some(row) = rows.next()? {
                gaps |= row.get::<_, usize>(0)? != sampled.len();
                let (id, study): (String, String) = (row.get(1)?, row.get(2)?);
                let facts: Value = serde_json::from_str(row.get_ref(3)?.as_str()?).expect("facts are JSON");
                let text = |field: &str| facts[field].as_str().map(str::to_owned);
                let place = (text("state"), text("country"));
                let group = text("study_group").unwrap_or_else(|| study.clone());
                sampled.push(Sample {
                    study: studied.number(study),
                    group: groups.number(group),
                    place: (place != (None, None)).then(|| places.number(place)),
                    material: text("material").map(|m| materials.number(m)),
                    reads: std::array::from_fn(|r| facts[&fields_of[r]].as_i64().unwrap_or(0)),
                    fields: std::array::from_fn(|i| Some(&facts[SAMPLE_FIELDS[i]]).filter(|v| !v.is_null()).map(|v| values[i].number(v.to_string()) as u32)),
                    words: [Some(id.clone()), text("run"), text("submitted_words"), text("ecoregion")].into_iter().flatten().collect::<Vec<_>>().join(" ").to_lowercase(),
                    id,
                });
            }
            Ok(())
        })?;
        if gaps {
            return Err("the samples are not numbered from 0 without gaps".into());
        }
        fn base(edition: &mut Edition) -> &mut Base {
            Arc::get_mut(&mut edition.base).expect("nothing shares it yet")
        }
        base(&mut edition).sampled = sampled;
        base(&mut edition).groups = groups.list;
        (base(&mut edition).studied, base(&mut edition).places, base(&mut edition).materials) = (studied.list, places.list, materials.list);
        let institutions = edition.read_institutions()?;
        base(&mut edition).institutions = institutions;
        base(&mut edition).values = values.map(|v| v.list.iter().map(|text| serde_json::from_str(text).expect("it was JSON")).collect());
        let has = |table: &str| edition.with(|db| db.prepare("select 1 from sqlite_master where name = ?")?.exists([table]));
        let (by_study, flags_errors, says_fungal) = (has("studied")?, has("likely_error")?, has("fungal")?);
        base(&mut edition).says_fungal = says_fungal;
        (base(&mut edition).by_study, base(&mut edition).flags_errors) = (by_study, flags_errors);
        let pilot = if edition.folder.join("pages/pilot.json").exists() { read_json(edition.folder.join("pages/pilot.json"))? } else { Value::Null };
        let out_of = std::array::from_fn(|r| edition.count_checked(r, &pilot));
        let checked = std::array::from_fn(|r| {
            let mut could = Tally::new(&edition);
            edition.sampled.iter().filter(|s| s.reads[r] > 0).for_each(|s| could.add(s));
            (could.samples, could.studies())
        });
        (base(&mut edition).out_of, base(&mut edition).checked) = (out_of, checked);
        let searched: HashMap<String, i64> = edition.with(|db| db.prepare("select study, count(*) from sample group by study")?.query_map([], |r| Ok((r.get(0)?, r.get(1)?)))?.collect())?;
        for s in &mut studies {
            let n = s["id"].as_str().and_then(|id| searched.get(id)).copied().unwrap_or(0);
            s["samples_searched"] = n.into();
        }
        base(&mut edition).studies = studies;
        edition.read_marks("marks")?;
        Ok(edition)
    }

    /// Who sent in each group's studies, by the study with the most samples. Institutions are only told apart here, so that they can be counted.
    fn read_institutions(&self) -> rusqlite::Result<Vec<Option<usize>>> {
        let sent_by: HashMap<String, String> = self.with(|db| db.prepare("select id, facts from study")?.query_map([], |r| Ok((r.get(0)?, r.get::<_, String>(1)?)))?
            .map(|row| row.map(|(id, facts)| (id, institutions::of(serde_json::from_str::<Value>(&facts).expect("facts are JSON")["center"].as_str().unwrap_or(""))))).collect())?;
        let mut sizes = vec![BTreeMap::<usize, usize>::new(); self.groups.len()];
        self.sampled.iter().for_each(|s| *sizes[s.group].entry(s.study).or_default() += 1);
        let mut named = Listed::new();
        Ok(sizes.into_iter().map(|studies| {
            let (largest, _) = studies.into_iter().max_by_key(|(study, n)| (*n, std::cmp::Reverse(*study)))?;
            sent_by.get(&self.studied[largest]).filter(|name| !name.is_empty()).map(|name| named.number(name.clone()))
        }).collect())
    }

    /// How many institutions sent in the studies of these samples, and how many of the studies don't say.
    fn count_institutions(&self, samples: &[InSample]) -> (usize, usize) {
        let groups: HashSet<usize> = samples.iter().map(|s| s.sample.group).collect();
        let known: Vec<usize> = groups.iter().filter_map(|g| self.institutions[*g]).collect();
        (known.iter().collect::<HashSet<_>>().len(), groups.len() - known.len())
    }

    fn read_marks(&mut self, table: &str) -> Result<(), Failure> {
        let marks: Vec<(usize, usize, u8)> = self.with(|db| db.prepare(&format!("select region, number, marks from {table}"))?.query_map([], |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?)))?.collect())?;
        for (region, number, m) in marks {
            *self.marks[region - 1].get_mut(number / MAX_SEQUENCES).and_then(|part| part.get_mut(number % MAX_SEQUENCES)).ok_or("the marks name a sequence that is not in the segment")? = m;
        }
        Ok(())
    }

    /// The same edition with the specimens that changed since it was made: a folder that site/edition/follow_changes.py wrote. The folder has to
    /// stay until nothing asks this one any more.
    pub fn with_news(&self, folder: &Path) -> Result<Edition, Failure> {
        let folder = folder.canonicalize().map_err(|e| format!("{}: {e}", folder.display()))?;
        let about = read_json(folder.join("news.json"))?;
        if about["edition"] != self.manifest["edition"] {
            return Err(format!("it goes with edition {}", about["edition"]).into());
        }
        if !self.folder.join("specimens.sqlite").exists() {
            return Err("this edition has no specimens.sqlite for it to go with".into());
        }
        let parts = |region: &str| -> Result<_, String> {
            Ok(Parts([&self.folder, &folder].map(|f| segment::open_file(&f.join(format!("vouchers.{region}.seg")))).into_iter().collect::<Result<_, _>>()?))
        };
        let mut vouchers = [const { Parts(Vec::new()) }; ALL];
        for (r, region) in REGIONS.iter().enumerate().take(ITS) {
            vouchers[r] = parts(region)?;
        }
        let marks = std::array::from_fn(|r| vouchers[r].0.iter().map(|part| vec![0; part.len]).collect());
        let mut edition = Edition { base: self.base.clone(), vouchers, marks, news: Some((folder, about["read"].as_str().unwrap_or("").to_owned())), connections: Mutex::new(Vec::new()) };
        edition.read_marks("own.marks")?;
        edition.read_marks("news.marks")?;
        Ok(edition)
    }

    /// When MycoMap.org was last found to have other specimens, if that was after the edition was made.
    pub fn specimens_read(&self) -> Option<&str> {
        self.news.as_ref().map(|n| n.1.as_str())
    }

    /// Whether any record behind a specimen sequence has one of these marks.
    fn marked(&self, region: usize, number: usize, marks: i64) -> bool {
        i64::from(self.marks[region][number / MAX_SEQUENCES][number % MAX_SEQUENCES]) & marks != 0
    }

    /// Specimen sequences near another one, by plain count of differences.
    fn specimens_near(&self, region: usize, q: &[u8], ends: u8, limit: f64) -> Vec<Hit> {
        let mut hits = search_parts(&self.vouchers[region], q, ends, limit, usize::MAX).hits;
        hits.retain(|h| !self.marked(region, h.id, GONE));
        hits
    }

    /// The same by adjusted identity.
    fn specimens_close(&self, region: usize, q: &[u8], ends: u8, limit: f64) -> Vec<Close> {
        let mut found = search_adjusted_parts(&self.vouchers[region], q, ends, limit);
        found.retain(|c| !self.marked(region, c.hit.id, GONE));
        found
    }

    pub fn name(&self) -> &str {
        self.manifest["edition"].as_str().unwrap_or("")
    }

    /// The specimen sequences whose names count: validated, unflagged and named to a genus.
    pub fn named_specimen_sequences(&self) -> Option<i64> {
        let count = "select count(*) from record where json_extract(facts, '$.source') = 'mycomap' and json_extract(facts, '$.marks') & ? > 0";
        self.with(|db| db.query_row(count, [NAMED], |r| r.get(0))).ok()
    }

    /// Runs `f` with a connection of its own, so that searches never wait for each other.
    fn with<T>(&self, f: impl FnOnce(&Connection) -> rusqlite::Result<T>) -> rusqlite::Result<T> {
        let waiting = self.connections.lock().unwrap().pop();
        let db = match waiting {
            Some(db) => db,
            None => {
                let flags = OpenFlags::SQLITE_OPEN_READ_ONLY | OpenFlags::SQLITE_OPEN_NO_MUTEX | OpenFlags::SQLITE_OPEN_URI;
                let path = self.folder.join("datamine.sqlite");
                let db = Connection::open_with_flags(format!("file:{}?immutable=1", path.display()), flags)?;
                db.execute_batch("pragma mmap_size = 4000000000;")?;
                // The daily update keeps the specimens in a file of their own, so that the samples' far larger one is shared by the
                // editions. What datamine.sqlite says about specimens is then out of date, and these views stand in front of it.
                let own = self.folder.join("specimens.sqlite");
                if own.exists() {
                    db.execute("attach ? as own", [format!("file:{}?immutable=1", own.display())])?;
                }
                // What most likely came from another well of its run (site/edition/carryover.py). An edition from before 2026-12-28 can't say.
                let told = own.exists() && db.prepare("select 1 from own.sqlite_master where name = 'carryover'")?.exists([])?;
                db.execute_batch(if told { "create temp view carryover as select id from own.carryover;" } else { "create temp view carryover as select null as id where false;" })?;
                let mut public = SAMPLE_SEQUENCES.to_owned();
                if self.has_one_sample {
                    db.execute("attach ? as one", [format!("file:{}?immutable=1", self.folder.join(ONE_SAMPLE).display())])?;
                    db.execute_batch("pragma one.mmap_size = 4000000000;")?;
                    db.execute_batch(ONE_SAMPLE_VIEWS)?;
                    for (table, columns) in [("likely_error", "region, number, copies, neighbour, neighbour_copies"), ("fungal", "region, number, mark")] {
                        if db.prepare("select 1 from main.sqlite_master where name = ?")?.exists([table])? {
                            db.execute_batch(&format!("create temp view {table} as select {columns} from main.{table} union all select {columns} from one.one_{table};"))?;
                        }
                    }
                    public = format!("{public} union all {ONE_SAMPLE_SEQUENCES}");
                }
                if self.has_ecology {
                    db.execute("attach ? as eco", [format!("file:{}?immutable=1", self.folder.join("ecology.sqlite").display())])?;
                }
                if self.has_chimeras {
                    db.execute("attach ? as chi", [format!("file:{}?immutable=1", self.folder.join("chimeras.sqlite").display())])?;
                }
                if self.set_aside.is_some() {
                    db.execute("attach ? as aside", [format!("file:{}?immutable=1", self.folder.join("aside.sqlite").display())])?;
                }
                for (name, file, held) in [("gb", "genbank.sqlite", &self.genbank), ("gbs", "genbank-sets.sqlite", &self.genbank_sets)] {
                    if held.is_some() {
                        db.execute(&format!("attach ? as {name}"), [format!("file:{}?immutable=1", self.folder.join(file).display())])?;
                    }
                }
                if self.reads.is_some() {
                    db.execute("attach ? as reads", [format!("file:{}?immutable=1", self.folder.join("reads.sqlite").display())])?;
                }
                if let Some((news, _)) = &self.news {
                    db.execute("attach ? as news", [format!("file:{}?immutable=1", news.join("news.sqlite").display())])?;
                    // Each condition is on the table's own row, so that a question about one record or sequence still reads only that.
                    db.execute_batch(&format!("pragma own.mmap_size = 4000000000;
                        create temp view record as select * from own.record r where not exists (select 1 from news.hidden h where h.record = r.number) union all select * from news.record;
                        create temp view link as select * from own.link l where not exists (select 1 from news.hidden h where h.record = l.record) union all select * from news.link;
                        create temp view specimen_sequence as select * from own.sequence s where not exists (select 1 from news.marks m where m.region = s.region and m.number = s.number and m.marks = {GONE})
                            union all select * from news.sequence;
                        create temp view sequence as select * from specimen_sequence union all {public};"))?;
                } else if own.exists() {
                    db.execute_batch(&format!("pragma own.mmap_size = 4000000000;
                        create temp view record as select * from own.record;
                        create temp view link as select * from own.link;
                        create temp view marks as select * from own.marks;
                        create temp view specimen_sequence as select * from own.sequence;
                        create temp view sequence as select * from own.sequence union all {public};"))?;
                } else {
                    db.execute_batch("create temp view specimen_sequence as select * from main.sequence where collection = 0;")?;
                    if self.has_one_sample {
                        db.execute_batch(&format!("create temp view sequence as select * from main.sequence union all {ONE_SAMPLE_SEQUENCES};"))?;
                    }
                }
                db.execute_batch("pragma query_only = on;")?;
                db
            }
        };
        let answer = f(&db);
        self.connections.lock().unwrap().push(db);
        answer
    }

    /// Everything the manifest promises: each file's checksum, row counts, and the answers to known questions. A file that is the very
    /// one in `before`, an edition that passed this, and listed there alike, is not read again: editions of tens of gigabytes share most.
    pub fn check(&self, before: Option<&Path>) -> Result<(), Failure> {
        let known = before.map(|b| read_json(b.join("manifest.json"))).transpose()?.unwrap_or(Value::Null);
        let one = |file: PathBuf| std::fs::metadata(file).map(|m| (m.dev(), m.ino())).ok();
        let same = |name: &str| {
            let here = one(self.folder.join(name));
            here.is_some() && before.is_some_and(|b| one(b.join(name)) == here) && known["files"][name] == self.manifest["files"][name]
        };
        for (name, expected) in self.manifest["files"].as_object().ok_or("the manifest lists no files")? {
            if same(name) {
                continue;
            }
            let mut file = std::fs::File::open(self.folder.join(name)).map_err(|e| format!("{name}: {e}"))?;
            let mut hash = Sha256::new();
            std::io::copy(&mut file, &mut hash)?;
            if hex(&hash.finalize()) != expected["sha256"].as_str().unwrap_or("") {
                return Err(format!("{name} does not match its checksum").into());
            }
        }
        for (table, expected) in self.manifest["counts"].as_object().ok_or("the manifest has no counts")? {
            if !table.bytes().all(|c| c.is_ascii_lowercase()) {
                return Err(format!("{table} is not a table").into());
            }
            let rows: i64 = if same("datamine.sqlite") && SAMPLE_TABLES.contains(&table.as_str()) && known["counts"][table] == *expected {
                continue;
            } else if same("datamine.sqlite") && table == "sequence" && self.folder.join("specimens.sqlite").exists() {
                // The samples' sequences have one row of `summary` each, and only the specimens' can have changed.
                self.with(|db| db.query_row("select count(*) from specimen_sequence", [], |r| r.get::<_, i64>(0)))? + self.manifest["counts"]["summary"].as_i64().unwrap_or(0)
            } else if table == "sequence" {
                // Those of one_sample.sqlite are counted by its own tables.
                self.with(|db| db.query_row(&format!("select (select count(*) from specimen_sequence) + (select count(*) from ({SAMPLE_SEQUENCES}))"), [], |r| r.get(0)))?
            } else if same(ONE_SAMPLE) && table == "single" && known["counts"][table] == *expected {
                continue;
            } else {
                let of = if SAMPLE_TABLES.contains(&table.as_str()) { "main." } else { "" };
                self.with(|db| db.query_row(&format!("select count(*) from {of}{table}"), [], |r| r.get(0)))?
            };
            if Some(rows) != expected.as_i64() {
                return Err(format!("table {table} has {rows} rows, not {expected}").into());
            }
        }
        let questions = self.manifest["checks"].as_array().filter(|c| !c.is_empty()).ok_or("the manifest has no test questions")?;
        for q in questions {
            let id = q["id"].as_str().unwrap_or("");
            let page = self.sequence(id, None, true).map_err(|e| format!("sequence {id}: {e:?}"))?;
            if page["counts"]["samples"] != q["samples"] || page["counts"]["studies"] != q["studies"] {
                return Err(format!("sequence {id} has counts {}, not {q}", page["counts"]).into());
            }
            let bases = page["bases"].as_str().unwrap_or("");
            let answer = self.find_fitting(bases, 0.03, EVERY, None, Omit::default()).map_err(|e| format!("searching {id}: {e:?}"))?;
            let hit = answer["pieces"].as_array().into_iter().flatten().flat_map(|p| p["matches"].as_array().unwrap()).any(|h| h["id"] == page["id"] && h["differences"] == 0);
            if !hit {
                return Err(format!("searching for the bases of {id} does not find it").into());
            }
        }
        Ok(())
    }

    /// What the counts of a region are out of: the samples with reads of it, added up by spot on the map, group of material and habitat,
    /// how many sequences were found by how many studies, and the control samples.
    fn count_checked(&self, region: usize, pilot: &Value) -> Value {
        let [map, group, habitat] = ["map", "material_group", "habitat"].map(|f| SAMPLE_FIELDS.iter().position(|x| *x == f).expect("it is a field"));
        let mut spots: BTreeMap<[Option<u32>; 3], usize> = BTreeMap::new();
        for s in self.sampled.iter().filter(|s| s.reads[region] > 0) {
            *spots.entry([s.fields[map], s.fields[group], s.fields[habitat]]).or_default() += 1;
        }
        let of = |field: usize, at: Option<u32>| at.map_or(&Value::Null, |i| &self.values[field][i as usize]);
        // An edition with 18S and 28S counts the control runs of each of their regions apart. The two totals beside those are of ITS.
        let controls = |of: &str| if region < ITS { &pilot[of] } else { &pilot["controls"][REGIONS[region]][of] };
        json!({"region": REGIONS[region], "negative_controls": controls("negatives"), "mock_communities": controls("mocks"), "found_by_studies": pilot["bins"][REGIONS[region]],
            "unflagged_by_studies": pilot["unflagged"][REGIONS[region]],
            "spots": spots.iter().map(|([m, g, h], n)| json!([of(map, *m), of(group, *g), of(habitat, *h), n])).collect::<Vec<_>>()})
    }

    pub fn checked(&self, region: usize) -> &Value {
        &self.out_of[region]
    }

    // ------------------------------------------------------------ search

    fn parse(bases: &str) -> Result<Vec<u8>, Refusal> {
        let s = dna::parse(bases.as_bytes()).map_err(|c| Refusal::Bad(format!("'{c}' is not a DNA letter")))?;
        if s.len() < SHORTEST {
            return Err(Refusal::Bad(format!("the sequence has {} bases; a search needs at least {SHORTEST}", s.len())));
        }
        if s.len() > LONGEST {
            return Err(Refusal::Bad(format!("the sequence has {} bases; a search takes at most {LONGEST}", s.len())));
        }
        Ok(s)
    }

    /// Whether the edition has sequences of a region.
    pub fn has(&self, region: usize) -> bool {
        !self.samples[region].0.is_empty()
    }

    /// The regions of a pasted sequence. One read can run from the end of 18S through ITS into 28S, and then holds regions of each.
    /// A window inside another is left out when the whole of the wider one is there: it would say the same again.
    fn placed(&self, s: &[u8]) -> Placement {
        let mut its = self.flanks.place(s);
        let Some(windows) = &self.windows else { return its };
        let mut other = windows.place(s);
        let whole: Vec<&str> = other.pieces.iter().filter(|p| p.left == Edge::Closed && p.right == Edge::Closed).map(|p| p.region).collect();
        other.pieces.retain(|p| region_of(p.region).is_some_and(|r| self.has(r)) && !WINDOWS.iter().any(|(name, inside)| *name == p.region && inside.is_some_and(|w| whole.contains(&w))));
        if other.pieces.is_empty() {
            return its;
        }
        if its.pieces.is_empty() {
            return other;
        }
        if its.reversed == other.reversed {
            its.pieces.extend(other.pieces);
            its.pieces.sort_by_key(|p| p.start);
        }
        its
    }

    /// Where the regions of the edition lie in a sequence, before anything is searched.
    pub fn place(&self, bases: &str) -> Result<Value, Refusal> {
        let s = Self::parse(bases)?;
        let placed = self.placed(&s);
        let pieces: Vec<Value> = placed.pieces.iter().map(|p| json!({"region": p.region, "start": p.start, "end": p.end, "left": edge(p.left), "right": edge(p.right)})).collect();
        Ok(json!({"status": placed.status, "reversed": placed.reversed, "pieces": pieces}))
    }

    /// What a search leaves out: as asked, or if nobody said, what is left on the disk.
    pub fn leaves(&self, asked: Omit) -> Leave {
        let aside = |name: &str| self.shelf(name).is_some_and(|i| self.aside >> i & 1 == 1);
        Leave { errors: asked.errors.unwrap_or_else(|| aside(LIKELY_ERRORS)), others: asked.others.unwrap_or_else(|| aside(OTHER)) }
    }

    fn shelf(&self, name: &str) -> Option<usize> {
        self.shelves.iter().position(|s| s == name).filter(|i| *i != MAIN)
    }

    /// The shelves that a search looks at.
    fn wanted(&self, leave: Leave) -> Wanted {
        [(LIKELY_ERRORS, leave.errors), (OTHER, leave.others)].into_iter().fold(!self.aside, |all, (name, left_out)| {
            let this: Wanted = self.shelf(name).map_or(0, |i| 1 << i);
            if left_out { all & !this } else { all | this }
        })
    }

    fn looks_at_shelf(&self, wanted: Wanted, name: &str) -> bool {
        self.shelf(name).is_none_or(|i| wanted >> i & 1 == 1)
    }

    /// The numbers of the public sequences with these bases that are on a shelf that isn't looked at.
    fn unseen(&self, region: usize, wanted: Wanted, id: &[u8; 32]) -> Result<Vec<usize>, Refusal> {
        if (0..self.shelves.len()).all(|i| wanted >> i & 1 == 1) {
            return Ok(Vec::new());
        }
        let mut numbers = self.public_numbers(region, id)?;
        numbers.retain(|n| wanted >> self.samples[region].shelf_of(*n) & 1 == 0);
        Ok(numbers)
    }

    fn public_numbers(&self, region: usize, id: &[u8; 32]) -> Result<Vec<usize>, Refusal> {
        Ok(self.with(|db| db.prepare_cached("select number from sequence where id = ? and region = ? and collection = 1")?
            .query_map(params![&id[..], region + 1], |r| r.get(0))?.collect())?)
    }

    /// Reads a sequence of either collection into `out`.
    fn read(&self, region: usize, collection: usize, number: usize, out: &mut Vec<u8>) {
        let apart = match collection {
            VOUCHERS => return self.vouchers[region].read(number, out),
            SET_ASIDE => &self.set_aside,
            FROM_READS => &self.reads,
            GENBANK => &self.genbank,
            GENBANK_SETS => &self.genbank_sets,
            _ => return self.samples[region].read(number, out),
        };
        apart.as_ref().expect("the edition holds them")[region].read(number, out);
    }

    /// The public sequences near this one, and those too far down the list to be lined up, as differences and number.
    /// In ITS, a long gap or a repeat can hide how close two sequences are, so all within 10% are lined up to find those within `limit`.
    /// 18S and 28S vary so little that this would be much of a region. There, plain differences say which are within `limit`,
    /// and only the closest `most` are lined up and scored.
    fn samples_close(&self, region: usize, wanted: Wanted, q: &[u8], ends: u8, limit: f64, most: usize) -> (Vec<Close>, Vec<(usize, usize)>) {
        if region < ITS {
            return (search_adjusted_shelves(&self.samples[region], wanted, q, ends, limit), Vec::new());
        }
        self.scored(region, SAMPLES, q, search_shelves(&self.samples[region], wanted, q, ends, limit, most))
    }

    /// The closest matches of a plain search with their adjusted scores, and the rest as differences and number.
    fn scored(&self, region: usize, collection: usize, q: &[u8], near: Matches) -> (Vec<Close>, Vec<(usize, usize)>) {
        let mut t = Vec::new();
        let close = near.hits.into_iter().map(|mut hit| {
            self.read(region, collection, hit.id, &mut t);
            let score = adjust(q, &t, &mut hit.alignment);
            Close { hit, score }
        }).collect();
        (close, near.rest)
    }

    /// A search that leaves shelves out still says all about the sequence that was pasted and about those of the specimens it found.
    fn add_unseen(&self, region: usize, wanted: Wanted, q: &[u8], vouchers: &[Close], samples: &mut Vec<Close>) -> Result<(), Refusal> {
        if (0..self.shelves.len()).all(|i| wanted >> i & 1 == 1) {
            return Ok(());
        }
        let mut looked_up = HashSet::new();
        let own = align(q, 0, q, 0, 0, 0).expect("a sequence lines up with itself");
        let ids = vouchers.iter().map(|c| {
            let mut t = Vec::new();
            self.read(region, VOUCHERS, c.hit.id, &mut t);
            (identify(&dna::to_string(&t)), &c.hit.alignment)
        });
        for (id, alignment) in std::iter::once((identify(&dna::to_string(q)), &own)).chain(ids) {
            if !looked_up.insert(id) {
                continue;
            }
            for number in self.unseen(region, wanted, &id)? {
                let (mut alignment, mut t) = (alignment.clone(), Vec::new());
                self.read(region, SAMPLES, number, &mut t);
                let score = adjust(q, &t, &mut alignment);
                samples.push(Close { hit: Hit { id: number, open: self.samples[region].open_ends(number), length: t.len(), alignment }, score });
            }
        }
        Ok(())
    }

    fn find_in(&self, region: usize, wanted: Wanted, q: &[u8], ends: u8, limit: f64, only: Option<&narrow::Fits>) -> Result<Near, Refusal> {
        let (mut vouchers, samples) = std::thread::scope(|scope| {
            let samples = scope.spawn(|| self.samples_close(region, wanted, q, ends, limit, if only.is_some() { usize::MAX } else { MOST_LISTED }));
            (self.specimens_close(region, q, ends, limit), samples.join().expect("a search does not fail"))
        });
        let (mut samples, far) = samples;
        if region < ITS {
            self.recent.keep(region, wanted, q, ends, limit, || samples.iter().map(|c| distances::Seen::new(c.score.edits, c.score.scored, c.hit.id)).collect());
        }
        self.add_unseen(region, wanted, q, &vouchers, &mut samples)?;
        if let Some(only) = only {
            self.keep_fitting(region, q, only, &mut vouchers, &mut samples)?;
        }
        samples.sort_by_cached_key(|c| (c.score.edits, c.hit.alignment.edits, c.hit.alignment.compatible, c.hit.open != 0, c.hit.id));
        let rest = samples.split_off(MOST_LISTED.min(samples.len())).into_iter().map(|c| (c.hit.id, c.score.edits)).chain(far.into_iter().map(|(edits, id)| (id, edits))).collect();
        let found = |collection: usize| move |c: Close| Found { collection, hit: c.hit, score: c.score };
        Ok(Near { found: vouchers.into_iter().map(found(VOUCHERS)).chain(samples.into_iter().map(found(SAMPLES))).collect(), rest })
    }

    /// The same, with what MycoMap set aside and was read more than once.
    fn find_all(&self, region: usize, wanted: Wanted, q: &[u8], ends: u8, limit: f64, only: Option<&narrow::Fits>) -> Result<Near, Refusal> {
        let mut near = self.find_in(region, wanted, q, ends, limit, only)?;
        near.found.extend(self.aside_repeated(region, wanted, q, ends, limit, only)?.into_iter().map(|c| Found { collection: SET_ASIDE, hit: c.hit, score: c.score }));
        Ok(near)
    }

    /// Cuts a sequence into ITS1 and ITS2 and finds every sequence within `limit` of each, by adjusted identity.
    pub fn find(&self, bases: &str, limit: f64, asked: Omit) -> Result<Value, Refusal> {
        self.find_fitting(bases, limit, self.wanted(self.leaves(asked)), None, asked)
    }

    /// The same, with only the regions, samples and specimens that fit, when some are asked for.
    fn find_fitting(&self, bases: &str, limit: f64, wanted: Wanted, only: Option<&narrow::Fits>, asked: Omit) -> Result<Value, Refusal> {
        let looked_at = |region: usize| only.is_none_or(|o| o.looks_at(region));
        let s = Self::parse(bases)?;
        let placed = self.placed(&s);
        let turned = dna::reverse_complement(&s);
        let mut pieces = Vec::new();
        if placed.pieces.is_empty() {
            // No boundary found: try the whole sequence, both ways round, against both regions.
            let ends = (LEFT_OPEN | RIGHT_OPEN) * (1 + OVERRUNS);
            for region in (0..ALL).filter(|r| self.has(*r) && looked_at(*r)) {
                let (one, two) = (self.find_all(region, wanted, &s, ends, limit, only)?, self.find_all(region, wanted, &turned, ends, limit, only)?);
                let (q, found) = if two.found.len() + two.rest.len() > one.found.len() + one.rest.len() { (&turned, two) } else { (&s, one) };
                let mut piece = self.piece(region, q, 0, ["open", "open"], found, only)?;
                self.add_apart(&mut piece, region, q, ends, limit, only, asked)?;
                pieces.push(piece);
            }
        } else {
            let s = if placed.reversed { &turned } else { &s };
            for p in &placed.pieces {
                let (region, q) = (number_of(p), &s[p.start..p.end]);
                if !looked_at(region) {
                    continue;
                }
                let found = self.find_all(region, wanted, q, open_ends(p.left, p.right), limit, only)?;
                let mut piece = self.piece(region, q, p.start, [edge(p.left), edge(p.right)], found, only)?;
                self.add_apart(&mut piece, region, q, open_ends(p.left, p.right), limit, only, asked)?;
                pieces.push(piece);
            }
        }
        // Whether likely errors were left out. Those that a specimen has, or that were pasted, are always there.
        let hidden = only.map_or(self.flags_errors && !self.looks_at_shelf(wanted, LIKELY_ERRORS), |o| o.leave().errors);
        let no_others = only.map_or(!self.looks_at_shelf(wanted, OTHER), |o| o.leave().others);
        Ok(json!({"length": s.len(), "status": placed.status, "reversed": placed.reversed, "likely_errors": if hidden { "hide" } else { "show" }, "non_fungi": if no_others { "hide" } else { "show" }, "pieces": pieces}))
    }

    /// The lists of their own that a search asked for: what MycoMap's curators set aside, and GenBank.
    fn add_apart(&self, piece: &mut Value, region: usize, q: &[u8], ends: u8, limit: f64, only: Option<&narrow::Fits>, asked: Omit) -> Result<(), Refusal> {
        if asked.set_aside {
            piece["set_aside"] = self.aside_near(region, q, ends, limit, only)?;
        }
        if asked.genbank {
            piece["genbank"] = self.genbank_near(region, q, ends, limit)?;
        }
        Ok(())
    }

    /// The matches of one region. A sequence held by both collections is one match.
    fn piece(&self, region: usize, q: &[u8], start: usize, edges: [&str; 2], near: Near, only: Option<&narrow::Fits>) -> Result<Value, Refusal> {
        let mut order: Vec<[u8; 32]> = Vec::new();
        // By ID: its numbers in each collection, the match and the bases.
        let mut merged: HashMap<[u8; 32], ([Vec<usize>; 2], Found, String)> = HashMap::new();
        let mut t = Vec::new();
        for f in near.found {
            self.read(region, f.collection, f.hit.id, &mut t);
            let bases = dna::to_string(&t);
            let id = identify(&bases);
            // What was set aside is no find of a sample or a specimen. It comes last, so it only adds a sequence that neither has.
            let aside = f.collection == SET_ASIDE;
            match merged.get_mut(&id) {
                Some(_) if aside => {}
                None => {
                    let mut at = [Vec::new(), Vec::new()];
                    if !aside {
                        at[f.collection].push(f.hit.id);
                    }
                    order.push(id);
                    merged.insert(id, (at, f, bases));
                }
                Some(was) => {
                    // The same bases can be whole in one record and cut short in another, in either collection. All of them
                    // count, and the whole one says more.
                    was.0[f.collection].push(f.hit.id);
                    if f.hit.open < was.1.hit.open {
                        was.1 = f;
                    }
                }
            }
        }
        // A specimen's sequence can also be one of the public matches too far down to be lined up. It still counts once.
        let mut both = 0;
        if !near.rest.is_empty() {
            for (id, (at, ..)) in merged.iter_mut().filter(|m| m.1.0[SAMPLES].is_empty()) {
                let number: Option<usize> = self.with(|db| db.prepare_cached("select number from sequence where id = ? and region = ? and collection = 1")?
                    .query_row(params![&id[..], region + 1], |r| r.get(0)).optional())?;
                if let Some(n) = number.filter(|n| near.rest.contains_key(n)) {
                    at[SAMPLES].push(n);
                    both += 1;
                }
            }
        }
        let total = order.len() + near.rest.len() - both;
        order.sort_by_key(|id| {
            let (a, score) = (&merged[id].1.hit.alignment, &merged[id].1.score);
            (score.edits, a.edits, a.compatible, std::cmp::Reverse(score.scored), *id)
        });
        let (mut matches, mut sum) = (Vec::new(), Tally::new(self));
        // Every sample found up to each number of differences, counted once however many of the matches it holds.
        let (mut within, mut counted) = (Vec::new(), vec![false; self.sampled.len()]);
        order.truncate(MOST_LISTED);
        for (i, id) in order.iter().enumerate() {
            let (at, f, bases) = &merged[id];
            let (a, score) = (&f.hit.alignment, &f.score);
            // = same, ~ fits an ambiguity code, X changed, + only in the pasted sequence, - only in the match. x, > and < are the last
            // three where they don't count: repeats, and the rest of a gap that is counted once.
            let ops: String = a.ops.iter().zip(&score.counts).map(|(o, counts)| match (o, counts) {
                (Op::Same, _) => '=', (Op::Compatible, _) => '~',
                (Op::Changed, true) => 'X', (Op::OnlyQuery, true) => '+', (Op::OnlyTarget, true) => '-',
                (Op::Changed, false) => 'x', (Op::OnlyQuery, false) => '>', (Op::OnlyTarget, false) => '<',
            }).collect();
            let sample = at[SAMPLES].first().copied();
            let samples = sample.map_or(Ok(Vec::new()), |n| self.samples_with(region, n))?;
            let one_sample = samples.len() == 1;
            let samples: Vec<_> = samples.into_iter().filter(|s| only.is_none_or(|o| o.sample(&self.sampled[s.0]))).collect();
            let mut here = Tally::new(self);
            for (n, _) in &samples {
                here.add(&self.sampled[*n]);
                if !std::mem::replace(&mut counted[*n], true) {
                    sum.add(&self.sampled[*n]);
                }
            }
            if order.get(i + 1).is_none_or(|next| merged[next].1.score.edits != score.edits) {
                within.push(json!({"differences": score.edits, "samples": sum.samples, "studies": sum.studies(),
                    "materials": most_first(&sum.materials).iter().map(|(m, n)| json!([self.materials[*m], n])).collect::<Vec<_>>()}));
            }
            let mut vouchers: Vec<Value> = Vec::new();
            for n in &at[VOUCHERS] {
                vouchers.extend(self.with(|db| records_of(db, region, *n))?.iter().filter(|r| only.is_none_or(|o| o.record(r))).map(brief));
            }
            matches.push(json!({
                "id": hex(id), "complete": f.hit.open == 0, "differences": score.edits, "compared": score.scored, "all_differences": a.edits, "ambiguous": a.compatible,
                "query_start": a.q_start, "match_start": a.t_start, "alignment": ops, "bases": bases,
                "samples": here.samples, "studies": here.studies(), "one_sample": one_sample, "likely_error": if f.hit.open == 0 { self.flagged(region, sample)? } else { Value::Null }, "fungal": self.fungal(region, sample)?, "group": self.group(region, sample), "places": most_first(&here.places).into_iter().map(|(p, n)| json!([self.places[p].0, self.places[p].1, n])).collect::<Vec<_>>(),
                "materials": most_first(&here.materials).iter().take(MOST_MATERIALS).map(|m| &self.materials[m.0]).collect::<Vec<_>>(), "vouchers": Value::Array(vouchers),
                "set_aside": self.aside_brief(region, id)?,
            }));
        }
        Ok(json!({"region": REGIONS[region], "start": start, "left": edges[0], "right": edges[1], "bases": dna::to_string(q), "total": total,
            "checked": self.checked_among(region, only), "within": within, "matches": matches}))
    }

    /// The samples that hold any of some sequences, given with their regions, each counted once however many of them it holds.
    /// Beside them, how many samples have reads of any of the regions `among`.
    pub fn together(&self, among: &[usize], sequences: &[(usize, String)]) -> Result<Value, Refusal> {
        let mut sum = Tally::new(self);
        self.holding(sequences)?.keys().for_each(|n| sum.add(&self.sampled[*n]));
        let mut all = Tally::new(self);
        self.sampled.iter().filter(|s| among.iter().any(|r| s.reads[*r] > 0)).for_each(|s| all.add(s));
        Ok(json!({"regions": among.iter().map(|r| REGIONS[*r]).collect::<Vec<_>>(), "sequences": sequences.len(), "checked": {"samples": all.samples, "studies": all.studies()}, "samples": sum.samples, "studies": sum.studies(),
            "places": most_first(&sum.places).into_iter().map(|(p, n)| json!([self.places[p].0, self.places[p].1, n])).collect::<Vec<_>>(),
            "materials": most_first(&sum.materials).iter().map(|(m, n)| json!([self.materials[*m], n])).collect::<Vec<_>>()}))
    }

    /// The samples that hold any of some sequences, by number, with all their reads of them.
    fn holding(&self, sequences: &[(usize, String)]) -> Result<BTreeMap<usize, i64>, Refusal> {
        let mut numbers = Vec::new();
        for (region, id) in sequences {
            let whole = parse_id(id).filter(|i| i.len() == 64).ok_or_else(|| Refusal::Bad("ids are whole sequence IDs of 64 characters".into()))?;
            // The same bases can be there whole and cut short. A search counts the whole one, and so does this.
            let number: Option<usize> = self.with(|db| db.prepare_cached("select number from sequence where id = ? and region = ? and collection = ? order by open_ends limit 1")?
                .query_row(params![unhex(&whole), region + 1, SAMPLES], |r| r.get(0)).optional())?;
            numbers.extend(number.map(|n| (*region, n)));
        }
        self.holding_numbers(&numbers)
    }

    /// The same for public sequences by region and number.
    fn holding_numbers(&self, sequences: &[(usize, usize)]) -> Result<BTreeMap<usize, i64>, Refusal> {
        // A common species has tens of thousands of sequences.
        let parts = in_parts(sequences, 500, |part| {
            let mut found: HashMap<usize, i64> = HashMap::new();
            for &(region, number) in part {
                for (n, reads) in self.samples_with(region, number)? {
                    *found.entry(n).or_default() += reads;
                }
            }
            Ok(found)
        }).into_iter().collect::<Result<Vec<_>, Refusal>>()?;
        let mut found = BTreeMap::new();
        for (n, reads) in parts.into_iter().flatten() {
            *found.entry(n).or_default() += reads;
        }
        Ok(found)
    }

    /// Each find of some sequences, for a map: the samples that hold any of them, by column, and the spots of the given records.
    /// A record's spot is the one its source shows the public, rounded; `approximate` marks those whose true one is private.
    pub fn finds(&self, sequences: &[(usize, String)], records: &[&str]) -> Result<Value, Refusal> {
        self.told(&self.holding(sequences)?, records)
    }

    fn told(&self, found: &BTreeMap<usize, i64>, records: &[&str]) -> Result<Value, Refusal> {
        let samples: Vec<&Sample> = found.keys().map(|n| &self.sampled[*n]).collect();
        let mut columns = self.columns(&samples);
        columns.insert("id".into(), json!({"values": samples.iter().map(|s| &s.id).collect::<Vec<_>>(), "at": (0..samples.len()).collect::<Vec<_>>()}));
        let (titles, spots) = self.with(|db| {
            let mut title = db.prepare_cached("select json_extract(facts, '$.title') from study where id = ?")?;
            let mut titles = Map::new();
            for study in samples.iter().map(|s| &self.studied[s.study]).collect::<std::collections::BTreeSet<_>>() {
                titles.insert(study.clone(), title.query_row([study], |r| r.get::<_, Option<String>>(0)).optional()?.flatten().into());
            }
            let mut one = db.prepare_cached("select facts from record where id = ?")?;
            let mut spots = Map::new();
            for id in records {
                let Some(text) = one.query_row([id], |r| r.get::<_, String>(0)).optional()? else { continue };
                let mut facts: Map<String, Value> = serde_json::from_str(&text).expect("facts are JSON");
                facts.retain(|k, _| ["map", "approximate", "collected"].contains(&k.as_str()));
                spots.insert((*id).to_owned(), facts.into());
            }
            Ok((titles, spots))
        })?;
        Ok(json!({"reads": found.values().collect::<Vec<_>>(), "columns": columns, "studies": titles, "records": spots}))
    }

    // ------------------------------------------------------------ one sequence

    /// Which sequence an ID means. The same bases can stand for two regions, such as V5 and the short V5 inside it. Then the caller's
    /// region decides, or else the one with the most samples.
    fn look_up(&self, id: &str, region: Option<usize>) -> Result<([u8; 32], usize, Vec<(usize, usize, u8)>), Refusal> {
        let id = parse_id(id).ok_or_else(|| Refusal::Bad("an ID is DM and 12 characters, or the first 12 to 64 characters of the sequence's SHA-256".into()))?;
        let low = unhex(&format!("{id:0<64}"));
        let high = unhex(&format!("{id:f<64}"));
        type Row = (Vec<u8>, usize, usize, usize, u8);
        let rows: Vec<Row> = self.with(|db| {
            db.prepare_cached("select id, region, collection, number, open_ends from sequence where id between ? and ? order by id, region, collection desc, open_ends")?
                .query_map(params![low, high], |r| Ok((r.get(0)?, r.get::<_, usize>(1)? - 1, r.get(2)?, r.get(3)?, r.get(4)?)))?.collect()
        })?;
        let mut rows: Vec<Row> = rows.into_iter().filter(|r| region.is_none_or(|x| x == r.1)).collect();
        if rows.is_empty() {
            rows = self.find_genbank(&low, &high, region)?;
        }
        if rows.is_empty() {
            rows = self.find_reads(&low, &high, region)?.into_iter().map(|(id, region, number, open)| (id, region, FROM_READS, number, open)).collect();
        }
        if rows.is_empty() {
            rows = self.find_aside(&low, &high, region)?.into_iter().map(|(id, region, number, open)| (id, region, SET_ASIDE, number, open)).collect();
        }
        let ids: Vec<String> = rows.iter().map(|r| hex(&r.0)).collect::<std::collections::BTreeSet<_>>().into_iter().collect();
        match ids.len() {
            0 => Err(Refusal::Missing("no sequence in this edition has that ID".into())),
            1 => {
                // The region it was found in most plainly: public samples first.
                let mut regions: Vec<(usize, usize)> = rows.iter().filter(|r| r.2 == SAMPLES).map(|r| (r.1, r.3)).collect();
                regions.dedup_by_key(|r| r.0);
                let first = match regions[..] {
                    [] => rows[0].1,
                    [(only, _)] => only,
                    _ => {
                        let mut best = (regions[0].0, -1);
                        for &(region, number) in &regions {
                            let samples = self.with(|db| db.prepare_cached("select samples from summary where region = ? and number = ?")?
                                .query_row(params![region + 1, number], |r| r.get::<_, i64>(0)).optional())?.unwrap_or(0);
                            if samples > best.1 { best = (region, samples); }
                        }
                        best.0
                    }
                };
                let at = rows.iter().filter(|r| r.1 == first).map(|r| (r.2, r.3, r.4)).collect();
                Ok((rows[0].0.clone().try_into().expect("32 bytes"), first, at))
            }
            _ => Err(Refusal::Several(ids.into_iter().take(20).collect())),
        }
    }

    /// Everything its page shows. Without `relatives` it leaves out what needs a search of all sequences, which takes seconds for a common one.
    pub fn sequence(&self, id: &str, region: Option<usize>, relatives: bool) -> Result<Value, Refusal> {
        let (id, region, at) = self.look_up(id, region)?;
        let (collection, number, _) = at[0];
        let open = at.iter().map(|a| a.2).min().unwrap_or(0);
        let mut bases = Vec::new();
        self.read(region, collection, number, &mut bases);
        let length = bases.len();
        let in_samples = at.iter().find(|a| a.0 == SAMPLES).map(|a| a.1);

        let samples = in_samples.map_or(Ok(Vec::new()), |n| self.found_in(region, n))?;
        let [reads, negatives, mocks] = match in_samples {
            Some(n) => self.with(|db| db.prepare_cached("select reads, negatives, mocks from summary where region = ? and number = ?")?
                .query_row(params![region + 1, n], |r| Ok([r.get::<_, i64>(0)?, r.get(1)?, r.get(2)?])))?,
            None => [0; 3],
        };

        // Records with exactly these bases, cut at both boundaries. A page about a partial copy lists the records it comes from.
        let mut vouchers = Vec::new();
        for (_, n, o) in at.iter().filter(|a| a.0 == VOUCHERS) {
            if *o == 0 || open != 0 {
                vouchers.extend(self.with(|db| records_of(db, region, *n))?);
            }
        }
        vouchers.sort_by_key(|r| (marks(r) & NAMED == 0, marks(r) & TYPE == 0));

        let exact = vouchers.iter().filter(|r| marks(r) & NAMED != 0).filter_map(|r| r["name"].as_str().map(str::to_owned)).collect();
        let near = self.near(region, &bases, open, &exact)?;
        let (linked, set_aside) = (self.linked(region, &id, &bases, open)?, self.aside_with(region, &id, &vouchers)?);
        let genbank = self.genbank_with(region, &id, genbank::MOST_RECORDS)?;
        let similar = relatives.then(|| self.similar(region, &bases, open, &id, &samples)).transpose()?.map_or((Value::Null, Value::Null), |(list, errors)| (list, errors.into()));
        let studies = self.studies_of(&samples)?;
        let (institutions, not_stated) = self.count_institutions(&samples);
        let first = self.describe(region, &samples[..samples.len().min(FIRST_SAMPLES)])?;
        let also: Vec<usize> = self.with(|db| db.prepare_cached("select distinct region - 1 from sequence where id = ? and collection = 1 and region <> ? order by region")?
            .query_map(params![&id[..], region + 1], |r| r.get(0))?.collect())?;
        Ok(json!({
            "also_in": also.into_iter().map(|r| REGIONS[r]).collect::<Vec<_>>(),
            "id": hex(&id), "edition": self.name(), "region": REGIONS[region], "length": length, "complete": open == 0,
            "fungal": self.fungal(region, in_samples)?,
            "group": self.group(region, in_samples),
            "open_ends": [open & 1 != 0, open & 2 != 0], "bases": dna::to_string(&bases),
            "counts": {"samples": samples.len(), "samples_checked": self.checked[region].0, "studies": count_studies(samples.iter().map(|s| s.sample)),
                "institutions": institutions, "studies_without_institution": not_stated, "reads": reads},
            "checks": {
                "negative_controls": negatives, "mock_communities": mocks, "possible_copying_error": similar.1,
                "likely_error": if open == 0 { self.likely_error(region, in_samples)? } else { Value::Null },
                "chimera": if open == 0 && in_samples.is_some() { self.chimera(region, &id, &samples, &vouchers) } else { Value::Null }, "known_contaminant": Value::Null,
            },
            "ecology": if open == 0 && in_samples.is_some() { self.ecology(region, &id) } else { Value::Null },
            "samples": first, "studies": studies,
            "vouchers": self.with(|db| vouchers.iter().map(|r| {
                let mut told = plain(r);
                told["likely_carryover"] = (linked::something_else(r) && is_carryover(db, r)?).into();
                Ok(told)
            }).collect::<rusqlite::Result<Vec<_>>>())?,
            "linked": linked, "set_aside": set_aside, "only_set_aside": collection == SET_ASIDE,
            "genbank": genbank, "only_genbank": matches!(collection, GENBANK | GENBANK_SETS),
            "specimen_reads": self.reads_with(region, &id)?, "only_specimen_reads": collection == FROM_READS,
            "nearest_vouchers": near.0, "nearest_type": near.1, "similar": similar.0,
        }))
    }

    /// Whether a public sequence is "fungal", "not fungal" or "unclear", by the named references it is closest to. Null when the edition can't say.
    fn fungal(&self, region: usize, number: Option<usize>) -> Result<Value, Refusal> {
        if region < ITS {
            return Ok(self.group(region, number).as_str().map_or(Value::Null, |g| FUNGAL[match g { "fungus" => 0, "unclear" => 1, _ => 2 }].into()));
        }
        let Some(number) = number.filter(|_| self.says_fungal) else { return Ok(Value::Null) };
        let mark: Option<usize> = self.with(|db| db.prepare_cached("select mark from fungal where region = ? and number = ?")?.query_row(params![region + 1, number], |r| r.get(0)).optional())?;
        Ok(mark.and_then(|m| FUNGAL.get(m.wrapping_sub(1))).map_or(Value::Null, |m| (*m).into()))
    }

    /// The likely group of a public sequence of ITS, such as "fungus", "plant" or "nematode". Null for 18S and 28S, and when the edition can't say.
    fn group(&self, region: usize, number: Option<usize>) -> Value {
        let (Some((names, marks)), Some(number)) = (self.kinds.as_ref().filter(|_| region < ITS), number) else { return Value::Null };
        marks[region].get(number / MAX_SEQUENCES).and_then(|part| part.get(number % MAX_SEQUENCES)).and_then(|g| names.get(*g as usize)).map_or(Value::Null, |n| n.as_str().into())
    }

    /// Whether a public sequence is probably a one-base machine error: false, or its copies and the far commoner sequence one base away.
    /// Null when the edition can't say, as for a sequence that is in no public sample.
    fn likely_error(&self, region: usize, number: Option<usize>) -> Result<Value, Refusal> {
        let Some(number) = number.filter(|_| self.flags_errors && region < ITS) else { return Ok(Value::Null) };
        let found = self.with(|db| db.prepare_cached("select copies, neighbour, neighbour_copies from likely_error where region = ? and number = ?")?
            .query_row(params![region + 1, number], |r| Ok(json!({"reads": r.get::<_, i64>(0)?, "neighbour": hex(&r.get::<_, Vec<u8>>(1)?), "neighbour_reads": r.get::<_, i64>(2)?}))).optional())?;
        Ok(found.unwrap_or(Value::Bool(false)))
    }

    /// Whether two commoner sequences of its samples could have been joined to make a public sequence (chimeras/README.md), with the numbers behind it.
    /// Null when the edition can't say. The page works without it, so a failure is only noted.
    fn chimera(&self, region: usize, id: &[u8; 32], samples: &[InSample], vouchers: &[Value]) -> Value {
        if !self.has_chimeras || region >= ITS {
            return Value::Null;
        }
        let answer = self.with(|db| {
            let mut has_page = db.prepare_cached("select exists (select 1 from sequence where id between ? and ? and region = ? and collection = 1)")?;
            // A parent that is not in the edition has no page, so it can't be a link.
            let mut parent = |id: &[u8], reads: i64| -> rusqlite::Result<Value> {
                let page: bool = has_page.query_row(params![[id, &[0; 16]].concat(), [id, &[255; 16]].concat(), region + 1], |r| r.get(0))?;
                Ok(json!({"id": hex(id), "reads": reads, "has_page": page}))
            };
            let row = db.prepare_cached("select studies, explained, without_parents, run, copies, edits, left_parent, right_parent, left_copies, right_copies, join_from, join_to, copy_of
                    from chi.chimera where region = ? and id = ?")?.query_row(params![region + 1, &id[..16]], |r| {
                let (left, right, copy_of): (Vec<u8>, Vec<u8>, Option<Vec<u8>>) = (r.get(6)?, r.get(7)?, r.get(12)?);
                Ok((r.get::<_, i64>(2)?, json!({"studies": r.get::<_, i64>(0)?, "explained": r.get::<_, i64>(1)?, "without_parents": r.get::<_, i64>(2)?, "run": r.get::<_, String>(3)?,
                    "reads": r.get::<_, i64>(4)?, "edits": r.get::<_, i64>(5)?, "parents": [parent(&left, r.get(8)?)?, parent(&right, r.get(9)?)?],
                    "join": [r.get::<_, i64>(10)?, r.get::<_, i64>(11)?], "copy_of": copy_of.map(|c| hex(&c))})))
            }).optional()?;
            if row.is_some() {
                return Ok((row, false));
            }
            // Nearly every raw Nanopore read is unique, so there are no copies to compare and those runs were not tested.
            let mut nanopore = db.prepare_cached("select facts ->> 'instrument' from sample where number = ?")?;
            for s in samples {
                let instrument: Option<String> = nanopore.query_row([s.number], |r| r.get(0))?;
                if !instrument.is_some_and(|i| NANOPORE.iter().any(|n| i.contains(n))) {
                    return Ok((None, false));
                }
            }
            Ok((None, true))
        });
        match answer {
            Ok((Some((without_parents, mut said)), _)) => {
                let specimens = vouchers.iter().filter(|v| v["source"] == "mycomap" && v["flags"].as_str().unwrap_or("").is_empty())
                    .map(|v| ["specimen", "observation", "id"].iter().find_map(|k| v[k].as_str())).collect::<HashSet<_>>().len();
                said["specimens"] = specimens.into();
                said["result"] = match (specimens, without_parents) {
                    (2.., _) => "matches specimens",
                    (_, 0) => "suspected",
                    (_, 1) => "disputed",
                    _ => "seen without parents",
                }.into();
                said
            }
            Ok((None, untested)) => json!({"result": if untested { "not testable" } else { "not flagged" }}),
            Err(e) => {
                eprintln!("chimeras.sqlite: {e}");
                Value::Null
            }
        }
    }

    /// Where a public sequence stands out, and apart from that the lifestyle predicted from its closest relatives (site/edition/ecology.py).
    /// Null when the edition can't say, as for a sequence that fewer than five studies found. The page works without it, so a failure is only noted.
    fn ecology(&self, region: usize, id: &[u8; 32]) -> Value {
        if !self.has_ecology {
            return Value::Null;
        }
        let found = self.with(|db| {
            let facts: Option<String> = db.prepare_cached("select facts from eco.ecology where region = ? and id = ?")?.query_row(params![region + 1, &id[..16]], |r| r.get(0)).optional()?;
            let sampled: Vec<(String, String, i64)> = db.prepare_cached("select kind, class, studies from eco.ecology_sampled where region = ? order by kind, position")?
                .query_map([region + 1], |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?)))?.collect::<Result<_, _>>()?;
            Ok((facts, sampled))
        });
        let (facts, sampled) = match found {
            Ok((Some(facts), sampled)) => (serde_json::from_str::<Value>(&facts).unwrap_or(Value::Null), sampled),
            Ok((None, _)) => return Value::Null,
            Err(e) => {
                eprintln!("ecology.sqlite: {e}");
                return Value::Null;
            }
        };
        if facts.is_null() {
            return Value::Null;
        }
        // For the few sequences that nearly every study found, the model expects more studies than sampled a rare class. No more than all of them can.
        let usual = |n: &Value, sampled: i64| if n.as_f64().is_some_and(|n| n > sampled as f64) { json!(sampled as f64) } else { n.clone() };
        let of = |kind: &str| -> Value {
            let Some(counts) = facts[kind].as_array() else { return Value::Null };
            sampled.iter().filter(|s| s.0 == kind).zip(counts)
                .map(|((_, class, studies), n)| json!({"name": class, "studies": n[0], "studies_sampled": studies, "usual": usual(&n[1], *studies), "stands_out": facts["stands_out"][class]})).collect()
        };
        json!({"studies": facts["studies"], "material": of("material"), "habitat": of("habitat"), "may_not_be_a_fungus": facts["may_not_be_a_fungus"], "predicted": facts["predicted"]})
    }

    /// The same for a list, as yes, no or null.
    fn flagged(&self, region: usize, number: Option<usize>) -> Result<Value, Refusal> {
        Ok(match self.likely_error(region, number)? {
            Value::Object(_) => true.into(),
            other => other,
        })
    }

    /// The closest names on specimens without exactly these bases, and the closest type record, looking up to 20% away.
    /// `exact` holds the names of the specimens that do have them: a name is listed once, at its closest.
    fn near(&self, region: usize, bases: &[u8], open: u8, exact: &HashSet<String>) -> Result<(Vec<Value>, Value), Refusal> {
        // Partial vouchers count too, so widen the search first; beyond 10% only complete ones are compared, one by one.
        let mut answer = (Vec::new(), Value::Null);
        for difference in [0.03, 0.1] {
            let hits = self.specimens_near(region, bases, open, difference).iter().map(|h| Neighbour::new(h.id, &h.alignment)).collect();
            answer = self.names_among(region, bases.len(), hits, exact)?;
            if answer.0.len() >= ENOUGH_NAMES && !answer.1.is_null() {
                return Ok(answer);
            }
        }
        if open != 0 {
            return Ok(answer);
        }
        let holds = |id: usize, mark: i64| self.marked(region, id, mark);
        let widest = bases.len() / 5;
        if answer.0.len() < ENOUGH_NAMES {
            let far = self.names_among(region, bases.len(), self.far(region, bases, widest, |id| holds(id, NAMED)), exact)?.0;
            let known: HashSet<String> = answer.0.iter().map(|n| n["name"].to_string()).collect();
            answer.0.extend(far.into_iter().filter(|n| !known.contains(&n["name"].to_string())));
            answer.0.truncate(MOST_NAMES);
        }
        if answer.1.is_null() {
            answer.1 = self.names_among(region, bases.len(), self.far(region, bases, widest, |id| holds(id, TYPE)), exact)?.1;
        }
        Ok(answer)
    }

    /// The closest names in a list of voucher sequences, with how many specimens carry each at its closest, and the closest type record.
    fn names_among(&self, region: usize, length: usize, mut near: Vec<Neighbour>, exact: &HashSet<String>) -> Result<(Vec<Value>, Value), Refusal> {
        near.sort_by(|a, b| (a.edits * b.compared).cmp(&(b.edits * a.compared)).then(a.id.cmp(&b.id)));
        let holds = |id: usize, mark: i64| self.marked(region, id, mark);
        let (mut names, mut kind, mut kind_at): (Vec<Name>, _, _) = (Vec::new(), Value::Null, usize::MAX);
        for n in &near {
            // The last name found may still gain specimens at the same distance.
            let full = names.len() >= MOST_NAMES && names.last().is_some_and(|l| l.edits != n.edits);
            if !(holds(n.id, NAMED) && !full || kind.is_null() && holds(n.id, TYPE)) {
                continue;
            }
            for r in self.with(|db| records_of(db, region, n.id))? {
                let with = |r: &Value| {
                    let mut r = plain(r);
                    r["identity"] = ((1000.0 * (1.0 - n.edits as f64 / n.compared as f64)).round() / 10.0).into();
                    r["differences"] = n.edits.into();
                    r["compared"] = n.compared.into();
                    r["positions"] = n.at.iter().map(|p| (*p).min(length - 1)).collect::<std::collections::BTreeSet<_>>().into_iter().collect::<Vec<_>>().into();
                    r
                };
                // MycoMap holds copies of some GenBank types. GenBank's own record says more about the specimen.
                if marks(&r) & TYPE != 0 && (kind.is_null() || kind_at == n.id && kind["source"] != "genbank" && r["source"] == "genbank") {
                    (kind, kind_at) = (with(&r), n.id);
                }
                let Some(name) = r["name"].as_str().filter(|name| marks(&r) & NAMED != 0 && !exact.contains(*name)) else { continue };
                let specimen = specimen_of(&r).to_owned();
                let place = r["state"].as_str().or(r["country"].as_str()).map(str::to_owned);
                match names.iter().position(|x| x.name == name) {
                    Some(i) => {
                        let x = &mut names[i];
                        if x.edits == n.edits && x.specimens.insert(specimen) {
                            x.places.extend(place);
                        }
                    }
                    None if names.len() < MOST_NAMES => names.push(Name { name: name.to_owned(), edits: n.edits, record: with(&r), specimens: HashSet::from([specimen]), places: place.into_iter().collect() }),
                    None => {}
                }
            }
        }
        let list = names.into_iter().map(|mut n| {
            let mut places: BTreeMap<String, usize> = BTreeMap::new();
            for p in n.places {
                *places.entry(p).or_default() += 1;
            }
            let mut places: Vec<_> = places.into_iter().collect();
            places.sort_by_key(|p| std::cmp::Reverse(p.1));
            n.record["specimens"] = n.specimens.len().into();
            n.record["place_count"] = places.len().into();
            n.record["places"] = places.into_iter().take(4).map(|p| p.0).collect::<Vec<_>>().into();
            n.record
        }).collect();
        Ok((list, kind))
    }

    /// The closest complete voucher sequences up to `k` bases away, by comparing with every one that `wanted` picks.
    fn far(&self, region: usize, bases: &[u8], mut k: usize, wanted: impl Fn(usize) -> bool) -> Vec<Neighbour> {
        let segments = &self.vouchers[region].0;
        let (pattern, mut t) = (Pattern::new(bases), Vec::new());
        let mut best: Vec<(usize, usize)> = Vec::new();
        // Distances up to 31 are quick to measure, so go farther only when nothing is that close.
        let widest = k;
        k = k.min(31);
        loop {
            let lengths = bases.len() - k..bases.len() + k + 1;
            for id in segments.iter().enumerate().flat_map(|(i, s)| s.complete_ids(lengths.clone()).map(move |id| segment::number(i, id))) {
                if !wanted(id) {
                    continue;
                }
                self.read(region, VOUCHERS, id, &mut t);
                if let Some(d) = pattern.distance(&t, k) {
                    best.push((id, d));
                    if best.len() >= 4 * MOST_FAR {
                        best.sort_by_key(|b| b.1);
                        best.truncate(MOST_FAR);
                        k = best[MOST_FAR - 1].1; // nothing farther can still be among the closest
                    }
                }
            }
            if !best.is_empty() || k >= widest {
                break;
            }
            k = widest;
        }
        best.sort_by_key(|b| b.1);
        best.truncate(MOST_FAR);
        best.into_iter().filter_map(|(id, d)| {
            self.read(region, VOUCHERS, id, &mut t);
            align(bases, 0, &t, 0, 0, d.max(1)).map(|a| Neighbour::new(id, &a))
        }).collect()
    }

    /// Sequences of public samples up to three bases away, and in how many samples a neighbour one base away is ten times commoner.
    fn similar(&self, region: usize, bases: &[u8], open: u8, id: &[u8; 32], samples: &[InSample]) -> Result<(Value, usize), Refusal> {
        let mut leave = self.leaves(Omit::default());
        // The relatives of a plant are plants.
        leave.others &= !self.public_numbers(region, id)?.iter().any(|n| Some(self.samples[region].shelf_of(*n)) == self.shelf(OTHER));
        let hits = search_shelves(&self.samples[region], self.wanted(leave), bases, open, 3.0 / bases.len() as f64, usize::MAX).hits;
        let here: HashMap<usize, i64> = samples.iter().map(|s| (s.number, s.reads)).collect();
        let near: Vec<&Hit> = hits.iter().filter(|h| (1..=3).contains(&h.alignment.edits)).collect();
        // A widespread sequence has tens of thousands, and each takes a look at the database.
        let looked_up = in_parts(&near, 500, |part| {
            let (mut list, mut errors, mut t) = (Vec::new(), HashSet::new(), Vec::new());
            for h in part.iter().filter(|h| h.alignment.edits == 1) {
                errors.extend(self.samples_with(region, h.id)?.iter().filter(|s| here.get(&s.0).is_some_and(|n| s.1 >= 10 * n)).map(|s| s.0));
            }
            self.with(|db| {
                let mut one = db.prepare_cached("select studies, samples from summary where region = ? and number = ?")?;
                for h in part {
                    let (studies, in_samples): (usize, usize) = one.query_row(params![region + 1, h.id], |r| Ok((r.get(0)?, r.get(1)?)))?;
                    list.push((studies, in_samples, h.alignment.edits, h.id));
                }
                Ok(())
            })?;
            let mut list: Vec<_> = list.into_iter().map(|(studies, in_samples, edits, number)| {
                self.samples[region].read(number, &mut t);
                (studies, in_samples, edits, identify(&dna::to_string(&t)))
            }).collect();
            list.retain(|x| x.3 != *id);
            Ok::<_, Refusal>((list, errors))
        });
        let (mut list, mut errors) = (Vec::new(), HashSet::new());
        for part in looked_up {
            let (some, wrong) = part?;
            list.extend(some);
            errors.extend(wrong);
        }
        let apart = |edits: usize| near.iter().filter(|h| h.alignment.edits == edits).count();
        list.sort_by_key(|x| (std::cmp::Reverse(x.0), x.2, x.3));
        let nearest: Vec<Value> = list.iter().take(6).map(|(studies, samples, edits, id)| json!({"id": hex(id), "differences": edits, "samples": samples, "studies": studies})).collect();
        Ok((json!({"by_differences": {"1": apart(1), "2": apart(2), "3": apart(3)}, "most_widespread": nearest, "likely_errors": if leave.errors { "hide" } else { "show" }, "non_fungi": if leave.others { "hide" } else { "show" }}), errors.len()))
    }

    /// The numbers of the samples a sequence was found in, and its reads in each.
    fn samples_with(&self, region: usize, number: usize) -> Result<Vec<(usize, i64)>, Refusal> {
        Ok(self.with(|db| db.prepare_cached("select sample, reads from found where region = ? and number = ?")?
            .query_map(params![region + 1, number], |r| Ok((r.get(0)?, r.get(1)?)))?.collect())?)
    }

    /// The samples a sequence was found in, the largest share of the sample's reads first.
    fn found_in(&self, region: usize, number: usize) -> Result<Vec<InSample<'_>>, Refusal> {
        let mut list: Vec<InSample> = self.samples_with(region, number)?.into_iter().map(|(number, reads)| InSample { number, sample: &self.sampled[number], reads }).collect();
        let share = |s: &InSample| s.reads as f64 / s.sample.reads[region].max(1) as f64;
        list.sort_by(|a, b| share(b).total_cmp(&share(a)).then_with(|| a.sample.id.cmp(&b.sample.id)));
        Ok(list)
    }

    /// What is known about samples a sequence was found in, with its reads and their share of the sample's reads of the region.
    fn describe(&self, region: usize, samples: &[InSample]) -> Result<Vec<Value>, Refusal> {
        let texts: Vec<String> = self.with(|db| {
            let mut one = db.prepare_cached("select facts from sample where number = ?")?;
            samples.iter().map(|s| one.query_row([s.number], |r| r.get(0))).collect()
        })?;
        Ok(samples.iter().zip(&texts).map(|(s, text)| {
            let mut facts: Map<String, Value> = serde_json::from_str(text).expect("facts are JSON");
            let of = s.sample.reads[region].max(1);
            REGIONS.iter().for_each(|r| _ = facts.remove(&reads_field(r)));
            facts.insert("reads".into(), s.reads.into());
            facts.insert("region_reads".into(), of.into());
            facts.insert("share".into(), round(s.reads as f64 / of as f64).into());
            Value::Object(facts)
        }).collect())
    }

    /// Every sample a sequence was found in, the largest share of the sample's reads first.
    fn all_samples_of(&self, id: &str, region: Option<usize>) -> Result<(usize, Vec<InSample<'_>>), Refusal> {
        let (_, region, at) = self.look_up(id, region)?;
        Ok((region, at.iter().find(|a| a.0 == SAMPLES).map_or(Ok(Vec::new()), |a| self.found_in(region, a.1))?))
    }

    /// What is known of some samples by column. Each column lists its values, and which of them each sample has.
    fn columns(&self, samples: &[&Sample]) -> Map<String, Value> {
        let column = |of: &dyn Fn(&Sample) -> Option<usize>, value: &dyn Fn(usize) -> Value| {
            let mut used = Listed::new();
            let at: Vec<Option<usize>> = samples.iter().map(|s| of(s).map(|v| used.number(v))).collect();
            json!({"values": used.list.into_iter().map(value).collect::<Vec<_>>(), "at": at})
        };
        let mut columns: Map<String, Value> = SAMPLE_FIELDS.iter().enumerate()
            .map(|(i, f)| ((*f).to_owned(), column(&|s| s.fields[i].map(|v| v as usize), &|v| self.values[i][v].clone()))).collect();
        columns.insert("study".into(), column(&|s| Some(s.study), &|v| self.studied[v].clone().into()));
        columns
    }

    /// The same samples by column: what a page needs of all of them at once.
    pub fn sample_columns(&self, id: &str, region: Option<usize>) -> Result<Value, Refusal> {
        let (region, samples) = self.all_samples_of(id, region)?;
        let columns = self.columns(&samples.iter().map(|s| s.sample).collect::<Vec<_>>());
        let share: Vec<f64> = samples.iter().map(|s| round(s.reads as f64 / s.sample.reads[region].max(1) as f64)).collect();
        Ok(json!({"region": REGIONS[region], "total": samples.len(), "reads": samples.iter().map(|s| s.reads).collect::<Vec<_>>(), "share": share, "columns": columns}))
    }

    /// Some of the same samples in full, by their places in that order.
    pub fn sample_rows(&self, id: &str, region: Option<usize>, wanted: &[usize]) -> Result<Vec<Value>, Refusal> {
        let (region, samples) = self.all_samples_of(id, region)?;
        let some: Option<Vec<InSample>> = wanted.iter().map(|i| samples.get(*i).map(|s| InSample { number: s.number, sample: s.sample, reads: s.reads })).collect();
        self.describe(region, &some.ok_or_else(|| Refusal::Bad(format!("it was found in {} samples, counted from 0", samples.len())))?)
    }

    /// For each word, the places in that order of the samples whose accessions, ecoregion or submitter's own words contain it.
    pub fn samples_saying(&self, id: &str, region: Option<usize>, words: &[&str]) -> Result<Value, Refusal> {
        let samples = self.all_samples_of(id, region)?.1;
        Ok(words.iter().map(|w| {
            let small = w.to_lowercase();
            ((*w).to_owned(), samples.iter().enumerate().filter(|(_, s)| s.sample.words.contains(&small)).map(|(i, _)| i).collect::<Vec<_>>().into())
        }).collect::<Map<String, Value>>().into())
    }

    /// Some of the samples a sequence was found in, the largest share of the sample's reads first, and how many there are in all.
    pub fn samples_of(&self, id: &str, region: Option<usize>, offset: usize, limit: usize) -> Result<(usize, Vec<Value>), Refusal> {
        let (region, samples) = self.all_samples_of(id, region)?;
        let some = &samples[offset.min(samples.len())..offset.saturating_add(limit).min(samples.len())];
        let titles: HashMap<String, Value> = self.studies_of(some)?.into_iter().map(|s| (s["id"].as_str().unwrap_or("").to_owned(), s["title"].clone())).collect();
        let mut rows = self.describe(region, some)?;
        for r in &mut rows {
            r["study_title"] = r["study"].as_str().and_then(|s| titles.get(s)).cloned().unwrap_or(Value::Null);
        }
        Ok((samples.len(), rows))
    }

    fn studies_of(&self, samples: &[InSample]) -> Result<Vec<Value>, Refusal> {
        let ids: std::collections::BTreeSet<&str> = samples.iter().map(|s| self.studied[s.sample.study].as_str()).collect();
        Ok(self.with(|db| {
            let mut one = db.prepare_cached("select facts from study where id = ?")?;
            ids.iter().map(|id| Ok(one.query_row([id], |r| r.get::<_, String>(0)).optional()?.map_or_else(|| json!({"id": id}), |t| serde_json::from_str(&t).expect("facts are JSON")))).collect()
        })?)
    }

    /// What the catalog says of the study with this accession or BioProject.
    fn in_catalog(&self, id: &str) -> Result<&Value, Refusal> {
        let is = |v: &Value| v.as_str().is_some_and(|v| v.eq_ignore_ascii_case(id.trim()));
        self.studies.iter().find(|s| is(&s["id"])).or_else(|| self.studies.iter().find(|s| is(&s["bioproject"])))
            .ok_or_else(|| Refusal::Missing("no study in the catalog has that accession".into()))
    }

    /// The accession of that study.
    pub fn study_id(&self, id: &str) -> Result<&str, Refusal> {
        Ok(self.in_catalog(id)?["id"].as_str().unwrap_or(""))
    }

    /// The study with this accession or BioProject, with its papers and the samples whose sequences have been counted.
    pub fn study(&self, id: &str) -> Result<Value, Refusal> {
        let mut study = self.in_catalog(id)?.clone();
        let id = study["id"].as_str().unwrap_or("").to_owned();
        let known: Option<String> = self.with(|db| db.prepare_cached("select facts from study where id = ?")?.query_row([&id], |r| r.get(0)).optional())?;
        let known: Value = known.map_or(Value::Null, |t| serde_json::from_str(&t).expect("facts are JSON"));
        for field in ["papers", "sample_places"] {
            study[field] = if known[field].is_array() { known[field].clone() } else { json!([]) };
        }
        let samples: Vec<String> = self.with(|db| db.prepare_cached("select facts from sample where study = ? order by number")?.query_map([&id], |r| r.get(0))?.collect())?;
        study["searched"] = samples.iter().map(|t| serde_json::from_str::<Value>(t).expect("facts are JSON")).collect();
        if self.controls.is_object() {
            study["controls"] = self.controls[&id]["samples"].as_array().cloned().unwrap_or_default().into();
        }
        // The same in the answer for either region: the control samples that any sequence is checked against.
        study["checked_against"] = json!({"negative_controls": self.out_of[0]["negative_controls"], "mock_communities": self.out_of[0]["mock_communities"]});
        if self.windows.is_some() {
            // 18S and 28S were read from other samples, so each of their regions has its own controls.
            study["checked_against"]["by_region"] = REGIONS.iter().zip(&self.out_of).filter(|(_, o)| o.is_object())
                .map(|(r, o)| ((*r).to_owned(), json!({"negative_controls": o["negative_controls"], "mock_communities": o["mock_communities"]}))).collect::<serde_json::Map<_, _>>().into();
        }
        study["not_searched"] = self.why_not_searched(&study);
        study["filters"] = match &self.lists {
            Some(l) if l.has_names() => json!(["columns", "names"]),
            Some(_) => json!(["columns"]),
            None => json!([]),
        };
        study["edition"] = self.name().into();
        Ok(study)
    }

    /// Why the samples that the catalog counts and nobody can search are left out. Null when the edition doesn't say, or when every sample is searched.
    /// `waiting` is what no reason covers: samples that were not collected yet, also those a weekly catalog has added since.
    fn why_not_searched(&self, study: &Value) -> Value {
        let left = study["samples"].as_i64().unwrap_or(0) - study["samples_searched"].as_i64().unwrap_or(0);
        if self.not_searched.is_null() || left <= 0 {
            return Value::Null;
        }
        let known = &self.not_searched[study["id"].as_str().unwrap_or("")];
        let mut why = json!({"samples": left, "copies": 0, "copied_from": [], "repeats": 0, "negative": 0, "mock": 0, "unclear": 0, "broken": 0, "unread": 0});
        for (field, value) in known.as_object().into_iter().flatten() {
            why[field] = value.clone();
        }
        let covered: i64 = ["copies", "repeats", "negative", "mock", "unclear", "broken", "unread"].iter().filter_map(|f| why[f].as_i64()).sum();
        if covered > left {
            return Value::Null; // the catalog has changed so much that the reasons no longer add up
        }
        why["waiting"] = (left - covered).into();
        // A study that the catalog doesn't have, such as one from elsewhere, has no page here and so no title.
        why["copied_from"] = why["copied_from"].as_array().into_iter().flatten()
            .map(|c| json!({"study": c[0], "samples": c[1], "title": self.in_catalog(c[0].as_str().unwrap_or("")).map_or(&Value::Null, |s| &s["title"])})).collect();
        why
    }

    /// Adds to a row of `found_row` the reads and runs of the study's own controls that held the sequence. Null if no such control was read.
    pub fn in_own_controls(&self, study: &str, row: &mut Value) {
        let own = &self.controls[study];
        let counts = &own["sequences"][row["id"].as_str().unwrap_or("")];
        for (i, kind) in ["negative", "positive"].iter().enumerate() {
            let read = own["samples"].as_array().is_some_and(|l| l.iter().any(|s| s["kind"] == *kind && s["runs_read"].as_i64() > Some(0)));
            for (j, what) in ["reads", "runs"].iter().enumerate() {
                row[format!("own_{kind}_{what}")] = if read { counts[2 * i + j].as_i64().unwrap_or(0).into() } else { Value::Null };
            }
        }
    }

    /// Some of the repeated sequences found in a study's samples, those with the most reads there first, and how many there are in all.
    /// Each is (region, number, samples there, reads there).
    pub fn found_in_study(&self, study: &str, region: Option<usize>, unflagged: bool, offset: usize, limit: usize) -> Result<(usize, Vec<StudyRow>), Refusal> {
        let row = |r: &rusqlite::Row| Ok((r.get(0)?, r.get(1)?, r.get(2)?, r.get(3)?));
        let from = region.map_or(0, |r| r + 1);
        if unflagged && !self.flags_errors {
            return Err(Refusal::Bad("this edition does not say which sequences are likely errors".into()));
        }
        // Only an edition with flags has the column that `unflagged` asks for.
        let only = if unflagged { "and likely_error = 0" } else { "" };
        if !self.by_study {
            let rows: Vec<StudyRow> = self.with(|db| db.prepare_cached("select region - 1, number, count(*), sum(reads) from found where sample in (select number from sample where study = ?) and ? in (0, region)
                    group by region, number order by sum(reads) desc, region, number")?
                .query_map(params![study, from], row)?.collect())?;
            return Ok((rows.len(), rows.into_iter().skip(offset).take(limit).collect()));
        }
        // The table names a study by its first sample.
        let Some(first) = self.sampled.iter().position(|s| self.studied[s.study] == study) else { return Ok((0, Vec::new())) };
        Ok(self.with(|db| {
            let total = db.prepare_cached(&format!("select count(*) from studied where study = ? and ? in (0, region) {only}"))?.query_row(params![first, from], |r| r.get(0))?;
            let rows = db.prepare_cached(&format!("select region - 1, number, samples, reads from studied where study = ? and ? in (0, region) {only} order by reads desc, region, number limit ? offset ?"))?
                .query_map(params![first, from, limit, offset], row)?.collect::<rusqlite::Result<_>>()?;
            Ok((total, rows))
        })?)
    }

    /// One of those sequences as a row of a list: its ID, how widespread it is, and the name most specimens with exactly these bases carry.
    pub fn found_row(&self, (region, number, samples, reads): StudyRow) -> Result<Value, Refusal> {
        let mut bases = Vec::new();
        self.samples[region].read(number, &mut bases);
        let id = identify(&dna::to_string(&bases));
        let [all_samples, all_studies, negatives, mocks]: [i64; 4] = self.with(|db| db.prepare_cached("select samples, studies, negatives, mocks from summary where region = ? and number = ?")?
            .query_row(params![region + 1, number], |r| Ok([r.get(0)?, r.get(1)?, r.get(2)?, r.get(3)?])))?;
        let vouchers: Vec<usize> = self.with(|db| db.prepare_cached("select number from sequence where id = ? and region = ? and collection = 0 and open_ends = 0")?
            .query_map(params![&id[..], region + 1], |r| r.get(0))?.collect())?;
        // A sequence cut short is never checked for this.
        let whole = self.with(|db| db.prepare_cached("select 1 from sequence where id = ? and region = ? and collection = 1 and open_ends = 0")?.exists(params![&id[..], region + 1]))?;
        let likely_error = if whole { self.flagged(region, Some(number))? } else { Value::Null };
        let mut names: BTreeMap<String, HashSet<String>> = BTreeMap::new();
        for n in vouchers {
            for r in self.with(|db| records_of(db, region, n))? {
                if let Some(name) = r["name"].as_str().filter(|_| marks(&r) & NAMED != 0) {
                    names.entry(name.to_owned()).or_default().insert(specimen_of(&r).to_owned());
                }
            }
        }
        let most = names.iter().max_by_key(|n| (n.1.len(), std::cmp::Reverse(n.0)));
        Ok(json!({"id": hex(&id), "region": REGIONS[region], "length": bases.len(), "samples_here": samples, "reads_here": reads, "samples": all_samples, "studies": all_studies,
            "negative_controls": negatives, "mock_communities": mocks, "likely_error": likely_error, "fungal": self.fungal(region, Some(number))?, "group": self.group(region, Some(number)),
            "specimen_name": most.map(|n| n.0), "specimens": names.values().flatten().collect::<HashSet<_>>().len()}))
    }

    // ------------------------------------------------------------ samples and vouchers

    /// Every sample whose sequences have been counted.
    pub fn samples(&self) -> Vec<Value> {
        self.with(|db| db.prepare_cached("select facts from sample order by number")?.query_map([], |r| r.get::<_, String>(0))?.collect::<rusqlite::Result<Vec<_>>>())
            .expect("the edition's database answers").iter().map(|t| serde_json::from_str(t).expect("facts are JSON")).collect()
    }

    /// One voucher or type record, with the public samples that hold exactly its ITS1 or ITS2.
    pub fn voucher(&self, id: &str) -> Result<Value, Refusal> {
        let found = self.with(|db| {
            db.prepare_cached("select number, facts from record where id = ?")?.query_row([id.trim().to_ascii_uppercase()], |r| Ok((r.get::<_, i64>(0)?, r.get::<_, String>(1)?))).optional()
        })?;
        let (number, facts) = found.ok_or_else(|| Refusal::Missing("no specimen record in this edition has that ID".into()))?;
        let mut out = plain(&serde_json::from_str(&facts).expect("facts are JSON"));
        let mut held: Vec<(usize, usize)> = self.with(|db| db.prepare_cached("select region - 1, number from link where record = ?")?.query_map([number], |r| Ok((r.get(0)?, r.get(1)?)))?.collect())?;
        held.sort_unstable();
        let (mut list, mut bases) = (Vec::new(), Vec::new());
        for (region, number) in held {
            self.read(region, VOUCHERS, number, &mut bases);
            let id = identify(&dna::to_string(&bases));
            let at: Option<usize> = self.with(|db| db.prepare_cached("select number from sequence where id = ? and region = ? and collection = 1 order by open_ends limit 1")?
                .query_row(params![&id[..], region + 1], |r| r.get(0)).optional())?;
            let samples = at.map_or(Ok(Vec::new()), |n| self.found_in(region, n))?;
            list.push(json!({"id": hex(&id), "region": REGIONS[region], "complete": self.vouchers[region].0[number / MAX_SEQUENCES].class_of(number % MAX_SEQUENCES).open == 0,
                "studies": count_studies(samples.iter().map(|s| s.sample)), "samples": samples.len()}));
        }
        out["sequences"] = list.into();
        out["edition"] = self.name().into();
        Ok(out)
    }
}

/// What a list of matches needs to know about a sample. Kept in memory, because one search can name the same samples thousands of times.
struct Sample {
    id: String,
    /// Where its study, its place and what was sampled stand in the edition's lists of them.
    study: usize,
    place: Option<usize>,
    material: Option<usize>,
    /// The study it counts for, in the edition's list of groups.
    group: usize,
    /// Reads of each region.
    reads: [i64; ALL],
    /// Where its value of each of SAMPLE_FIELDS stands in the edition's list of them.
    fields: [Option<u32>; SAMPLE_FIELDS.len()],
    /// Its accessions, ecoregion and the submitter's own words, in small letters, for finding it by them.
    words: String,
}

/// A list without repeats, and where each entry stands in it.
struct Listed<T> {
    list: Vec<T>,
    at: HashMap<T, usize>,
}

impl<T: Clone + Eq + std::hash::Hash> Listed<T> {
    fn new() -> Self {
        Listed { list: Vec::new(), at: HashMap::new() }
    }

    fn number(&mut self, x: T) -> usize {
        *self.at.entry(x).or_insert_with_key(|x| {
            self.list.push(x.clone());
            self.list.len() - 1
        })
    }
}

/// How many separate studies these samples are from. Studies that share their samples are one, and each NEON site is one.
fn count_studies<'a>(samples: impl IntoIterator<Item = &'a Sample>) -> usize {
    samples.into_iter().map(|s| s.group).collect::<HashSet<_>>().len()
}

/// How many samples there are of each study, place and kind of material, by their numbers in the edition's lists.
struct Tally {
    samples: usize,
    by_study: Vec<usize>,
    groups: Vec<bool>,
    places: Vec<usize>,
    materials: Vec<usize>,
}

impl Tally {
    fn new(e: &Edition) -> Tally {
        Tally { samples: 0, by_study: vec![0; e.studied.len()], groups: vec![false; e.groups.len()], places: vec![0; e.places.len()], materials: vec![0; e.materials.len()] }
    }

    fn add(&mut self, s: &Sample) {
        self.samples += 1;
        self.by_study[s.study] += 1;
        self.groups[s.group] = true;
        s.place.into_iter().for_each(|p| self.places[p] += 1);
        s.material.into_iter().for_each(|m| self.materials[m] += 1);
    }

    fn studies(&self) -> usize {
        self.groups.iter().filter(|g| **g).count()
    }
}

/// The entries that were counted at all, as (number, count), the most common first.
fn most_first(counts: &[usize]) -> Vec<(usize, usize)> {
    let mut list: Vec<_> = counts.iter().copied().enumerate().filter(|x| x.1 > 0).collect();
    list.sort_by_key(|x| std::cmp::Reverse(x.1));
    list
}

/// A sequence found in a study: (region, number, samples there, reads there).
pub type StudyRow = (usize, usize, i64, i64);

/// A sample that a sequence was found in, and its reads of that sequence there.
struct InSample<'a> {
    number: usize,
    sample: &'a Sample,
    reads: i64,
}

fn records_of(db: &Connection, region: usize, number: usize) -> rusqlite::Result<Vec<Value>> {
    // Two questions, because SQLite would read whole tables to join the views that stand for them (`with`).
    let numbers: Vec<i64> = db.prepare_cached("select record from link where region = ? and number = ? order by record")?
        .query_map(params![region + 1, number], |r| r.get(0))?.collect::<rusqlite::Result<_>>()?;
    let mut one = db.prepare_cached("select facts from record where number = ?")?;
    numbers.into_iter().map(|n| Ok(serde_json::from_str(one.query_row([n], |r| r.get_ref(0)?.as_str().map(str::to_owned).map_err(Into::into))?.as_str()).expect("facts are JSON"))).collect()
}

/// Whether a record that MycoMap flags as non-target most likely came from another well of its run.
fn is_carryover(db: &Connection, record: &Value) -> rusqlite::Result<bool> {
    db.prepare_cached("select 1 from carryover where id = ?")?.exists([record["id"].as_str()])
}

fn marks(record: &Value) -> i64 {
    record["marks"].as_i64().unwrap_or(0)
}

fn place_of(r: &Value) -> String {
    [&r["state"], &r["country"]].iter().filter_map(|v| v.as_str()).collect::<Vec<_>>().join(", ")
}

/// A record with its marks spelled out.
fn plain(r: &Value) -> Value {
    let (m, mut out) = (marks(r), r.clone());
    let fields = out.as_object_mut().expect("a record");
    fields.remove("marks");
    for (name, bit) in [("type", TYPE), ("validated", VALIDATED), ("in_fungarium", FUNGARIUM), ("name_counted", NAMED)] {
        fields.insert(name.into(), (m & bit != 0).into());
    }
    out
}

/// Which specimen a record is of. An edition names it only if it is not the record's own observation.
fn specimen_of(r: &Value) -> &str {
    ["specimen", "observation", "id"].iter().find_map(|k| r[k].as_str().filter(|x| !x.is_empty())).unwrap_or("")
}

/// What a list of matches needs to know about a record.
fn brief(r: &Value) -> Value {
    let m = marks(r);
    let mut out = json!({"id": r["id"], "name": r["name"], "place": place_of(r), "observation": r["observation"], "specimen": r["specimen"]});
    let fields = out.as_object_mut().expect("a record");
    fields.retain(|_, v| !v.is_null() && v != "");
    for (name, bit) in [("type", TYPE), ("validated", VALIDATED), ("in_fungarium", FUNGARIUM)] {
        if m & bit != 0 {
            fields.insert(name.into(), true.into());
        }
    }
    if let Some(flags) = r["flags"].as_str() {
        fields.insert("flags".into(), flags.into());
    }
    out
}
