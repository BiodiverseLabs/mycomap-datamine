//! The API, version 1. The pages use these same addresses.

use crate::edition::lists::{tenths, words, Order, Wanted, SOURCES, SPECIES};
use crate::edition::neon::{Asked, Show, Sort, COMPARED, FACETS, OTHERS, SEASONS};
use crate::edition::narrow::Narrow;
use crate::edition::distances::Merging;
use crate::edition::{parse_id, region_of, Edition, Omit, Refusal, LONGEST, MOST_LISTED, MOST_SEQUENCES, REGIONS, WIDEST};
use crate::edition::tree::{Kind, Wish, MOST_TIPS, TIPS};
use crate::library::Library;
use serde_json::{json, Value};
use std::collections::HashMap;

pub type Query = HashMap<String, String>;

/// An answer in one of the formats the API writes.
pub enum Answer {
    Json(Value),
    Text(&'static str, String),
}

pub const TSV: &str = "text/tab-separated-values; charset=utf-8";
pub const PLAIN: &str = "text/plain; charset=utf-8";

pub const LICENSE: &str = "https://creativecommons.org/licenses/by/4.0/";
const SITE: &str = "https://datamine.mycomap.org";

/// Most rows in one answer.
const MOST_ROWS: usize = 5000;

fn bad<T>(message: impl Into<String>) -> Result<T, Refusal> {
    Err(Refusal::Bad(message.into()))
}

/// Refuses a misspelled option instead of answering a question nobody asked.
fn known(q: &Query, names: &[&str]) -> Result<(), Refusal> {
    match q.keys().find(|k| !names.contains(&k.as_str())) {
        Some(k) => bad(format!("there is no option {k:?} here. Options: {}", names.join(", "))),
        None => Ok(()),
    }
}

fn number(q: &Query, name: &str, default: usize, most: usize) -> Result<usize, Refusal> {
    match q.get(name) {
        None => Ok(default),
        Some(v) => v.parse().ok().filter(|n| *n <= most).ok_or_else(|| Refusal::Bad(format!("{name} is a whole number up to {most}"))),
    }
}

const ONE_REGION: &str = "region is ITS1, ITS2 or a window of 18S or 28S, such as 18S_V4";
const REGION: &str = "region is ITS1, ITS2, both (of ITS) or a window of 18S or 28S, such as 18S_V4";

/// The regions a request asks for. None: it leaves the choice open.
fn regions(asked: Option<&str>) -> Result<Vec<usize>, Refusal> {
    match asked {
        None => Ok(vec![]),
        Some(both) if both.eq_ignore_ascii_case("both") => Ok(vec![0, 1]),
        Some(name) => region_of(name).map(|r| vec![r]).ok_or_else(|| Refusal::Bad(REGION.into())),
    }
}

fn region(q: &Query) -> Result<Option<usize>, Refusal> {
    match q.get("region").map(|r| region_of(r)) {
        None => Ok(None),
        Some(Some(r)) => Ok(Some(r)),
        Some(None) => bad(ONE_REGION),
    }
}

fn cell(v: &Value) -> String {
    match v {
        Value::Null => String::new(),
        Value::String(s) => s.replace(['\t', '\n', '\r'], " "),
        Value::Array(a) => a.iter().map(cell).collect::<Vec<_>>().join("; "),
        v => v.to_string(),
    }
}

fn table(columns: &[&str], rows: &[Value]) -> Answer {
    let mut out = columns.join("\t") + "\n";
    for r in rows {
        out += &line(columns, r);
    }
    Answer::Text(TSV, out)
}

fn list(e: &Edition, name: &str, rows: Vec<Value>, q: &Query, columns: &[&str]) -> Result<Answer, Refusal> {
    let (total, (offset, limit)) = (rows.len(), page(q)?);
    let rows: Vec<Value> = rows.into_iter().skip(offset).take(limit).collect();
    one_page(e, name, &rows, total, offset, q, columns)
}

fn page(q: &Query) -> Result<(usize, usize), Refusal> {
    Ok((number(q, "offset", 0, 1_000_000)?, number(q, "limit", 100, MOST_ROWS)?))
}

fn one_page(e: &Edition, name: &str, rows: &[Value], total: usize, offset: usize, q: &Query, columns: &[&str]) -> Result<Answer, Refusal> {
    match q.get("format").map(String::as_str).unwrap_or("json") {
        "json" => Ok(Answer::Json(json!({"edition": e.name(), "total": total, "offset": offset, name: rows}))),
        "tsv" => Ok(table(columns, rows)),
        _ => bad("format is json or tsv"),
    }
}

/// Whether a field, or one of a list, is the wanted text, whatever the case.
fn is(v: &Value, wanted: &str) -> bool {
    match v {
        Value::String(s) => s.to_lowercase() == wanted.to_lowercase(),
        Value::Array(a) => a.iter().any(|x| is(x, wanted)),
        _ => false,
    }
}

/// `relatives`: whether to look for similar sequences too, as `Edition::sequence` says.
pub fn sequence(e: &Edition, library: &Library, id: &str, q: &Query, relatives: bool) -> Result<Answer, Refusal> {
    known(q, &["region", "format"])?;
    if q.get("format").is_some_and(|f| f == "tsv") {
        return Ok(table(&SAMPLE_COLUMNS, &e.samples_of(id, region(q)?, 0, usize::MAX)?.1));
    }
    let mut s = e.sequence(id, region(q)?, relatives && q.get("format").is_none_or(|f| f == "json"))?;
    library.link(&mut s["studies"]);
    library.link_genbank(&mut s["genbank"]);
    match q.get("format").map(String::as_str).unwrap_or("json") {
        "json" => Ok(Answer::Json(s)),
        "fasta" => Ok(Answer::Text(PLAIN, format!(">DM{} {}\n{}\n", cell(&s["id"]), cell(&s["region"]), cell(&s["bases"])))),
        _ => bad("format is json, fasta or tsv"),
    }
}

/// The samples one sequence was found in, a page at a time.
pub fn sequence_samples(e: &Edition, id: &str, q: &Query) -> Result<Answer, Refusal> {
    known(q, &["region", "limit", "offset", "format"])?;
    let (offset, limit) = page(q)?;
    let (total, rows) = e.samples_of(id, region(q)?, offset, limit)?;
    one_page(e, "samples", &rows, total, offset, q, &[&SAMPLE_COLUMNS[..], &["study_title"]].concat())
}

/// What a sequence's page needs of all its samples at once, by column.
pub fn sample_columns(e: &Edition, id: &str, q: &Query) -> Result<Answer, Refusal> {
    known(q, &["region"])?;
    Ok(Answer::Json(e.sample_columns(id, region(q)?)?))
}

/// The samples of a sequence with these places in its list, in full. The places come as a JSON list.
pub fn sample_rows(e: &Edition, id: &str, q: &Query, body: &[u8]) -> Result<Answer, Refusal> {
    known(q, &["region"])?;
    let wanted: Vec<usize> = serde_json::from_slice(body).map_err(|x| Refusal::Bad(format!("the request is not a JSON list of numbers: {x}")))?;
    if wanted.len() > MOST_ROWS {
        return bad(format!("ask for up to {MOST_ROWS} samples at a time"));
    }
    Ok(Answer::Json(json!({"samples": e.sample_rows(id, region(q)?, &wanted)?})))
}

/// For each word, the places in a sequence's list of the samples whose accessions, ecoregion or submitted words contain it.
pub fn samples_saying(e: &Edition, id: &str, q: &Query) -> Result<Answer, Refusal> {
    known(q, &["region", "words"])?;
    let words: Vec<&str> = q.get("words").map(|w| w.split_whitespace().collect()).unwrap_or_default();
    if words.is_empty() || words.len() > 20 {
        return bad("words is 1 to 20 words");
    }
    Ok(Answer::Json(e.samples_saying(id, region(q)?, &words)?))
}

/// What the counts of one region are out of.
pub fn checked(e: &Edition, q: &Query) -> Result<Answer, Refusal> {
    known(q, &["region"])?;
    match region(q)? {
        Some(r) => Ok(Answer::Json(e.checked(r).clone())),
        None => bad(ONE_REGION),
    }
}

/// The filters among some options, those that were given.
fn filters<'a>(q: &'a Query, names: &[&'static str]) -> Vec<(&'static str, &'a str)> {
    names.iter().filter_map(|n| q.get(*n).map(|v| (*n, v.trim())).filter(|x| !x.1.is_empty())).collect()
}

/// Totals of the samples searched so far that fit the filters of `samples`.
pub fn sample_totals(e: &Edition, q: &Query) -> Result<Answer, Refusal> {
    let names = ["study", "country", "state", "material", "habitat", "host"];
    known(q, &names)?;
    Ok(Answer::Json(e.totals(&filters(q, &names))?))
}

/// The specimens of a genus or species, and where the sequences that only they carry were found.
pub fn name(e: &Edition, name: &str, q: &Query) -> Result<Answer, Refusal> {
    known(q, &["country", "state"])?;
    Ok(Answer::Json(e.about_name(name, &filters(q, &["country", "state"]))?))
}

/// The sequences in the most studies that no named specimen comes close to.
pub fn widespread(e: &Edition, q: &Query) -> Result<Answer, Refusal> {
    known(q, &["region", "country", "state", "limit"])?;
    Ok(Answer::Json(e.widespread(region(q)?, &filters(q, &["country", "state"]), number(q, "limit", 10, 25)?)?))
}

/// The genera whose DNA is in the most samples that fit the filters of `samples`.
pub fn genera(e: &Edition, q: &Query) -> Result<Answer, Refusal> {
    known(q, &["study", "country", "state", "material", "habitat", "host", "limit"])?;
    Ok(Answer::Json(e.most_found_genera(&filters(q, &["study", "country", "state", "material", "habitat", "host"]), number(q, "limit", 25, 100)?)?))
}

/// The words of one of the site's own pages about its methods.
pub fn words_of(page: &str) -> String {
    let main = page.split_once("<main").and_then(|(_, rest)| rest.split_once('>')).map_or(page, |(_, rest)| rest.split("</main>").next().unwrap_or(rest));
    let (mut out, mut rest) = (String::new(), main);
    while let Some((text, more)) = rest.split_once('<') {
        out += &text.split_whitespace().fold(if text.starts_with(char::is_whitespace) { " ".to_owned() } else { String::new() }, |s, w| if s.is_empty() || s == " " { s + w } else { s + " " + w });
        if text.len() > 1 && text.ends_with(char::is_whitespace) {
            out.push(' ');
        }
        let (tag, after) = more.split_once('>').unwrap_or((more, ""));
        let name = tag.trim_start_matches('/').split(|c: char| !c.is_ascii_alphanumeric()).next().unwrap_or("").to_ascii_lowercase();
        rest = after;
        match name.as_str() {
            // Drawings and code have no words for a reader.
            "svg" | "script" | "style" if !tag.starts_with('/') && !tag.ends_with('/') => rest = after.split_once(&format!("</{name}>")).map_or("", |x| x.1),
            // A bold number and the words after it, as in a row of totals, are drawn apart.
            "b" | "strong" if tag.starts_with('/') && rest.starts_with(char::is_alphanumeric) => out.push(' '),
            "a" | "b" | "i" | "em" | "strong" | "sup" | "sub" | "code" | "abbr" => {}
            "li" if !tag.starts_with('/') => out += "\n- ",
            "span" | "td" | "th" => out.push(' '),
            _ => out.push('\n'),
        }
    }
    out += rest;
    let out = [("&lt;", "<"), ("&gt;", ">"), ("&nbsp;", " "), ("&quot;", "\""), ("&#39;", "'"), ("&amp;", "&")].iter().fold(out, |s, (a, b)| s.replace(a, b));
    out.lines().map(|l| l.split_whitespace().collect::<Vec<_>>().join(" ")).filter(|l| !l.is_empty() && l != "-").collect::<Vec<_>>().join("\n") + "\n"
}

const SAMPLE_COLUMNS: [&str; 24] = ["id", "run", "study", "reads", "region_reads", "share", "country", "state", "latitude", "longitude", "collected_from", "collected_to",
    "collected_precision", "material", "material_group", "material_basis", "habitat", "habitat_basis", "setting", "host", "host_relation", "ecoregion", "instrument", "submitted_words"];

/// The samples whose sequences have been counted so far. The catalog's other samples are in its download.
pub fn samples(e: &Edition, q: &Query) -> Result<Answer, Refusal> {
    let filters = ["study", "country", "state", "material", "habitat", "host"];
    known(q, &["study", "country", "state", "material", "habitat", "host", "limit", "offset", "format"])?;
    let rows = e.samples().into_iter().filter(|s| filters.iter().all(|f| q.get(*f).is_none_or(|w| is(&s[*f], w) || *f == "material" && is(&s["material_group"], w)))).collect();
    list(e, "samples", rows, q, &["id", "run", "study", "its1_reads", "its2_reads", "country", "state", "latitude", "longitude", "collected_from", "collected_to",
        "collected_precision", "material", "material_group", "habitat", "setting", "host", "host_relation", "ecoregion", "instrument"])
}

/// GenBank's records under a name, old or current.
pub fn genbank(e: &Edition, q: &Query) -> Result<Answer, Refusal> {
    known(q, &["name", "limit", "offset", "format"])?;
    let Some(name) = q.get("name") else { return bad("give a name: a genus or a species") };
    let (offset, limit) = page(q)?;
    let limit = limit.min(1000);
    let mut found = e.genbank_named(name, offset, limit)?;
    let mut rows = match found["records"].take() { Value::Array(list) => list, _ => Vec::new() };
    if q.get("format").is_some_and(|f| f == "tsv") {
        for r in &mut rows {
            r["accession"] = r["id"].clone();
            r["current_name_on_mycomap"] = r["current"]["names"].clone();
        }
    }
    let total = found["total"].as_u64().unwrap_or(0) as usize;
    let columns = ["accession", "name", "current_name_on_mycomap", "kind", "voucher", "isolate", "strain", "country", "collected", "flags"];
    let columns: Vec<&str> = columns.into_iter().chain(crate::edition::REGIONS).chain(["url"]).collect();
    let mut answer = one_page(e, "records", &rows, total, offset, q, &columns)?;
    if let Answer::Json(out) = &mut answer {
        out["environmental"] = found["environmental"].take();
        out["names"] = found["names"].take();
    }
    Ok(answer)
}

pub fn studies(e: &Edition, q: &Query) -> Result<Answer, Refusal> {
    known(q, &["q", "status", "country", "state", "region", "platform", "sampled", "habitat", "host", "searched", "limit", "offset", "format"])?;
    let searched = match q.get("searched").map(String::as_str) {
        None => None,
        Some("yes") => Some(true),
        Some("no") => Some(false),
        Some(_) => return bad("searched is yes or no"),
    };
    let words: Vec<String> = q.get("q").map(|t| t.to_lowercase().split_whitespace().map(str::to_owned).collect()).unwrap_or_default();
    let fields = [("status", "status"), ("country", "countries"), ("state", "places"), ("platform", "platforms"), ("sampled", "sampled"), ("habitat", "habitats"), ("host", "hosts")];
    let rows = e.studies.iter().filter(|s| {
        let text = [&s["title"], &s["center"], &s["id"], &s["bioproject"]].map(cell).join(" ").to_lowercase();
        words.iter().all(|w| text.contains(w))
            && fields.iter().all(|(option, field)| q.get(*option).is_none_or(|w| is(&s[*field], w)))
            && searched.is_none_or(|w| w == (s["samples_searched"].as_i64() > Some(0)))
            && q.get("region").is_none_or(|w| cell(&s["region"]).split(", ").any(|r| r.eq_ignore_ascii_case(w)))
    }).cloned().collect();
    list(e, "studies", rows, q, &["id", "title", "bioproject", "center", "status", "places", "region", "platforms", "sampled", "habitats", "hosts", "samples", "samples_searched", "negative_controls", "mock_communities", "reads", "reads_partial", "coordinates", "dated", "released"])
}

pub fn study(e: &Edition, library: &Library, id: &str) -> Result<Answer, Refusal> {
    let mut study = json!([e.study(id)?]);
    library.link(&mut study);
    Ok(Answer::Json(study[0].take()))
}

const STUDY_OPTIONS: [&str; 17] = ["region", "likely_errors", "q", "named", "min_identity", "min_reads_here", "min_samples_here", "min_samples", "min_studies", "negative_controls", "own_controls",
    "mock_communities", "sort", "order", "limit", "offset", "format"];

/// The repeated sequences found in one study: a page of those that fit the filters. likely_errors=hide leaves out those that are probably one-base machine errors.
pub fn study_sequences(e: &Edition, id: &str, q: &Query) -> Result<Answer, Refusal> {
    known(q, &STUDY_OPTIONS)?;
    let (id, region) = (e.study_id(id)?, region(q)?);
    let hide = |name: &str| match q.get(name).map(String::as_str) {
        None | Some("show") => Ok(false),
        Some("hide") => Ok(true),
        _ => bad(format!("{name} is show or hide")),
    };
    let least = |name: &str| number(q, name, 0, u32::MAX as usize).map(|n| n as u64);
    // A page far down a list of millions costs no more than the first one.
    let (offset, limit) = (number(q, "offset", 0, u32::MAX as usize)?, number(q, "limit", 100, MOST_ROWS)?);
    let mut wanted = Wanted {
        region, hide_errors: hide("likely_errors")?, hide: [hide("negative_controls")?, hide("own_controls")?, hide("mock_communities")?],
        min_reads: least("min_reads_here")?, min_here: least("min_samples_here")?, min_samples: least("min_samples")?, min_studies: least("min_studies")?,
        order: match q.get("sort").map(String::as_str) {
            None | Some("reads_here") => Order::Reads,
            Some("samples_here") => Order::Here,
            Some("samples") => Order::Samples,
            Some("studies") => Order::Studies,
            Some("name") => Order::Name,
            Some(_) => return bad("sort is reads_here, samples_here, samples, studies or name"),
        },
        upwards: match q.get("order").map(String::as_str) {
            // Names go from A to Z, and numbers from the largest.
            None => q.get("sort").is_some_and(|s| s == "name"),
            Some("ascending") => true,
            Some("descending") => false,
            Some(_) => return bad("order is ascending or descending"),
        },
        named: match q.get("named").map(String::as_str) {
            None => None,
            Some(n) if n == "species" || n == "none" || SOURCES.contains(&n) => Some(n.to_owned()),
            Some(_) => return bad(format!("named is species, none, {}", SOURCES.join(", "))),
        },
        alike: match q.get("min_identity") {
            None => None,
            Some(v) => Some(tenths(v).ok_or_else(|| Refusal::Bad("min_identity is a percentage from 90 to 100, such as 99.2".into()))?),
        },
        ..Wanted::everything()
    };
    if let Some(text) = q.get("q").map(|t| t.trim()).filter(|t| !t.is_empty()) {
        match parse_id(text) {
            Some(id) => wanted.only = Some(e.numbers_of(&id)?),
            None => {
                wanted.name = Some(text.to_owned());
                // A name is looked for among the species names, unless the question says how far to go.
                if wanted.named.is_none() {
                    wanted.alike = wanted.alike.or(Some(SPECIES));
                }
            }
        }
    }
    let (total, mut rows) = if e.has_lists() || wanted.needs_columns() {
        e.listed_in_study(id, &wanted, offset, limit)?
    } else {
        let (total, rows) = e.found_in_study(id, region, wanted.hide_errors, offset, limit)?;
        (total, rows.into_iter().map(|r| e.found_row(r)).collect::<Result<Vec<_>, _>>()?)
    };
    rows.iter_mut().for_each(|row| e.in_own_controls(id, row));
    one_page(e, "sequences", &rows, total, offset, q, &["id", "region", "length", "reads_here", "samples_here", "samples", "studies", "likely_error", "negative_controls", "mock_communities",
        "own_negative_reads", "own_negative_runs", "own_positive_reads", "own_positive_runs", "specimen_name", "specimens", "fungal", "group", "closest_names", "closest_identity", "closest_source"])
}

/// The species names that the sequences found in one study are closest to, those of the most sequences first.
pub fn study_names(e: &Edition, id: &str, q: &Query) -> Result<Answer, Refusal> {
    known(q, &["q", "limit"])?;
    let (total, names) = e.names_in_study(e.study_id(id)?, q.get("q").map_or("", String::as_str), number(q, "limit", 20, MOST_ROWS)?)?;
    Ok(Answer::Json(json!({"edition": e.name(), "total": total, "names": names})))
}

/// What NEON's samples hold, for the page /neon: the names or sequences in those that fit, or how two groups of them differ.
pub fn neon(e: &Edition, q: &Query) -> Result<Answer, Refusal> {
    known(q, &[&FACETS[..], &["of", "least", "q", "named", "compare", "a", "b", "show", "sort", "offset", "limit", "format"]].concat())?;
    let said = |name: &str| q.get(name).map(|v| v.trim()).filter(|v| !v.is_empty());
    let one = |name: &str, options: &[&str]| match said(name) {
        None => Ok(0),
        Some(v) => options.iter().position(|o| *o == v).ok_or_else(|| Refusal::Bad(format!("{name} is one of {}", options.join(", ")))),
    };
    // A site, a plot or a year that nobody sampled holds nothing. Of these every value is known, so another one is a mistake.
    let of_facet = |facet: &str| -> &[&str] {
        match facet {
            "kind" => &["soil", "bed", "water"],
            "layer" => &["organic", "mineral"],
            "surface" => &["rock", "sand", "silt", "wood", "plants"],
            "season" => &SEASONS,
            _ => &[],
        }
    };
    for facet in FACETS {
        let (options, compared) = (of_facet(facet), said("compare") == Some(facet));
        for name in [Some(facet), compared.then_some("a"), compared.then_some("b")].into_iter().flatten() {
            if !options.is_empty() && !(name == "b" && said(name) == Some(OTHERS)) { one(name, options)?; }
        }
    }
    let compare = match said("compare") {
        None if ["a", "b", "show"].iter().any(|o| said(o).is_some()) => return bad("a, b and show go with compare"),
        None => None,
        Some(of) => {
            one("compare", &COMPARED)?;
            let a = said("a").ok_or_else(|| Refusal::Bad("compare needs a, the first value".into()))?;
            let b = said("b").unwrap_or(OTHERS);
            if a == b || a == OTHERS { return bad("a and b are two different values, and only b can be others"); }
            Some((FACETS.iter().position(|f| *f == of).expect("a facet"), a.to_owned(), b.to_owned()))
        }
    };
    let text = said("q").unwrap_or("");
    let id = parse_id(text);
    let asked = Asked {
        facets: FACETS.map(|f| said(f).map(str::to_owned)),
        sequences: one("of", &["names", "sequences"])? == 1,
        least: one("least", &["any", "0.1", "1"])? as u8,
        words: if id.is_some() { Vec::new() } else { words(text) },
        id: id.map(|id| id.chars().take(32).collect()),
        named: match one("named", &["", "species", "none"])? { 0 => None, n => Some(n == 1) },
        show: [Show::All, Show::A, Show::B][one("show", &["all", "a", "b"])?],
        sort: [Sort::Samples, Sort::Sites, Sort::Name][one("sort", &["samples", "sites", "name"])?],
        offset: number(q, "offset", 0, u32::MAX as usize)?, limit: number(q, "limit", 25, MOST_ROWS)?,
        compare,
    };
    let mut answer = e.neon(&asked)?;
    match q.get("format").map_or("json", String::as_str) {
        "json" => { answer["edition"] = e.name().into(); answer["offset"] = asked.offset.into(); Ok(Answer::Json(answer)) }
        "tsv" => {
            let mut columns = if asked.sequences { vec!["id", "region", "closest_names", "closest_identity", "closest_source"] } else { vec!["name", "source", "unsure", "commonest_sequence"] };
            columns.extend(if asked.compare.is_some() { &["samples_a", "samples_b", "expected_a", "expected_b", "sites", "clear"][..] } else { &["samples", "sites", "plots"] });
            Ok(table(&columns, answer["rows"].as_array().map_or(&[], Vec::as_slice)))
        }
        _ => bad("format is json or tsv"),
    }
}

pub fn releases(e: &Edition) -> Answer {
    let m = &e.manifest;
    let files: Vec<Value> = m["files"].as_object().into_iter().flatten().filter_map(|(name, f)| {
        let name = name.strip_prefix("downloads/")?;
        Some(json!({"name": name, "url": format!("/api/v1/files/{name}"), "bytes": f["bytes"], "sha256": f["sha256"]}))
    }).collect();
    Answer::Json(json!({"edition": m["edition"], "made": m["made"], "preview": true, "counts": m["counts"], "specimens_read": e.specimens_read(),
        "license": LICENSE, "doi": null, "files": files,
        "note": "A beta, from the samples searched so far. Not for citation: addresses and columns may still change."}))
}

/// The sequences of a search: FASTA text, or a list of texts and {name, bases}.
fn read(sequences: &Value) -> Result<Vec<(String, String)>, Refusal> {
    read_up_to(sequences, MOST_SEQUENCES)
}

fn read_up_to(sequences: &Value, most: usize) -> Result<Vec<(String, String)>, Refusal> {
    let mut out: Vec<(String, String)> = Vec::new();
    let next = |out: &Vec<(String, String)>| format!("Sequence {}", out.len() + 1);
    match sequences {
        Value::String(text) => {
            for line in text.lines().map(str::trim) {
                if let Some(name) = line.strip_prefix('>') {
                    let name = if name.trim().is_empty() { next(&out) } else { name.trim().to_owned() };
                    out.push((name, String::new()));
                } else if !line.is_empty() {
                    if out.is_empty() {
                        out.push((next(&out), String::new()));
                    }
                    out.last_mut().unwrap().1.extend(line.chars().filter(|c| !c.is_whitespace() && !c.is_ascii_digit()));
                }
            }
        }
        Value::Array(items) => {
            for x in items {
                let bases = x.as_str().or(x["bases"].as_str()).ok_or_else(|| Refusal::Bad("each sequence is text, or an object with bases and a name".into()))?;
                let name = x["name"].as_str().map_or_else(|| next(&out), str::to_owned);
                out.push((name, bases.split_whitespace().collect()));
            }
        }
        _ => return bad("sequences is FASTA text or a list"),
    }
    if out.is_empty() {
        return bad("there is no sequence to search");
    }
    if out.len() > most {
        return bad(format!("that is {} sequences; this takes up to {most}", out.len()));
    }
    Ok(out)
}

/// A share of the bases that may differ, or what it is when nobody says.
fn share(v: &Value, default: f64) -> Result<f64, Refusal> {
    if v.is_null() {
        return Ok(default);
    }
    v.as_f64().filter(|d| (0.0..=WIDEST).contains(d)).ok_or_else(|| Refusal::Bad(format!("difference is a share of the bases from 0 to {WIDEST}, such as 0.03")))
}

/// What samples can be asked for by, in a search, an export or a list of credits.
const SAMPLE_OPTIONS: [&str; 6] = ["country", "state", "material", "habitat", "host", "study"];
const NARROW_OPTIONS: [&str; 11] = ["region", "country", "state", "material", "habitat", "host", "study", "min_samples", "min_studies", "likely_errors", "non_fungi"];
/// Most sequences in one background search. The request itself holds up to 1 MB.
const MOST_IN_JOB: usize = 2000;

/// The conditions in a request.
fn narrow(ask: &Value) -> Result<Narrow, Refusal> {
    let text = |name: &str| match &ask[name] {
        Value::Null => Ok(None),
        Value::String(s) => Ok(Some(s.trim()).filter(|s| !s.is_empty())),
        _ => bad(format!("{name} is text")),
    };
    let whole = |name: &str| match &ask[name] {
        Value::Null => Ok(0),
        v => v.as_u64().filter(|n| *n <= 1_000_000).map(|n| n as usize).ok_or_else(|| Refusal::Bad(format!("{name} is a whole number up to 1000000"))),
    };
    let mut only = Vec::new();
    for name in SAMPLE_OPTIONS {
        only.extend(text(name)?.map(|v| (name.to_owned(), v.to_owned())));
    }
    Ok(Narrow {
        regions: regions(text("region")?)?,
        only, min_samples: whole("min_samples")?, min_studies: whole("min_studies")?,
        leave: asked(ask)?,
    })
}

fn options(fields: &serde_json::Map<String, Value>, own: &[&str]) -> Result<(), Refusal> {
    let all: Vec<&str> = own.iter().chain(&NARROW_OPTIONS).copied().collect();
    match fields.keys().find(|k| !all.contains(&k.as_str())) {
        Some(k) => bad(format!("there is no option {k:?} here. Options: {}", all.join(", "))),
        None => Ok(()),
    }
}

/// One sequence of a search, by name. One that cannot be searched gets an error of its own and does not stop the others.
pub fn search_one(e: &Edition, (name, bases): &(String, String), difference: f64, narrow: &Narrow) -> Value {
    match e.find_narrowed(bases, difference, narrow) {
        Ok(mut found) => {
            found["name"] = name.as_str().into();
            found
        }
        Err(Refusal::Bad(m) | Refusal::Missing(m)) => json!({"name": name, "error": m}),
        Err(other) => json!({"name": name, "error": format!("{other:?}")}),
    }
}

/// Whether a search is for one sequence, as those of the search page are.
pub fn is_for_one(body: &[u8]) -> bool {
    match serde_json::from_slice::<Value>(body).map(|mut ask| ask["sequences"].take()) {
        Ok(Value::Array(list)) => list.len() < 2,
        Ok(Value::String(text)) => text.lines().filter(|l| l.trim_start().starts_with('>')).count() < 2,
        _ => true, // it is refused at once
    }
}

/// Searches each sequence.
pub fn search(e: &Edition, body: &[u8]) -> Result<Answer, Refusal> {
    let fields = object(body)?;
    options(&fields, &["sequences", "difference", "format", "set_aside", "genbank"])?;
    let ask = Value::Object(fields);
    let (difference, narrow) = (share(&ask["difference"], 0.03)?, narrow(&ask)?);
    let format = ask["format"].as_str().unwrap_or(if ask["format"].is_null() { "json" } else { "" });
    if !["json", "tsv", "fasta"].contains(&format) {
        return bad("format is json, tsv or fasta");
    }
    e.can_narrow(&narrow)?;
    let results: Vec<Value> = read(&ask["sequences"])?.iter().map(|one| search_one(e, one, difference, &narrow)).collect();
    let rows = || results.iter().flat_map(matches);
    Ok(match format {
        "tsv" => table(&MATCH_COLUMNS, &rows().collect::<Vec<_>>()),
        "fasta" => {
            let mut told = std::collections::HashSet::new();
            Answer::Text(PLAIN, rows().filter(|r| !r["id"].is_null() && told.insert(r["id"].to_string())).map(|r| fasta(&r)).collect())
        }
        _ => Answer::Json(json!({"edition": e.name(), "difference": difference, "results": results})),
    })
}

pub const MATCH_COLUMNS: [&str; 18] = ["query", "region", "id", "differences", "compared", "all_differences", "complete", "samples", "studies", "samples_checked", "studies_checked",
    "likely_error", "specimen_names", "specimens", "matches", "note", "bases", "set_aside"];

/// A row for each match of one searched sequence. A region without any has one row that says so, with the samples that could have shown it.
/// A sequence without boundaries is tried as both regions, and when it matches one of them, nothing is said of the other.
pub fn matches(result: &Value) -> Vec<Value> {
    if let Some(why) = result["error"].as_str() {
        return vec![json!({"query": result["name"], "note": format!("not searched: {why}")})];
    }
    let mut rows = Vec::new();
    let pieces = result["pieces"].as_array().map(Vec::as_slice).unwrap_or_default();
    let one_of_them = pieces.iter().all(|p| p["left"] == "open" && p["right"] == "open");
    let matched = pieces.iter().any(|p| p["total"].as_u64() > Some(0));
    for p in pieces {
        let of = |m: &Value| json!({"query": result["name"], "region": p["region"], "matches": p["total"], "samples_checked": p["checked"]["samples"], "studies_checked": p["checked"]["studies"], "note": m["note"]});
        let list = p["matches"].as_array().map(Vec::as_slice).unwrap_or_default();
        if list.is_empty() && !(one_of_them && matched) {
            rows.push(of(&json!({"note": "no match"})));
        }
        for m in list {
            let mut row = of(m);
            for column in ["id", "differences", "compared", "all_differences", "complete", "samples", "studies", "likely_error", "bases"] {
                row[column] = m[column].clone();
            }
            let records = m["vouchers"].as_array().map(Vec::as_slice).unwrap_or_default();
            let names: std::collections::BTreeSet<&str> = records.iter().filter_map(|r| r["name"].as_str()).collect();
            row["specimen_names"] = names.into_iter().collect::<Vec<_>>().into();
            row["specimens"] = records.iter().map(|r| r["id"].clone()).collect::<Vec<_>>().into();
            row["set_aside"] = m["set_aside"]["records"].as_array().into_iter().flatten().map(|r| r["id"].clone()).collect::<Vec<_>>().into();
            rows.push(row);
        }
    }
    if rows.is_empty() {
        rows.push(json!({"query": result["name"], "note": "the region asked for is not in this sequence"}));
    }
    rows
}

/// The public sequences among the matches of one searched sequence, with their regions.
pub fn found(result: &Value) -> Vec<(usize, String)> {
    result["pieces"].as_array().into_iter().flatten().flat_map(|p| p["matches"].as_array().into_iter().flatten()
        .filter(|m| m["samples"].as_i64() > Some(0)).filter_map(|m| Some((region_of(p["region"].as_str()?)?, m["id"].as_str()?.to_owned())))).collect()
}

pub const EVERY_COLUMNS: [&str; 14] = ["id", "region", "length", "samples_here", "studies_here", "reads_here", "samples", "studies", "likely_error", "negative_controls", "mock_communities",
    "specimen_name", "specimens", "bases"];

pub fn line(columns: &[&str], row: &Value) -> String {
    columns.iter().map(|c| cell(&row[*c])).collect::<Vec<_>>().join("\t") + "\n"
}

pub fn fasta(row: &Value) -> String {
    format!(">DM{} {} samples={} studies={}\n{}\n", cell(&row["id"]), cell(&row["region"]), cell(&row["samples"]), cell(&row["studies"]), cell(&row["bases"]))
}

/// What a background job is to do.
#[derive(Debug)]
pub enum Task {
    Sequences { narrow: Narrow, fasta: bool },
    Search { sequences: Vec<(String, String)>, difference: f64, narrow: Narrow, fasta: bool },
}

impl Task {
    pub fn kind(&self) -> &'static str {
        match self {
            Task::Sequences { .. } => "sequences",
            Task::Search { .. } => "search",
        }
    }

