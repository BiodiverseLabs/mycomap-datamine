//! The API, version 1. The pages use these same addresses.

use crate::edition::{Edition, Refusal, LONGEST, MOST_SEQUENCES, WIDEST};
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
    let (total, offset, limit) = (rows.len(), number(q, "offset", 0, 1_000_000)?, number(q, "limit", 100, 5000)?);
    let rows: Vec<Value> = rows.into_iter().skip(offset).take(limit).collect();
    match q.get("format").map(String::as_str).unwrap_or("json") {
        "json" => Ok(Answer::Json(json!({"edition": e.name(), "total": total, "offset": offset, name: rows}))),
        "tsv" => Ok(table(columns, &rows)),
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
    let mut s = e.sequence(id, region(q)?)?;
    library.link(&mut s["studies"]);
    match q.get("format").map(String::as_str).unwrap_or("json") {
        "json" => Ok(Answer::Json(s)),
        "fasta" => Ok(Answer::Text(PLAIN, format!(">DM{} {}\n{}\n", cell(&s["id"]), cell(&s["region"]), cell(&s["bases"])))),
        "tsv" => Ok(table(&SAMPLE_COLUMNS, s["samples"].as_array().unwrap_or(&Vec::new()))),
        _ => bad("format is json, fasta or tsv"),
    }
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
    known(q, &["q", "status", "country", "state", "region", "platform", "sampled", "habitat", "host", "limit", "offset", "format"])?;
    let words: Vec<String> = q.get("q").map(|t| t.to_lowercase().split_whitespace().map(str::to_owned).collect()).unwrap_or_default();
    let fields = [("status", "status"), ("country", "countries"), ("state", "places"), ("platform", "platforms"), ("sampled", "sampled"), ("habitat", "habitats"), ("host", "hosts")];
    let rows = e.studies.iter().filter(|s| {
        let text = [&s["title"], &s["center"], &s["id"], &s["bioproject"]].map(cell).join(" ").to_lowercase();
        words.iter().all(|w| text.contains(w))
            && fields.iter().all(|(option, field)| q.get(*option).is_none_or(|w| is(&s[*field], w)))
            && q.get("region").is_none_or(|w| cell(&s["region"]).split(", ").any(|r| r.eq_ignore_ascii_case(w)))
    }).cloned().collect();
    list(e, "studies", rows, q, &["id", "title", "bioproject", "center", "status", "places", "region", "platforms", "sampled", "habitats", "hosts", "samples", "reads", "reads_partial", "coordinates", "dated", "released"])
}

pub fn study(e: &Edition, id: &str) -> Result<Answer, Refusal> {
    let found = e.studies.iter().find(|s| is(&s["id"], id) || is(&s["bioproject"], id));
    found.map(|s| Answer::Json(s.clone())).ok_or_else(|| Refusal::Missing("no study in the catalog has that accession".into()))
}

pub fn releases(e: &Edition) -> Answer {
    let m = &e.manifest;
    Answer::Json(json!({"edition": m["edition"], "made": m["made"], "preview": true, "counts": m["counts"],
        "note": "A preview from the first pilot. Not for citation: addresses and columns may still change."}))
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

/// Searches each sequence. One that cannot be searched gets an error of its own and does not stop the others.
pub fn search(e: &Edition, body: &[u8]) -> Result<Answer, Refusal> {
    let ask: Value = serde_json::from_slice(body).map_err(|x| Refusal::Bad(format!("the request is not JSON: {x}")))?;
    let Some(fields) = ask.as_object() else { return bad("the request is a JSON object with sequences") };
    if let Some(k) = fields.keys().find(|k| !["sequences", "difference"].contains(&k.as_str())) {
        return bad(format!("there is no option {k:?} here. Options: sequences, difference"));
    }
    let difference = match &ask["difference"] {
        Value::Null => 0.03,
        v => v.as_f64().filter(|d| (0.0..=WIDEST).contains(d)).ok_or_else(|| Refusal::Bad(format!("difference is a share of the bases from 0 to {WIDEST}, such as 0.03")))?,
    };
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
    fn a_table_cell_never_breaks_its_row() {
        assert_eq!(cell(&json!(["a\tb", 2, null])), "a b; 2; ");
    }
}
