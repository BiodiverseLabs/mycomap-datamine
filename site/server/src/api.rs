//! The API, version 1. The pages use these same addresses.

use crate::edition::{Edition, Refusal, LONGEST, MOST_LISTED, MOST_SEQUENCES, WIDEST};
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

fn region(q: &Query) -> Result<Option<usize>, Refusal> {
    match q.get("region").map(|r| r.to_ascii_uppercase()).as_deref() {
        None => Ok(None),
        Some("ITS1") => Ok(Some(0)),
        Some("ITS2") => Ok(Some(1)),
        Some(_) => bad("region is ITS1 or ITS2"),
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
        out += &(columns.iter().map(|c| cell(&r[*c])).collect::<Vec<_>>().join("\t") + "\n");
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

pub fn sequence(e: &Edition, library: &Library, id: &str, q: &Query) -> Result<Answer, Refusal> {
    known(q, &["region", "format"])?;
    if q.get("format").is_some_and(|f| f == "tsv") {
        return Ok(table(&SAMPLE_COLUMNS, &e.samples_of(id, region(q)?, 0, usize::MAX)?.1));
    }
    let mut s = e.sequence(id, region(q)?)?;
    library.link(&mut s["studies"]);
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
        None => bad("region is ITS1 or ITS2"),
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

/// The repeated sequences found in one study. likely_errors=hide leaves out those that are probably one-base machine errors.
pub fn study_sequences(e: &Edition, id: &str, q: &Query) -> Result<Answer, Refusal> {
    known(q, &["region", "likely_errors", "limit", "offset", "format"])?;
    let (study, region) = (e.study(id)?, region(q)?);
    let unflagged = match q.get("likely_errors").map(String::as_str).unwrap_or("show") {
        "show" => false,
        "hide" => true,
        _ => return bad("likely_errors is show or hide"),
    };
    let id = study["id"].as_str().unwrap_or("");
    let (offset, limit) = page(q)?;
    let (total, rows) = e.found_in_study(id, region, unflagged, offset, limit)?;
    let rows = rows.into_iter().map(|r| {
        let mut row = e.found_row(r)?;
        e.in_own_controls(id, &mut row);
        Ok(row)
    }).collect::<Result<Vec<_>, Refusal>>()?;
    one_page(e, "sequences", &rows, total, offset, q, &["id", "region", "length", "reads_here", "samples_here", "samples", "studies", "likely_error", "negative_controls", "mock_communities",
        "own_negative_reads", "own_negative_runs", "own_positive_reads", "own_positive_runs", "specimen_name", "specimens"])
}

pub fn releases(e: &Edition) -> Answer {
    let m = &e.manifest;
    Answer::Json(json!({"edition": m["edition"], "made": m["made"], "preview": true, "counts": m["counts"], "specimens_read": e.specimens_read(),
        "note": "A preview from the samples searched so far. Not for citation: addresses and columns may still change."}))
}

/// The sequences of a search: FASTA text, or a list of texts and {name, bases}.
fn read(sequences: &Value) -> Result<Vec<(String, String)>, Refusal> {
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
    if out.len() > MOST_SEQUENCES {
        return bad(format!("that is {} sequences; a search takes up to {MOST_SEQUENCES}", out.len()));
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

/// Searches each sequence. One that cannot be searched gets an error of its own and does not stop the others.
pub fn search(e: &Edition, body: &[u8]) -> Result<Answer, Refusal> {
    let ask: Value = serde_json::from_slice(body).map_err(|x| Refusal::Bad(format!("the request is not JSON: {x}")))?;
    let Some(fields) = ask.as_object() else { return bad("the request is a JSON object with sequences") };
    if let Some(k) = fields.keys().find(|k| !["sequences", "difference"].contains(&k.as_str())) {
        return bad(format!("there is no option {k:?} here. Options: sequences, difference"));
    }
    let difference = share(&ask["difference"], 0.03)?;
    let results: Vec<Value> = read(&ask["sequences"])?.into_iter().map(|(name, bases)| match e.find(&bases, difference) {
        Ok(mut found) => {
            found["name"] = name.into();
            found
        }
        Err(Refusal::Bad(m)) => json!({"name": name, "error": m}),
        Err(other) => json!({"name": name, "error": format!("{other:?}")}),
    }).collect();
    Ok(Answer::Json(json!({"edition": e.name(), "difference": difference, "results": results})))
}

/// Every option of a request for tree sequences.
pub const TREE_OPTIONS: [&str; 18] = ["sequence", "difference", "region", "include", "unvalidated", "likely_errors", "complete", "min_samples", "min_studies", "limit", "choose",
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
    let regions = match text("region")?.map(str::to_ascii_uppercase).as_deref() {
        None => vec![],
        Some("BOTH") => vec![0, 1],
        Some("ITS1") => vec![0],
        Some("ITS2") => vec![1],
        Some(_) => return bad("region is ITS1, ITS2 or both"),
    };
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
        unvalidated: one_of("unvalidated", "hide", "show")?, likely_errors: one_of("likely_errors", "hide", "show")?, complete: one_of("complete", "any", "only")?,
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

/// How many sequences lie at each distance from one sequence, out to 10%, and where the next cluster starts.
pub fn distances(e: &Edition, body: &[u8]) -> Result<Answer, Refusal> {
    let fields = Value::Object(object(body)?);
    if let Some(k) = fields.as_object().expect("an object").keys().find(|k| !["sequence", "region", "difference", "likely_errors"].contains(&k.as_str())) {
        return bad(format!("there is no option {k:?} here. Options: sequence, region, difference, likely_errors"));
    }
    let region = match fields["region"].as_str() {
        Some("ITS1") => Some(0),
        Some("ITS2") => Some(1),
        Some("both") => None,
        _ => return bad("region is ITS1, ITS2 or both"),
    };
    let hide = match &fields["likely_errors"] {
        Value::Null => false,
        v if v == "show" => false,
        v if v == "hide" => true,
        _ => return bad("likely_errors is show or hide"),
    };
    let mut sequences = read(&fields["sequence"])?;
    if sequences.len() > 1 {
        return bad("distances are counted for one sequence at a time");
    }
    Ok(Answer::Json(e.distances(&sequences.remove(0).1, region, share(&fields["difference"], 0.03)?, hide)?))
}

/// Lists of up to `MOST_LISTED` sequence IDs by region, from a request that may have nothing else: the regions, and each sequence with its own.
fn listed(fields: &serde_json::Map<String, Value>) -> Result<(Vec<usize>, Vec<(usize, String)>), Refusal> {
    let (mut among, mut sequences) = (Vec::new(), Vec::new());
    for (name, ids) in fields {
        let region = match name.as_str() {
            "ITS1" => 0,
            "ITS2" => 1,
            _ => return Err(Refusal::Bad(format!("there is no option {name:?} here. Options: ITS1, ITS2"))),
        };
        let ids: Option<Vec<_>> = ids.as_array().filter(|a| a.len() <= MOST_LISTED).and_then(|a| a.iter().map(|x| Some((region, x.as_str()?.to_owned()))).collect());
        let Some(ids) = ids else { return Err(Refusal::Bad(format!("{name} is a list of up to {MOST_LISTED} sequence IDs"))) };
        among.push(region);
        sequences.extend(ids);
    }
    if among.is_empty() {
        return Err(Refusal::Bad("the request is a JSON object with a list of IDs for ITS1, ITS2 or both".into()));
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

/// Each find of some sequences, for the map of a group of matches.
pub fn finds(e: &Edition, body: &[u8]) -> Result<Answer, Refusal> {
    let mut fields = object(body)?;
    let records = fields.remove("records").unwrap_or_else(|| Value::Array(Vec::new()));
    let ids: Option<Vec<&str>> = records.as_array().filter(|a| a.len() <= MOST_RECORDS).and_then(|a| a.iter().map(Value::as_str).collect());
    let Some(ids) = ids else { return bad(format!("records is a list of up to {MOST_RECORDS} record IDs")) };
    Ok(Answer::Json(e.finds(&listed(&fields)?.1, &ids)?))
}

/// Where ITS1 and ITS2 lie in one sequence, for the map under the search box.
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