    pub fn narrow(&self) -> &Narrow {
        match self {
            Task::Sequences { narrow, .. } | Task::Search { narrow, .. } => narrow,
        }
    }
}

/// Reads a request for a background job.
pub fn task(body: &[u8]) -> Result<Task, Refusal> {
    let fields = object(body)?;
    let kind = fields.get("kind").and_then(Value::as_str).unwrap_or("").to_owned();
    options(&fields, match kind.as_str() {
        "sequences" => &["kind", "format"],
        "search" => &["kind", "format", "sequences", "difference"],
        _ => return bad("kind is sequences, for every sequence that fits, or search, for the matches of a list"),
    })?;
    let ask = Value::Object(fields);
    let narrow = narrow(&ask)?;
    let fasta = match &ask["format"] {
        Value::Null => false,
        f if f == "tsv" => false,
        f if f == "fasta" => true,
        _ => return bad("format is tsv or fasta"),
    };
    Ok(if kind == "search" {
        Task::Search { sequences: read_up_to(&ask["sequences"], MOST_IN_JOB)?, difference: share(&ask["difference"], 0.03)?, narrow, fasta }
    } else {
        Task::Sequences { narrow, fasta }
    })
}

// ------------------------------------------------------------ credits

const CREDIT_COLUMNS: [&str; 11] = ["study", "study_title", "submitter", "bioproject", "paper_title", "authors", "journal", "year", "doi", "paper_confirmed", "link"];

/// The studies behind a sequence, or behind the samples that fit.
pub fn credits(e: &Edition, q: &Query) -> Result<Answer, Refusal> {
    known(q, &["sequence", "region", "country", "state", "material", "habitat", "host", "study", "format"])?;
    let only = filters(q, &SAMPLE_OPTIONS);
    let studies = match (q.get("sequence"), only.is_empty()) {
        (Some(_), false) => return bad("ask for a sequence or for samples, not both"),
        (None, true) => return bad(format!("say what to credit: a sequence, or samples by {}", SAMPLE_OPTIONS.join(", "))),
        (Some(id), true) => e.studies_with(id, region(q)?)?,
        (None, false) => e.studies_fitting(&Narrow { only: only.iter().map(|(a, b)| ((*a).to_owned(), (*b).to_owned())).collect(), ..Narrow::default() })?,
    };
    credited(e.name(), &e.credits(&studies)?, q)
}

/// The studies behind some sequences, such as the matches of a search.
pub fn credits_of(e: &Edition, q: &Query, body: &[u8]) -> Result<Answer, Refusal> {
    known(q, &["format"])?;
    credited(e.name(), &e.credits(&e.studies_holding(&listed(&object(body)?)?.1, &Narrow::default())?)?, q)
}

/// The page of a study at the archive that keeps it, and the archive's name, as ARCHIVE in loci.js has them. Studies of NEON are named NEON- and its
/// data product, deposited datasets by the end of their DOI, and studies of Qiita by their number there.
fn archive_page(study: &str) -> (String, &'static str) {
    if let Some(product) = study.strip_prefix("NEON-") {
        return (format!("https://data.neonscience.org/data-products/{product}"), "NEON data portal");
    }
    let page = |to: &str, name| (to.to_string(), name);
    match study {
        "landcare.kauri-endophytes" => return page("https://doi.org/10.7931/7z6y-en41", "Landcare Research"),
        "landcare.manuka-soils" => return page("https://doi.org/10.7931/zkbm-3985", "Landcare Research"),
        "CSIRO-79765" => return page("https://doi.org/10.25919/0qnk-rt14", "CSIRO"),
        "AADC-3713" => return page("https://doi.org/10.4225/15/526F42ADA05B1", "Australian Antarctic Data Centre"),
        "AADC-5664" => return page("https://doi.org/10.26179/kf6y-zk36", "Australian Antarctic Data Centre"),
        "BPA-AUSTRALIAN-MICROBIOME" => return page("https://data.bioplatforms.com/organization/australian-microbiome", "Australian Microbiome"),
        _ => {}
    }
    if study.starts_with("CNP") {
        return (format!("https://db.cngb.org/search/project/{study}/"), "China National GeneBank");
    }
    match study.split_once('.') {
        Some(("dryad", id)) => (format!("https://doi.org/10.5061/dryad.{id}"), "Dryad"),
        Some(("zenodo", id)) => (format!("https://doi.org/10.5281/zenodo.{id}"), "Zenodo"),
        Some(("figshare", id)) => (format!("https://doi.org/10.6084/m9.figshare.{id}"), "figshare"),
        Some(("qiita", id)) => (format!("https://qiita.ucsd.edu/public/?study_id={id}"), "Qiita"),
        Some(("wyoming", id)) => (format!("https://doi.org/10.15786/{id}"), "University of Wyoming"),
        _ => (format!("https://www.ncbi.nlm.nih.gov/sra/?term={study}"), "NCBI Sequence Read Archive"),
    }
}

/// A list of credits in the format asked for.
pub fn credited(edition: &str, studies: &[Value], q: &Query) -> Result<Answer, Refusal> {
    let link = |s: &Value| archive_page(&cell(&s["study"])).0;
    match q.get("format").map(String::as_str).unwrap_or("json") {
        "json" => Ok(Answer::Json(json!({"edition": edition, "license": LICENSE, "datamine": format!("MycoMap DataMine, data edition {edition}. {SITE}"), "total": studies.len(), "studies": studies}))),
        "tsv" => {
            let mut rows = Vec::new();
            for s in studies {
                let row = |p: &Value| json!({"study": s["study"], "study_title": s["title"], "submitter": s["submitter"], "bioproject": s["bioproject"], "paper_title": p["title"], "authors": p["authors"],
                    "journal": p["journal"], "year": p["year"], "doi": p["doi"], "paper_confirmed": p["confirmed"], "link": link(s)});
                match s["papers"].as_array().filter(|p| !p.is_empty()) {
                    Some(papers) => rows.extend(papers.iter().map(row)),
                    None => rows.push(row(&Value::Null)),
                }
            }
            Ok(table(&CREDIT_COLUMNS, &rows))
        }
        "bibtex" => {
            let text = |v: &Value| cell(v).chars().filter(|c| !"{}\\".contains(*c)).fold(String::new(), |mut s, c| {
                if "%&#_$".contains(c) {
                    s.push('\\');
                }
                s.push(c);
                s
            });
            let mut out = format!("@misc{{datamine_{edition},\n  title = {{MycoMap DataMine, data edition {edition}}},\n  author = {{{{MycoMap DataMine}}}},\n  year = {{{}}},\n  url = {{{SITE}}},\n  note = {{CC BY 4.0}}\n}}\n", edition.get(..4).unwrap_or(""));
            let mut told = std::collections::HashSet::new();
            for s in studies {
                let id = cell(&s["study"]);
                out += &format!("\n@misc{{{id},\n  title = {{{}}},\n  author = {{{{{}}}}},\n  howpublished = {{{}, {id}}},\n  url = {{{}}}\n}}\n", text(&s["title"]), text(&s["submitter"]), archive_page(&id).1, link(s));
                for (i, p) in s["papers"].as_array().into_iter().flatten().enumerate() {
                    if !p["doi"].is_null() && !told.insert(p["doi"].to_string().to_lowercase()) {
                        continue;
                    }
                    let authors = p["authors"].as_array().map(Vec::as_slice).unwrap_or_default();
                    // Each name in braces, because some are written with the family name first.
                    let mut names: Vec<String> = authors.iter().map(|a| format!("{{{}}}", text(a))).collect();
                    if p["author_count"].as_u64() > Some(authors.len() as u64) {
                        names.push("others".into());
                    }
                    out += &format!("\n@article{{{id}_{},\n  title = {{{}}},\n  author = {{{}}},\n  journal = {{{}}},\n  year = {{{}}},\n  doi = {{{}}}\n}}\n", i + 1, text(&p["title"]), names.join(" and "), text(&p["journal"]), text(&p["year"]), cell(&p["doi"]));
                }
            }
            Ok(Answer::Text("application/x-bibtex; charset=utf-8", out))
        }
        _ => bad("format is json, tsv or bibtex"),
    }
}

/// Every option of a request for tree sequences.
pub const TREE_OPTIONS: [&str; 19] = ["sequence", "difference", "region", "include", "unvalidated", "likely_errors", "non_fungi", "complete", "min_samples", "min_studies", "limit", "choose",
    "country", "state", "material", "habitat", "host", "study", "format"];

/// Reads what a tree is to hold: the pasted sequence without its name, and the choices.
pub fn wish(ask: &Value) -> Result<(String, Wish), Refusal> {
    let Some(fields) = ask.as_object() else { return bad("the request is a JSON object with a sequence") };
    if let Some(k) = fields.keys().find(|k| !TREE_OPTIONS.contains(&k.as_str())) {
        return bad(format!("there is no option {k:?} here. Options: {}", TREE_OPTIONS.join(", ")));
    }
    let text = |name: &str| match &ask[name] {
        Value::Null => Ok(None),
        Value::String(s) => Ok(Some(s.trim()).filter(|s| !s.is_empty())),
        _ => bad(format!("{name} is text")),
    };
    let one_of = |name: &str, first: &str, second: &str| match text(name)? {
        None => Ok(false),
        Some(v) if v == first => Ok(false),
        Some(v) if v == second => Ok(true),
        Some(_) => bad(format!("{name} is {first} or {second}")),
    };
    let whole = |name: &str, default: usize, from: usize, most: usize| match &ask[name] {
        Value::Null => Ok(default),
        v => v.as_u64().map(|n| n as usize).filter(|n| (from..=most).contains(n)).ok_or_else(|| Refusal::Bad(format!("{name} is a whole number from {from} to {most}"))),
    };
    let difference = share(&ask["difference"], WIDEST)?;
    let regions = regions(text("region")?)?;
    let kinds: Vec<Kind> = match &ask["include"] {
        Value::Null => Kind::ALL.iter().map(|k| k.1).collect(),
        Value::Array(list) if !list.is_empty() => list.iter().map(|x| Kind::ALL.iter().find(|k| x == k.0).map(|k| k.1)).collect::<Option<_>>()
            .ok_or_else(|| Refusal::Bad("include is a list of specimens, types and samples".into()))?,
        _ => return bad("include is a list of specimens, types and samples"),
    };
    let mut only = Vec::new();
    for name in ["country", "state", "material", "habitat", "host", "study"] {
        only.extend(text(name)?.map(|v| (name.to_owned(), v.to_owned())));
    }
    let mut sequences = read(&ask["sequence"])?;
    if sequences.len() > 1 {
        return bad("a tree is for one sequence at a time");
    }
    Ok((sequences.remove(0).1, Wish {
        difference, regions, kinds, only,
        unvalidated: one_of("unvalidated", "hide", "show")?, likely_errors: one_of("likely_errors", "hide", "show")?, non_fungi: asked(ask)?.others.map(|hide| !hide), complete: one_of("complete", "any", "only")?,
        min_samples: whole("min_samples", 1, 1, 1_000_000)?, min_studies: whole("min_studies", 1, 1, 1_000_000)?,
        most: whole("limit", TIPS, 3, MOST_TIPS)?, closest: one_of("choose", "spread", "closest")?,
    }))
}

/// The sequences for a tree with one pasted sequence: what a tree builder needs, as JSON or as FASTA.
pub fn tree_sequences(e: &Edition, body: &[u8]) -> Result<Answer, Refusal> {
    let ask: Value = serde_json::from_slice(body).map_err(|x| Refusal::Bad(format!("the request is not JSON: {x}")))?;
    let (bases, mut wish) = wish(&ask)?;
    let fasta = match ask["format"].as_str() {
        None if ask["format"].is_null() => false,
        Some("json") => false,
        Some("fasta") => true,
        _ => return bad("format is json or fasta"),
    };
    let mut found = e.for_tree(&bases, &mut wish)?;
    if fasta {
        return Ok(Answer::Text(PLAIN, found["fasta"].as_str().unwrap_or("").to_owned()));
    }
    found.as_object_mut().expect("an object").remove("fasta");
    Ok(Answer::Json(found))
}

/// How far a saved result can look: what the search page's own list offers, because it has to show the one that was used.
const SAVED_LIMITS: [f64; 5] = [0.0, 0.01, 0.02, 0.03, 0.05];

/// What a version of a search is made with, from the request for one: the options of `to_save` without the sequence, and what is said of it in the list
/// of versions. Two versions with the same `about` would hold the same.
pub fn version_of(e: &Edition, ask: &Value) -> Result<(Value, Value), Refusal> {
    let difference = share(&ask["difference"], 0.03)?;
    if !SAVED_LIMITS.contains(&difference) {
        return bad("the difference of a saved result is 0, 0.01, 0.02, 0.03 or 0.05");
    }
    let omit = asked(ask)?;
    let shown = |left_out: Option<bool>| left_out == Some(false);
    let mut options = json!({"difference": difference, "genbank": "show"});
    for (name, on) in [("likely_errors", shown(omit.errors)), ("non_fungi", shown(omit.others))] {
        if on {
            options[name] = "show".into();
        }
    }
    let about = json!({"edition": e.name(), "specimens_read": e.specimens_read(), "difference": difference, "likely_errors": shown(omit.errors), "non_fungi": shown(omit.others)});
    Ok((options, about))
}

/// The sequences of a saved search, as the search page reads them.
pub fn pasted(text: &str) -> Result<Vec<String>, Refusal> {
    Ok(read(&text.into())?.into_iter().map(|x| x.1).collect())
}

/// A search to save as a result: one sequence, and how far to look.
pub fn to_save(e: &Edition, body: &[u8], merging: Option<Value>) -> Result<Value, Refusal> {
    let ask = Value::Object(object(body)?);
    if let Some(k) = ask.as_object().expect("an object").keys().find(|k| !["sequence", "difference", "likely_errors", "non_fungi", "genbank"].contains(&k.as_str())) {
        return bad(format!("there is no option {k:?} here. Options: sequence, difference, likely_errors, non_fungi, genbank"));
    }
    let mut sequences = read(&ask["sequence"])?;
    if sequences.len() > 1 {
        return bad("a result is saved for one sequence at a time");
    }
    let difference = share(&ask["difference"], 0.03)?;
    if !SAVED_LIMITS.contains(&difference) {
        return bad("the difference of a saved result is 0, 0.01, 0.02, 0.03 or 0.05");
    }
    let mut whole = e.whole(&sequences.remove(0).1, difference, asked(&ask)?)?;
    if let Some(options) = merging {
        let mut question = options.clone();
        let Some(fields) = question.as_object_mut() else { return bad("merged is an object with the options of /merged") };
        fields.insert("sequence".into(), ask["sequence"].clone());
        fields.insert("difference".into(), difference.into());
        let Answer::Json(answer) = merged(e, question.to_string().as_bytes())? else { unreachable!("it answers with JSON") };
        whole["merged"] = json!({"options": options, "answer": answer});
    }
    Ok(whole)
}

/// Whether to leave out likely errors and what is likely not a fungus, where the request says.
fn asked(ask: &Value) -> Result<Omit, Refusal> {
    let hide = |name: &str| match ask[name].as_str().map(str::trim) {
        None if ask[name].is_null() => Ok(None),
        Some("") => Ok(None),
        Some("show") => Ok(Some(false)),
        Some("hide") => Ok(Some(true)),
        _ => bad(format!("{name} is show or hide")),
    };
    let show = |name: &str| match &ask[name] {
        Value::Null => Ok(false),
        v if v == "hide" => Ok(false),
        v if v == "show" => Ok(true),
        _ => bad(format!("{name} is show or hide")),
    };
    Ok(Omit { errors: hide("likely_errors")?, others: hide("non_fungi")?, set_aside: show("set_aside")?, genbank: show("genbank")? })
}

/// How many sequences lie at each distance from one sequence, out to 10%, and where the next cluster starts.
pub fn distances(e: &Edition, body: &[u8]) -> Result<Answer, Refusal> {
    let fields = Value::Object(object(body)?);
    let (bases, region, hide) = compared(&fields, "distances are counted", &[])?;
    Ok(Answer::Json(e.distances(&bases, region, share(&fields["difference"], 0.03)?, hide, &Default::default())?))
}

/// One sequence, the region of it to compare, or none for both of ITS, and what to leave out. `own` are the options besides those.
fn compared(fields: &Value, what: &str, own: &[&str]) -> Result<(String, Option<usize>, Omit), Refusal> {
    let options = [&["sequence", "region", "difference", "likely_errors", "non_fungi"], own].concat();
    if let Some(k) = fields.as_object().expect("an object").keys().find(|k| !options.contains(&k.as_str())) {
        return bad(format!("there is no option {k:?} here. Options: {}", options.join(", ")));
    }
    let region = match fields["region"].as_str() {
        Some("both") => None,
        Some(name) if region_of(name).is_some() => region_of(name),
        _ => return bad(REGION),
    };
    let hide = asked(fields)?;
    let mut sequences = read(&fields["sequence"])?;
    if sequences.len() > 1 {
        return bad(format!("{what} for one sequence at a time"));
    }
    Ok((sequences.remove(0).1, region, hide))
}

/// Every match at least as alike as `identity`, added up, however many more they are than a search lists.
pub fn merged(e: &Edition, body: &[u8]) -> Result<Answer, Refusal> {
    let fields = Value::Object(object(body)?);
    let (bases, region, hide) = compared(&fields, "matches are merged", &["identity", "specimens"])?;
    let Some(identity) = fields["identity"].as_f64().filter(|x| (50.0..=100.0).contains(x)) else { return bad("identity is a percentage from 50 to 100, such as 99.2") };
    let only_specimens = match &fields["specimens"] {
        Value::Null => false,
        x if x == "only" => true,
        _ => return bad("specimens is only, or left out"),
    };
    Ok(Answer::Json(e.merged(&bases, region, share(&fields["difference"], 0.03)?, &Merging { identity, only_specimens }, hide)?))
}

/// Lists of up to `MOST_LISTED` sequence IDs by region, from a request that may have nothing else: the regions, and each sequence with its own.
fn listed(fields: &serde_json::Map<String, Value>) -> Result<(Vec<usize>, Vec<(usize, String)>), Refusal> {
    let (mut among, mut sequences) = (Vec::new(), Vec::new());
    for (name, ids) in fields {
        let Some(region) = region_of(name) else { return Err(Refusal::Bad(format!("there is no option {name:?} here. Options: {}", REGIONS.join(", ")))) };
        let ids: Option<Vec<_>> = ids.as_array().filter(|a| a.len() <= MOST_LISTED).and_then(|a| a.iter().map(|x| Some((region, x.as_str()?.to_owned()))).collect());
        let Some(ids) = ids else { return Err(Refusal::Bad(format!("{name} is a list of up to {MOST_LISTED} sequence IDs"))) };
        among.push(region);
        sequences.extend(ids);
    }
    if among.is_empty() {
        return Err(Refusal::Bad("the request is a JSON object with a list of IDs for one or more regions, such as ITS1 and ITS2".into()));
    }
    Ok((among, sequences))
}

fn object(body: &[u8]) -> Result<serde_json::Map<String, Value>, Refusal> {
    match serde_json::from_slice(body) {
        Ok(Value::Object(fields)) => Ok(fields),
        Ok(_) => Err(Refusal::Bad("the request is a JSON object".into())),
        Err(x) => Err(Refusal::Bad(format!("the request is not JSON: {x}"))),
    }
}

/// The samples that hold any of some sequences, each counted once: what a group of matches adds up to.
pub fn together(e: &Edition, body: &[u8]) -> Result<Answer, Refusal> {
    let (among, sequences) = listed(&object(body)?)?;
    Ok(Answer::Json(e.together(&among, &sequences)?))
}

/// Most records whose spots are given at once. A search lists up to `MOST_LISTED` sequences of a region, and a common one is on hundreds.
const MOST_RECORDS: usize = 50_000;

/// Most sequences of one species. The largest on MycoMap.org had about 1,600 in December 2026.
const MOST_OF_SPECIES: usize = 3000;

/// Where the DNA of a species' specimens was found, for MycoMap.org's page of it, which sends the sequences.
pub fn species_dna(e: &Edition, body: &[u8]) -> Result<Answer, Refusal> {
    let fields = object(body)?;
    if let Some(k) = fields.keys().find(|k| !["name", "names", "sequences", "without_shared"].contains(&k.as_str())) {
        return bad(format!("there is no field {k:?} here. Fields: name, names, sequences, without_shared"));
    }
    let without_shared = match fields.get("without_shared") {
        None => false,
        Some(Value::Bool(b)) => *b,
        Some(_) => return bad("without_shared is true or false"),
    };
    let list = |field: &str, most: usize| fields.get(field).and_then(Value::as_array).filter(|a| a.len() <= most)
        .and_then(|a| a.iter().map(|v| v.as_str().map(str::to_owned)).collect::<Option<Vec<String>>>());
    let Some(name) = fields.get("name").and_then(Value::as_str).map(str::trim).filter(|n| !n.is_empty()) else { return bad("name is the species' name") };
    let names = if fields.contains_key("names") { list("names", 1000) } else { Some(Vec::new()) };
    let Some(mut names) = names else { return bad("names is a list of up to 1000 names") };
    let Some(sequences) = list("sequences", MOST_OF_SPECIES) else { return bad(format!("sequences is a list of up to {MOST_OF_SPECIES} MycoMap sequence numbers, such as \"MM104234\"")) };
    names.push(name.to_owned());
    Ok(Answer::Json(e.species_dna(name, &names, &sequences, without_shared)?))
}

/// Each find of some sequences, for the map of a group of matches.
pub fn finds(e: &Edition, body: &[u8]) -> Result<Answer, Refusal> {
    let mut fields = object(body)?;
    let records = fields.remove("records").unwrap_or_else(|| Value::Array(Vec::new()));
    let ids: Option<Vec<&str>> = records.as_array().filter(|a| a.len() <= MOST_RECORDS).and_then(|a| a.iter().map(Value::as_str).collect());
    let Some(ids) = ids else { return bad(format!("records is a list of up to {MOST_RECORDS} record IDs")) };
    Ok(Answer::Json(e.finds(&listed(&fields)?.1, &ids)?))
}

/// The tags of some MycoMap sequences: dominant, verified secondary or verified non-target.
pub fn tags(e: &Edition, body: &[u8]) -> Result<Answer, Refusal> {
    let most = crate::edition::verified::MOST_TAGS;
    let fields = object(body)?;
    let ids: Option<Vec<&str>> = fields.get("ids").and_then(Value::as_array).filter(|a| a.len() <= most).and_then(|a| a.iter().map(Value::as_str).collect());
    let Some(ids) = ids else { return bad(format!("ids is a list of up to {most} MM numbers")) };
    Ok(Answer::Json(e.tags_of(&ids)?))
}

/// Where the regions of the edition lie in one sequence, for the map under the search box.
pub fn place(e: &Edition, body: &[u8]) -> Result<Answer, Refusal> {
    match std::str::from_utf8(body) {
        Ok(text) if text.len() <= 2 * LONGEST => Ok(Answer::Json(e.place(&text.split_whitespace().collect::<String>())?)),
        _ => bad(format!("send up to {LONGEST} bases as text")),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_study_links_to_the_archive_that_keeps_it() {
        for (study, page, name) in [
            ("SRP1", "https://www.ncbi.nlm.nih.gov/sra/?term=SRP1", "NCBI Sequence Read Archive"),
            ("NEON-DP1.10108.001", "https://data.neonscience.org/data-products/DP1.10108.001", "NEON data portal"),
            ("dryad.68k7g", "https://doi.org/10.5061/dryad.68k7g", "Dryad"),
            ("zenodo.3631861", "https://doi.org/10.5281/zenodo.3631861", "Zenodo"),
            ("figshare.4981592", "https://doi.org/10.6084/m9.figshare.4981592", "figshare"),
            ("qiita.10119", "https://qiita.ucsd.edu/public/?study_id=10119", "Qiita"),
            ("wyoming.za14-6p32", "https://doi.org/10.15786/za14-6p32", "University of Wyoming"),
            ("AADC-3713", "https://doi.org/10.4225/15/526F42ADA05B1", "Australian Antarctic Data Centre"),
            ("landcare.manuka-soils", "https://doi.org/10.7931/zkbm-3985", "Landcare Research"),
            ("CNP0000490", "https://db.cngb.org/search/project/CNP0000490/", "China National GeneBank"),
        ] {
            assert_eq!(archive_page(study), (page.to_string(), name));
        }
    }

    #[test]
    fn pasted_text_is_read_as_fasta_with_or_without_names() {
        let read = |t: &str| super::read(&t.into()).unwrap();
        assert_eq!(read("ACGT\n 11 acgt\n"), [("Sequence 1".into(), "ACGTacgt".into())]);
        assert_eq!(read(">one\nAC GT\n>\nTT\n"), [("one".into(), "ACGT".into()), ("Sequence 2".into(), "TT".into())]);
        assert!(super::read(&"".into()).is_err());
        assert!(super::read(&Value::from(vec!["ACGT"; MOST_SEQUENCES + 1])).is_err());
    }

    #[test]
    fn a_misspelled_option_is_refused_not_ignored() {
        let q = Query::from([("sate".into(), "Ohio".into())]);
        assert!(matches!(known(&q, &["state"]), Err(Refusal::Bad(m)) if m.contains("sate")));
    }

    #[test]
    fn a_page_is_read_as_its_words_without_its_drawings() {
        let page = "<head><title>No</title></head><main class=\"x\"><h1>What  counts</h1>\n<p>One <b>exact</b> sequence, <i>not</i> two &amp; more.</p><svg><text>no</text></svg><ul><li>First</li><li><b>2</b>samples</li></ul></main><footer>no</footer>";
        assert_eq!(words_of(page), "What counts\nOne exact sequence, not two & more.\n- First\n- 2 samples\n");
    }

    #[test]
    fn a_table_cell_never_breaks_its_row() {
        assert_eq!(cell(&json!(["a\tb", 2, null])), "a b; 2; ");
    }
}
