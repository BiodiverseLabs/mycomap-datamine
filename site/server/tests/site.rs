//! The whole site over a small made-up edition: who gets in, and what each address answers.

use axum::{body::Body, http::Request, Router};
use base64::{engine::general_purpose::URL_SAFE_NO_PAD, Engine};
use datamine_server::{account::Account, auth::{now, Access}, current::Current, edition::{identify, narrow::Narrow, Edition}, feedback::Feedback, keys::Keys, library::Library, members::{Members, Times}, mycoblast::MycoBlast, reports::Reports, results::Results, searches::Searches, site::{self, Services}, species::Species, trees::Trees, uploads::Uploads};
use ed25519_dalek::{pkcs8::{spki::der::pem::LineEnding, EncodePublicKey}, Signer, SigningKey};
use http_body_util::BodyExt;
use its_search::{dna, segment};
use serde_json::{json, Value};
use sha2::{Digest, Sha256};
use std::collections::HashMap;
use std::path::{Path, PathBuf};
use std::sync::{Arc, Mutex};
use std::time::Duration;
use tower::ServiceExt;

const WEB: &str = concat!(env!("CARGO_MANIFEST_DIR"), "/../web");

fn hex(b: &[u8]) -> String {
    b.iter().map(|x| format!("{x:02x}")).collect()
}

/// A made-up sequence, always the same for one seed.
fn bases(mut seed: u64, length: usize) -> String {
    (0..length).map(|_| {
        seed = seed.wrapping_mul(6364136223846793005).wrapping_add(1442695040888963407);
        "ACGT".as_bytes()[(seed >> 33) as usize % 4] as char
    }).collect()
}

fn change(s: &str, at: usize) -> String {
    let mut b = s.as_bytes().to_vec();
    b[at] = if b[at] == b'A' { b'C' } else { b'A' };
    String::from_utf8(b).unwrap()
}

struct Sequences {
    /// In three samples of two studies, and on a named specimen.
    shared: String,
    /// One base from `shared`, in one of the same samples with far fewer reads. No specimen.
    neighbour: String,
    /// Only on a flagged specimen, cut short at its end.
    partial: String,
    /// Four bases from `shared`, in public samples and on a specimen. Only in the edition named "crowded".
    far: String,
}

/// 1,100 sequences one or two bases from `s`.
fn crowd(s: &str) -> Vec<String> {
    (0..1100).map(|i| match i / 199 { 0 => change(s, if i < 100 { i } else { i + 1 }), n => change(&change(s, i % 199), i % 199 + 1 + (n - 1) % (199 - i % 199)) }).collect::<std::collections::BTreeSet<_>>().into_iter().collect()
}

fn sequences() -> Sequences {
    let shared = bases(1, 200);
    Sequences { neighbour: change(&shared, 100), far: [20, 60, 140, 180].iter().fold(shared.clone(), |s, at| change(&s, *at)), shared, partial: bases(2, 180) }
}

/// Writes the edition the way site/edition/build.py does, with its own table definitions.
fn edition(name: &str) -> PathBuf {
    let folder = std::env::temp_dir().join(format!("datamine-test-{}-{name}", std::process::id()));
    let _ = std::fs::remove_dir_all(&folder);
    for d in ["pages", "downloads"] {
        std::fs::create_dir_all(folder.join(d)).unwrap();
    }
    let s = sequences();
    let save = |file: &str, list: &[(&str, u8)]| -> Vec<u32> {
        let input: Vec<_> = list.iter().map(|(b, open)| (dna::parse(b.as_bytes()).unwrap(), *open)).collect();
        let (made, numbers) = segment::build(&input, true).unwrap();
        std::fs::write(folder.join(file), made).unwrap();
        numbers
    };
    // Two segments, as when one cannot hold every sequence.
    save("samples.ITS2.seg", &[(&s.shared, 0)]);
    let mut second = vec![s.neighbour.clone()];
    let mut whole = vec![(s.shared.clone(), 0), (s.partial.clone(), 2)];
    if name.starts_with("crowded") {
        second.extend(crowd(&s.shared));
        whole.push((s.far.clone(), 0));
        second.push(s.far.clone());
    }
    if name == "stops-at-the-boundary" {
        whole.push((s.shared.clone(), 1));
    }
    if name == "species" {
        whole.extend([(s.neighbour.clone(), 0), (bases(3, 190), 0)]);
    }
    let numbers = save("samples.ITS2.1.seg", &second.iter().map(|b| (b.as_str(), 0)).collect::<Vec<_>>());
    let samples = [0, segment::number(1, numbers[0] as usize) as u32];
    if name.starts_with("grouped") {
        // As site/edition/groups.py leaves it: the common sequence is a plant and its neighbour a fungus, or the other way round.
        let (common, neighbour) = if name == "grouped" { (2, 1) } else { (1, 2) };
        for (file, marks) in [("samples.ITS1.seg.groups", vec![]), ("samples.ITS2.seg.groups", vec![common]), ("samples.ITS2.1.seg.groups", vec![neighbour])] {
            std::fs::write(folder.join(file), marks).unwrap();
        }
        // An edition of 2026-12-26 to 28 has the names where the study catalog keeps its own groups.
        std::fs::write(folder.join(if name == "grouped" { "pages/groups.json" } else { "pages/likely-groups.json" }), r#"{"names": ["unclear", "fungus", "plant"]}"#).unwrap();
    }
    let vouchers = save("vouchers.ITS2.seg", &whole.iter().map(|(b, open)| (b.as_str(), *open)).collect::<Vec<_>>());
    save("samples.ITS1.seg", &[]);
    save("vouchers.ITS1.seg", &[]);

    let build = include_str!("../../edition/build.py");
    let schema = build.split("SCHEMA = \"\"\"").nth(1).unwrap().split("\"\"\"").next().unwrap();
    let db = rusqlite::Connection::open(folder.join("datamine.sqlite")).unwrap();
    db.execute_batch(schema).unwrap();
    for (b, collection, number, open) in [(&s.shared, 1, samples[0], 0), (&s.neighbour, 1, samples[1], 0), (&s.shared, 0, vouchers[0], 0), (&s.partial, 0, vouchers[1], 2)] {
        db.execute("insert into sequence values (?, 2, ?, ?, ?)", rusqlite::params![identify(b).to_vec(), collection, number, open]).unwrap();
    }
    if name.starts_with("crowded") {
        for (collection, number) in [(1, segment::number(1, numbers[second.len() - 1] as usize) as u32), (0, vouchers[2])] {
            db.execute("insert into sequence values (?, 2, ?, ?, 0)", rusqlite::params![identify(&s.far).to_vec(), collection, number]).unwrap();
        }
    }
    if name == "stops-at-the-boundary" {
        db.execute("insert into sequence values (?, 2, 0, ?, 1)", rusqlite::params![identify(&s.shared).to_vec(), vouchers[2]]).unwrap();
        db.execute("insert into record values (4, 'MM4', ?)", [json!({"id": "MM4", "source": "mycomap", "name": "Psathyrella candolleana", "marks": 9}).to_string()]).unwrap();
        db.execute("insert into link values (2, ?, 4)", [vouchers[2]]).unwrap();
    }
    if name == "species" {
        // Its neighbour is a second variant that two specimens of another species have too, and one of the specimens also holds a yeast that nobody flagged.
        for (b, number) in [(&s.neighbour, vouchers[2]), (&bases(3, 190), vouchers[3])] {
            db.execute("insert into sequence values (?, 2, 0, ?, 0)", rusqlite::params![identify(b).to_vec(), number]).unwrap();
        }
        let p = "Psathyrella candolleana";
        for (n, id, called, of, marks, flags, at) in [(4, "MM4", p, "mo:7", 9, "", 0), (5, "MM5", p, "mo:8", 9, "", 2), (6, "MM6", p, "mo:8", 9, "", 3), (7, "MM7", "Candolleomyces typhae", "mo:9", 9, "", 2),
            (8, "MM8", "Candolleomyces typhae", "mo:10", 9, "", 2), (9, "MM9", "Candida sp.", "mo:8", 1, "", 3), (10, "MM10", p, "mo:11", 1, "Non-target", 0), (11, "MM11", p, "mo:12", 0, "", 0)] {
            // The copy on Mushroom Observer of the specimen that MM1 is of.
            let facts = json!({"id": id, "source": "mycomap", "name": called, "observation": of, "specimen": if id == "MM4" { "MM1" } else { "" }, "marks": marks, "flags": flags});
            db.execute("insert into record values (?, ?, ?)", rusqlite::params![n, id, facts.to_string()]).unwrap();
            db.execute("insert into link values (2, ?, ?)", [vouchers[at], n]).unwrap();
        }
    }
    for (n, study, state) in [(0, "SRP1", "Indiana"), (1, "SRP1", "Ohio"), (2, "SRP2", "Ohio")] {
        let id = format!("SAMN{n}");
        let facts = json!({"id": id, "run": format!("SRR{n}"), "study": study, "country": "USA", "state": state, "material": if n < 2 { Some("soil") } else { None }, "its2_reads": 1000});
        db.execute("insert into sample values (?, ?, ?, ?, ?)", rusqlite::params![n, id, format!("SRR{n}"), study, facts.to_string()]).unwrap();
        db.execute("insert into found values (2, ?, ?, 100)", [samples[0], n]).unwrap();
    }
    db.execute("insert into found values (2, ?, 0, 2)", [samples[1]]).unwrap();
    db.execute("insert into studied select (select min(number) from sample t where t.study = s.study), sum(reads), region, f.number, count(*), f.number = ? from found f join sample s on s.number = f.sample group by s.study, region, f.number", [samples[1]]).unwrap();
    db.execute("insert into summary values (2, ?, 3, 2, 300, 1, 0), (2, ?, 1, 1, 2, 0, 0)", [samples[0], samples[1]]).unwrap();
    for n in &numbers[1..] {
        db.execute("insert into summary values (2, ?, 1, 1, 5, 0, 0)", [segment::number(1, *n as usize) as u32]).unwrap();
    }
    for (id, dois) in [("SRP1", vec!["10.1/held", "10.1/not-held"]), ("SRP2", vec![])] {
        let papers: Vec<Value> = dois.iter().map(|doi| json!({"title": "A paper", "doi": doi, "library_id": null})).collect();
        db.execute("insert into study values (?, ?)", [id, &json!({"id": id, "title": format!("Study {id}"), "center": if id == "SRP1" { "USDA-ARS" } else { "United States Department of Agriculture" }, "papers": papers}).to_string()]).unwrap();
    }
    let named = json!({"id": "MM1", "source": "mycomap", "name": "Psathyrella candolleana", "genus": "Psathyrella", "marks": 9, "map": [500, 400], "approximate": true});
    let flagged = json!({"id": "MM2", "source": "mycomap", "name": "Russula sp.", "genus": "Russula", "flags": "contaminated", "marks": 0});
    let copied_type = json!({"id": "MM3", "source": "mycomap", "name": "Psathyrella typica", "marks": 2});
    let type_record = json!({"id": "QB1", "source": "genbank", "name": "Psathyrella typica", "type_category": "isotype", "marks": 2});
    for (n, at, r) in [(0, 0, &named), (1, 1, &flagged), (2, 0, &copied_type), (3, 0, &type_record)] {
        db.execute("insert into record values (?, ?, ?)", rusqlite::params![n, r["id"].as_str(), r.to_string()]).unwrap();
        db.execute("insert into link values (2, ?, ?)", [vouchers[at], n]).unwrap();
    }
    if name.starts_with("linked") {
        // The same collection on Mushroom Observer, or somebody else's.
        let twin = json!({"id": "MM5", "source": "mycomap", "name": "Psathyrella candolleana", "observation": "mo:7", "specimen": if name == "linked" { "MM1" } else { "" }, "marks": 9});
        db.execute("insert into record values (4, 'MM5', ?)", [twin.to_string()]).unwrap();
        db.execute("insert into link values (2, ?, 4)", [vouchers[0]]).unwrap();
    }
    for (at, marks) in [(0, if name == "no-named-specimens" { 0 } else { 11 }), (1, 0)] {
        db.execute("insert into marks values (2, ?, ?)", [vouchers[at], marks]).unwrap();
    }
    if name.starts_with("updated-specimens") {
        // As site/edition/update_specimens.py leaves it: today's specimens in their own file, and older ones in the shared file.
        db.execute("attach ? as own", [folder.join("specimens.sqlite").to_str()]).unwrap();
        for t in ["sequence", "record", "marks", "link"] {
            db.execute_batch(&format!("create table own.{t} as select * from main.{t}")).unwrap();
        }
        db.execute_batch("delete from own.sequence where collection = 1; delete from main.sequence where collection = 0; delete from main.link; delete from main.marks;
            update main.record set facts = '{\"id\": \"old\", \"marks\": 0}'; insert into main.record values (99, 'MM99', '{}');").unwrap();
    }
    drop(db);

    let studies = json!([{"id": "SRP1", "title": "Soil fungi of Indiana", "bioproject": "PRJNA1", "status": "ready", "places": ["Indiana", "Ohio"], "countries": ["USA"], "region": "ITS2", "platforms": ["Illumina"]},
        {"id": "SRP2", "title": "Oak leaves", "bioproject": "PRJNA2", "status": "check", "places": ["Ohio"], "countries": ["USA"], "region": "ITS1, ITS2", "platforms": ["PacBio"]}]);
    std::fs::write(folder.join("pages/studies.json"), studies.to_string()).unwrap();
    let controls = json!({"SRP1": {"samples": [{"kind": "negative", "words": "blank", "run": "SRR9", "runs": 1, "runs_read": 1, "its2_reads": 5}, {"kind": "positive", "run": "SRR8", "runs": 1, "runs_read": 0}],
        "sequences": {hex(&identify(&s.shared)): [5, 1, 0, 0]}}});
    std::fs::write(folder.join("pages/controls.json"), controls.to_string()).unwrap();
    std::fs::write(folder.join("downloads/datamine-studies.csv"), "title\n").unwrap();
    // The list that build.py names: the folder holds more than one, and they don't cut every sequence alike.
    let list = build.split("\"sequences\", \"").nth(1).unwrap().split('"').next().unwrap();
    let flanks = Path::new(env!("CARGO_MANIFEST_DIR")).join("../../sequences").join(list);
    std::fs::copy(flanks, folder.join("flanks.tsv")).unwrap();

    let files: serde_json::Map<String, Value> = ["flanks.tsv", "vouchers.ITS1.seg", "vouchers.ITS2.seg", "samples.ITS1.seg", "samples.ITS2.seg", "samples.ITS2.1.seg", "pages/likely-groups.json", "pages/groups.json", "datamine.sqlite", "specimens.sqlite", "pages/studies.json", "downloads/datamine-studies.csv"]
        .iter().filter(|f| folder.join(f).exists()).map(|f| (f.to_string(), json!({"sha256": hex(&Sha256::digest(std::fs::read(folder.join(f)).unwrap()))}))).collect();
    let (sequences, records) = match name { "stops-at-the-boundary" => (5, 5), n if n.starts_with("linked") => (4, 5), n if n.starts_with("crowded") => (6, 4), _ => (4, 4) };
    let manifest = json!({"edition": name, "format": 1, "made": "2026-01-01", "counts": {"sequence": sequences, "found": 4, "record": records}, "files": files,
        "checks": [{"id": hex(&identify(&s.shared)[..16]), "samples": 3, "studies": 2}]});
    std::fs::write(folder.join("manifest.json"), manifest.to_string()).unwrap();
    folder
}

/// A mycomap.org that doesn't answer.
fn nowhere() -> Species {
    Species::new("http://127.0.0.1:9")
}

/// Nothing outside the edition.
fn alone() -> Services {
    Services { library: Library::default(), mycoblast: no_mycoblast(), species: nowhere(), current: Current::new("http://127.0.0.1:9"), trees: Trees::from_env(|_| None).0, keys: Keys::default(), searches: Searches::default(), results: Results::default(), news: None, account: Account::default(), members: Members::new("http://127.0.0.1:9", None, Times::default()), feedback: Feedback::default(), uploads: Uploads::default(), reports: Reports::default() }
}

fn no_mycoblast() -> MycoBlast {
    MycoBlast::from_env(|_| None)
}

fn site(name: &str, access: &str) -> Router {
    site_at(&edition(name), access)
}

fn site_at(folder: &Path, access: &str) -> Router {
    let (access, _) = Access::from_env(|k| (k == "DATAMINE_ACCESS").then(|| access.to_owned()));
    site::router(Edition::open(folder).unwrap(), alone(), access, Path::new(WEB)).unwrap()
}

async fn ask(app: &Router, method: &str, path: &str, body: &str) -> (u16, axum::http::HeaderMap, String) {
    let request = Request::builder().method(method).uri(path).header("content-type", "application/json").body(Body::from(body.to_owned())).unwrap();
    let r = app.clone().oneshot(request).await.unwrap();
    let (status, headers) = (r.status().as_u16(), r.headers().clone());
    let body = r.into_body().collect().await.unwrap().to_bytes();
    (status, headers, String::from_utf8_lossy(&body).into_owned())
}

async fn ask_as(app: &Router, cookie: &str, method: &str, path: &str, body: &str) -> (u16, axum::http::HeaderMap, String) {
    let request = Request::builder().method(method).uri(path).header("cookie", cookie).body(Body::from(body.to_owned())).unwrap();
    let r = app.clone().oneshot(request).await.unwrap();
    let (status, headers) = (r.status().as_u16(), r.headers().clone());
    (status, headers, String::from_utf8_lossy(&r.into_body().collect().await.unwrap().to_bytes()).into_owned())
}

async fn json_of(app: &Router, path: &str) -> (u16, Value) {
    let (status, _, body) = ask(app, "GET", path, "").await;
    (status, serde_json::from_str(&body).unwrap_or_else(|_| panic!("{path}: {body}")))
}

fn short(b: &str) -> String {
    hex(&identify(b)[..6])
}

#[tokio::test]
async fn a_sequence_of_its_says_what_it_likely_is_where_the_edition_knows() {
    let s = sequences();
    let (with, without) = (site("grouped", "open"), site("ungrouped", "open"));
    let search = json!({"sequences": s.shared}).to_string();
    let found = |body: String| -> Vec<(String, Value, Value)> {
        let v: Value = serde_json::from_str(&body).unwrap();
        v["results"][0]["pieces"].as_array().unwrap().iter().flat_map(|p| p["matches"].as_array().unwrap()).map(|m| (m["bases"].as_str().unwrap().to_owned(), m["group"].clone(), m["fungal"].clone())).collect()
    };
    let hits = found(ask(&with, "POST", "/api/v1/search", &search).await.2);
    assert_eq!(hits, [(s.shared.clone(), json!("plant"), json!("not fungal")), (s.neighbour.clone(), json!("fungus"), json!("fungal"))]);
    assert!(found(ask(&without, "POST", "/api/v1/search", &search).await.2).iter().all(|(_, group, fungal)| group.is_null() && fungal.is_null()));
    let page = json_of(&with, &format!("/api/v1/sequences/{}", short(&s.shared))).await.1;
    assert_eq!((&page["group"], &page["fungal"]), (&json!("plant"), &json!("not fungal")));
    let rows = json_of(&with, "/api/v1/studies/SRP1/sequences").await.1;
    assert_eq!(rows["sequences"].as_array().unwrap().iter().map(|r| r["group"].clone()).collect::<Vec<_>>(), [json!("plant"), json!("fungus")]);
}

#[tokio::test]
async fn specimens_updated_since_the_samples_were_counted_are_the_ones_shown() {
    let (before, after) = (edition("before-the-update"), edition("updated-specimens"));
    Edition::open(&after).unwrap().check(None).unwrap();
    let (before, after) = (site_at(&before, "open"), site_at(&after, "open"));
    let s = sequences();
    let same = |v: &Value| v.to_string().replace("before-the-update", "").replace("updated-specimens", "");
    for path in [format!("/api/v1/sequences/{}", short(&s.shared)), format!("/api/v1/sequences/{}", short(&s.partial)), "/api/v1/vouchers/MM1/matches".into(), "/api/v1/vouchers/QB1/matches".into()] {
        let ((was, a), (is, b)) = (json_of(&before, &path).await, json_of(&after, &path).await);
        assert_eq!((was, is), (200, 200), "{path}");
        assert_eq!(same(&a), same(&b), "{path}");
    }
    assert_eq!(json_of(&after, "/api/v1/vouchers/MM99/matches").await.0, 404, "a record that MycoMap.org no longer has is gone");
}

/// What site/edition/follow_changes.py writes after MM1 got another name, MM2 was taken down and MM200 came, for the edition "updated-specimens".
fn news(changes: &Path, goes_with: &str) {
    let (s, made) = (sequences(), changes.join(format!("made-{goes_with}")));
    std::fs::create_dir_all(&made).unwrap();
    let list = [(dna::parse(s.shared.as_bytes()).unwrap(), 0), (dna::parse(s.far.as_bytes()).unwrap(), 0)];
    let (segment, numbers) = segment::build(&list, true).unwrap();
    std::fs::write(made.join("vouchers.ITS2.seg"), segment).unwrap();
    std::fs::write(made.join("vouchers.ITS1.seg"), segment::build(&[], true).unwrap().0).unwrap();
    std::fs::write(made.join("news.json"), json!({"edition": goes_with, "read": "2026-01-02T00:00:00Z", "records": 3}).to_string()).unwrap();
    let db = rusqlite::Connection::open(made.join("news.sqlite")).unwrap();
    db.execute_batch("create table sequence (id blob, region int, collection int, number int, open_ends int); create table record (number int, id text, facts text);
        create table marks (region int, number int, marks int); create table link (region int, number int, record int); create table hidden (record integer primary key);
        insert into hidden values (0), (1);").unwrap();
    let renamed = json!({"id": "MM1", "source": "mycomap", "name": "Psathyrella nova", "genus": "Psathyrella", "marks": 9});
    let added = json!({"id": "MM200", "source": "mycomap", "name": "Psathyrella recens", "genus": "Psathyrella", "marks": 9});
    for (n, facts, bases) in [(0, renamed, &s.shared), (1, added, &s.far)] {
        let (number, record) = (segment::number(1, numbers[n] as usize) as u32, 4 + n as i64);
        db.execute("insert into record values (?, ?, ?)", rusqlite::params![record, facts["id"].as_str(), facts.to_string()]).unwrap();
        db.execute("insert into link values (2, ?, ?)", rusqlite::params![number, record]).unwrap();
        db.execute("insert into marks values (2, ?, 9)", [number]).unwrap();
        db.execute("insert into sequence values (?, 2, 0, ?, 0)", rusqlite::params![identify(bases).to_vec(), number]).unwrap();
    }
    // In the edition itself MM3 and the type are left with the first sequence, and nobody with MM2's.
    let old = segment::build(&[(dna::parse(s.shared.as_bytes()).unwrap(), 0), (dna::parse(s.partial.as_bytes()).unwrap(), 2)], true).unwrap().1;
    db.execute("insert into marks values (2, ?, 2), (2, ?, 128)", [old[0], old[1]]).unwrap();
    let _ = std::fs::remove_file(changes.join("current"));
    std::os::unix::fs::symlink(&made, changes.join("current")).unwrap();
}

#[tokio::test]
async fn specimens_that_changed_since_the_edition_was_made_are_shown_without_a_restart() {
    let folder = edition("updated-specimens-live");
    let changes = folder.join("changes");
    std::fs::create_dir_all(&changes).unwrap();
    let (access, _) = Access::from_env(|k| (k == "DATAMINE_ACCESS").then(|| "open".to_owned()));
    let services = Services { news: Some(site::News { folder: changes.clone(), every: std::time::Duration::from_millis(20) }), ..alone() };
    let app = site::router(Edition::open(&folder).unwrap(), services, access, Path::new(WEB)).unwrap();
    let s = sequences();
    let path = format!("/api/v1/sequences/{}", short(&s.shared));
    let read = |v: &Value| v["specimens_read"].clone();
    let names = |v: &Value| v.to_string().matches("Psathyrella nova").count();
    let far = json!({"sequences": s.far, "difference": 0.0}).to_string();
    let found = async |record: &str| json_of(&app, &format!("/api/v1/vouchers/{record}/matches")).await.0;
    let search = async || ask(&app, "POST", "/api/v1/search", &far).await.2;

    assert_eq!((read(&json_of(&app, "/healthz").await.1), names(&json_of(&app, &path).await.1)), (Value::Null, 0));
    assert_eq!((found("MM2").await, found("MM200").await, search().await.contains("MM200")), (200, 404, false));

    // Made for another edition, as in the minute after a new one is switched on.
    news(&changes, "another-edition");
    tokio::time::sleep(std::time::Duration::from_millis(200)).await;
    assert_eq!((read(&json_of(&app, "/healthz").await.1), found("MM200").await), (Value::Null, 404));

    news(&changes, "updated-specimens-live");
    for _ in 0..100 {
        if !read(&json_of(&app, "/healthz").await.1).is_null() {
            break;
        }
        tokio::time::sleep(std::time::Duration::from_millis(50)).await;
    }
    assert_eq!(read(&json_of(&app, "/healthz").await.1), "2026-01-02T00:00:00Z");
    let shown = json_of(&app, &path).await.1.to_string();
    assert!(shown.contains("Psathyrella nova") && !shown.contains("Psathyrella candolleana"), "the new name takes the old one's place: {shown}");
    assert!(shown.contains("Psathyrella typica"), "records that did not change stay: {shown}");
    assert_eq!((found("MM1").await, found("MM3").await, found("MM200").await), (200, 200, 200));
    assert_eq!(found("MM2").await, 404, "a record that was taken down is gone");
    assert!(search().await.contains("MM200"), "a new specimen is found by its bases");
    let gone = async |path: &str, body: Value| ask_json(&app, &format!("/api/v1/{path}"), &body).await.2;
    assert_eq!(gone("search", json!({"sequences": s.partial})).await["results"][0]["pieces"][1]["total"], 0, "bases that no record has any more match nothing");
    assert_eq!(gone("tree-sequences", json!({"sequence": s.partial})).await["near"], 0, "and stay out of a tree");
}

#[tokio::test]
async fn only_mycomap_can_show_the_results_alone_and_no_other_page() {
    let app = site("embed", "signin");
    let (status, headers, page) = ask(&app, "GET", "/embed/search", "").await;
    let policy = |h: &axum::http::HeaderMap| h["content-security-policy"].to_str().unwrap().split("; ").find(|x| x.starts_with("frame-ancestors")).unwrap().to_owned();
    assert_eq!((status, policy(&headers).as_str()), (200, "frame-ancestors https://mycomap.org"));
    assert!(page.contains("data-shown-by=\"https://mycomap.org\"") && !page.contains("site-head") && !page.contains("{{"), "the page alone, without the site around it");
    let script = |name: &str| std::fs::read_to_string(Path::new(WEB).join("pages").join(name)).unwrap().lines().find(|l| l.starts_with("js: ")).unwrap().to_owned();
    assert_eq!(script("embed.html"), script("search.html").replace(" tree.js theirs.js", ""), "both pages run search.js, which needs the same files, apart from the tree and MycoMap.org's tables");
    for other in ["/signin", "/search", "/embed/search/", "/embed/other", "/auth/me", "/api/v1/studies"] {
        assert_eq!(policy(&ask(&app, "GET", other, "").await.1), "frame-ancestors 'none'", "{other}");
    }
    assert_eq!(ask(&app, "POST", "/api/v1/search", r#"{"sequences": "ACGT"}"#).await.0, 401, "its searches still need a sign-in");
    let search = ask(&app, "GET", "/search", "").await.1["content-security-policy"].to_str().unwrap().to_owned();
    assert!(search.split("; ").any(|x| x == "frame-src https://mycomap.org"), "pages may show MycoMap's own tables, and no other site's");
}

#[tokio::test]
async fn every_page_says_that_the_site_is_in_beta_also_when_it_is_open_to_all() {
    let app = site("beta", "open");
    for page in ["/", "/search", "/downloads"] {
        let (_, _, body) = ask(&app, "GET", page, "").await;
        assert!(body.contains("<div class=\"preview\"><div class=\"wide\"><p><b>Beta.</b>"), "{page}");
    }
}

#[tokio::test]
async fn in_the_preview_nothing_but_the_sign_in_page_opens_without_signing_in() {
    let app = site("signin", "signin");
    let id = short(&sequences().shared);
    for page in ["/", "/search", "/places", "/studies", "/results", "/results/above-and-below-ground", "/downloads", "/methods", "/methods/chimeras", "/methods/search", "/methods/reading-a-search", "/no-such-page", &format!("/sequences/{id}")] {
        let (status, headers, _) = ask(&app, "GET", page, "").await;
        assert!((302..=303).contains(&status), "{page} answered {status}");
        assert!(headers["location"].to_str().unwrap().starts_with("/signin"), "{page}");
    }
    for closed in ["/api/v1/studies", "/api/v1/releases", "/api/v1/nothing", &format!("/api/v1/sequences/{id}"), "/data/studies.json"] {
        let (status, headers, body) = ask(&app, "GET", closed, "").await;
        assert_eq!(status, 401, "{closed}");
        assert!(!headers.contains_key("access-control-allow-origin"), "{closed}");
        assert!(!body.contains("SRP1"), "{closed}");
    }
    assert_ne!(ask(&app, "GET", "/files/datamine-studies.csv", "").await.0, 200);
    assert_eq!(ask(&app, "POST", "/api/v1/search", "{}").await.0, 401);
    // Ways around the gate by spelling the address differently.
    for odd in ["//api/v1/studies", "/assets/../data/studies.json", "/assets/%2e%2e/data/studies.json", "/API/v1/studies"] {
        let (status, _, body) = ask(&app, "GET", odd, "").await;
        assert!(status != 200 && !body.contains("SRP1"), "{odd} answered {status}");
    }
    for open in ["/signin", "/robots.txt", "/healthz", "/assets/base.css"] {
        assert_eq!(ask(&app, "GET", open, "").await.0, 200, "{open}");
    }
    assert!(ask(&app, "GET", "/robots.txt", "").await.2.contains("Disallow: /\n"));
}

#[tokio::test]
async fn a_shared_link_shows_its_picture_without_signing_in() {
    let app = site("shared", "signin");
    for shared in ["/", "/?fbclid=abc", "/studies/SRP1"] {
        let to = ask(&app, "GET", shared, "").await.1["location"].to_str().unwrap().to_owned();
        let (status, _, page) = ask(&app, "GET", &to, "").await;
        assert_eq!(status, 200, "{shared}");
        let tag = |name: &str| page.split(&format!("property=\"{name}\" content=\"")).nth(1).unwrap_or_else(|| panic!("{shared} has no {name}")).split('"').next().unwrap().to_owned();
        assert!(!tag("og:title").is_empty() && !tag("og:description").contains("{{"));
        let picture = tag("og:image");
        let (status, headers, body) = ask(&app, "GET", picture.strip_prefix("https://datamine.mycomap.org").expect("a full address"), "").await;
        assert_eq!((status, headers["content-type"].to_str().unwrap()), (200, "image/jpeg"), "{picture}");
        assert!(headers["cache-control"].to_str().unwrap().contains("immutable") && !body.is_empty(), "{picture} is not the current version");
    }
    let robots = ask(&app, "GET", "/robots.txt", "").await.2;
    let (previews, others) = robots.split_once("User-agent: *").unwrap();
    assert!(previews.contains("facebookexternalhit") && previews.contains("Allow: /\n") && others.contains("Disallow: /\n"));
}

#[tokio::test]
async fn every_page_opens_once_the_site_is_public() {
    let app = site("open", "open");
    let id = short(&sequences().shared);
    for page in ["/", "/search", "/places", "/studies", "/studies/SRP1", "/neon", "/results", "/results/above-and-below-ground", "/downloads", "/methods", "/methods/chimeras", "/methods/search", "/methods/reading-a-search", &format!("/sequences/{id}")] {
        let (status, headers, body) = ask(&app, "GET", page, "").await;
        assert_eq!(status, 200, "{page}");
        assert!(!body.contains("{{"), "{page} has an unfilled placeholder");
        assert!(headers["content-security-policy"].to_str().unwrap().contains("script-src 'self'"), "{page}");
        // Everything a page loads from this site is there.
        for link in body.split(['"', '\'']).filter(|l| l.starts_with("/assets/")) {
            assert_eq!(ask(&app, "GET", link, "").await.0, 200, "{page} loads {link}");
        }
    }
    let (status, _, body) = ask(&app, "GET", "/no-such-page", "").await;
    assert!(status == 404 && body.contains("<html"));
    assert_eq!(json_of(&app, "/api/v1/no-such-thing").await.0, 404);
    assert_eq!(json_of(&app, "/healthz").await.1, json!({"ok": true, "edition": "open", "specimens_read": null}));
}

#[tokio::test]
async fn a_page_only_runs_with_the_styles_and_scripts_made_for_it() {
    let web = std::env::temp_dir().join(format!("datamine-test-{}-web", std::process::id()));
    let _ = std::fs::remove_dir_all(&web);
    for d in ["pages", "assets"] {
        std::fs::create_dir_all(web.join(d)).unwrap();
        for f in std::fs::read_dir(Path::new(WEB).join(d)).unwrap() {
            let f = f.unwrap();
            std::fs::copy(f.path(), web.join(d).join(f.file_name())).unwrap();
        }
    }
    for f in ["layout.html", "bare.html", "openapi.json"] {
        std::fs::copy(Path::new(WEB).join(f), web.join(f)).unwrap();
    }
    let start = |name: &str| site::router(Edition::open(&edition(name)).unwrap(), alone(), Access::from_env(|k| (k == "DATAMINE_ACCESS").then(|| "open".into())).0, &web).unwrap();
    let address = |page: &str| page.split('"').find(|t| t.starts_with("/assets/") && t.ends_with("/page-home.css")).expect("the page names its version of its styles").to_owned();

    let before = start("assets-before");
    let old = address(&ask(&before, "GET", "/", "").await.2);
    std::fs::write(web.join("assets/home.css"), "body{color:red}").unwrap();
    let after = start("assets-after");
    let page = ask(&after, "GET", "/", "").await.2;
    let new = address(&page);
    assert_ne!(old, new, "a changed file has a new address");
    let version = new.trim_end_matches("page-home.css");
    for link in page.split('"').filter(|t| t.starts_with("/assets/")) {
        assert!(link.starts_with(version), "{link} could come from an old copy");
        assert_eq!(ask(&after, "GET", link, "").await.0, 200, "{link}");
    }

    let (status, headers, body) = ask(&after, "GET", &new, "").await;
    assert_eq!((status, headers["content-type"].to_str().unwrap()), (200, "text/css; charset=utf-8"));
    assert!(body.contains("@font-face") && body.contains("body{color:red}"), "the shared styles and the page's own");
    assert_eq!(headers["cache-control"], "public, max-age=31536000, immutable");
    assert!(!ask(&before, "GET", &old, "").await.2.contains("body{color:red}"), "the old program keeps its own files while a deploy replaces them");
    let (_, _, embed) = ask(&after, "GET", "/embed/search", "").await;
    assert_eq!((embed.matches("<script").count(), embed.matches("rel=\"stylesheet\"").count()), (1, 1), "a page loads one script and one style sheet of its own");
    let script = embed.split('"').find(|t| t.ends_with("/page-embed.js")).unwrap();
    let script = ask(&after, "GET", script, "").await.2;
    let at = |f: &str| script.find(&std::fs::read_to_string(web.join("assets").join(f)).unwrap()).unwrap_or_else(|| panic!("{f} is in it"));
    assert!(at("examples.js") < at("live.js") && at("live.js") < at("search.js"), "in the order the page names them");
    for stale in [old.as_str(), "/assets/home.css"] {
        assert_eq!(ask(&after, "GET", stale, "").await.1["cache-control"], "no-store", "{stale}");
    }
    assert_eq!(ask(&after, "GET", "/assets/../layout.html", "").await.0, 404);
}

#[tokio::test]
async fn a_sequence_page_counts_samples_studies_and_specimens() {
    let app = site("sequence", "open");
    let s = sequences();
    let (status, page) = json_of(&app, &format!("/api/v1/sequences/DM{}", short(&s.shared))).await;
    assert_eq!(status, 200);
    assert_eq!(page["counts"], json!({"samples": 3, "samples_checked": 3, "studies": 2, "institutions": 1, "studies_without_institution": 0, "reads": 300}), "two spellings of one institution");
    assert_eq!(page["checks"]["negative_controls"], 1);
    assert_eq!(page["vouchers"][0]["name"], "Psathyrella candolleana");
    assert_eq!(page["bases"], s.shared);
    assert_eq!(page["nearest_vouchers"], json!([]), "a name with exactly these bases is not also a near one");

    let (_, page) = json_of(&app, &format!("/api/v1/sequences/{}", short(&s.neighbour))).await;
    assert_eq!(page["vouchers"], json!([]), "one base apart is another sequence");
    let near = &page["nearest_vouchers"][0];
    assert_eq!((&near["name"], &near["differences"], &near["positions"], &near["specimens"]), (&json!("Psathyrella candolleana"), &json!(1), &json!([100]), &json!(1)));
    assert_eq!(near["place_count"], 0);
    assert_eq!(page["nearest_type"]["id"], "QB1", "GenBank's own record of a type comes before MycoMap's copy of it");
    assert_eq!(page["checks"]["possible_copying_error"], 1, "its one-base neighbour is fifty times commoner in the same sample");

    let (_, page) = json_of(&app, &format!("/api/v1/sequences/{}", short(&s.partial))).await;
    assert_eq!((&page["complete"], &page["open_ends"]), (&json!(false), &json!([false, true])));
    assert_eq!(page["vouchers"][0]["id"], "MM2", "a partial sequence lists the record it comes from");
    assert_eq!(page["nearest_vouchers"], json!([]), "a flagged record gives no name");

    assert_eq!(json_of(&app, "/api/v1/sequences/DM000000000000").await.0, 404);
    assert_eq!(json_of(&app, "/api/v1/sequences/hello").await.0, 400);
    let fasta = ask(&app, "GET", &format!("/api/v1/sequences/{}?format=fasta", short(&s.shared)), "").await.2;
    assert_eq!(fasta.lines().nth(1), Some(s.shared.as_str()));
}

#[tokio::test]
async fn papers_that_library_holds_link_there_and_a_missing_or_damaged_file_breaks_nothing() {
    let folder = edition("library");
    let file = folder.join("works.json");
    let (access, _) = Access::from_env(|k| (k == "DATAMINE_ACCESS").then(|| "open".to_owned()));
    let app = site::router(Edition::open(&folder).unwrap(), Services { library: Library::new(Some(file.clone())), ..alone() }, access, Path::new(WEB)).unwrap();
    let address = format!("/api/v1/sequences/{}", short(&sequences().shared));
    let numbers = || async {
        let (status, page) = json_of(&app, &address).await;
        assert_eq!(status, 200);
        json!([page["studies"][0]["papers"][0]["library_id"], page["studies"][0]["papers"][1]["library_id"]])
    };
    // The time is set, because two writes within one tick of the clock would look like one.
    let save = |text: &str, second: u64| {
        std::fs::write(&file, text).unwrap();
        std::fs::File::options().write(true).open(&file).unwrap().set_modified(std::time::UNIX_EPOCH + std::time::Duration::from_secs(second)).unwrap();
    };
    assert_eq!(numbers().await, json!([null, null]), "before the first answers");
    save(r#"{"works": {"10.1/held": 7, "10.1/another": 8}}"#, 1);
    assert_eq!(numbers().await, json!([7, null]), "new answers show without a restart");
    save(r#"{"works": {"10.1/held": 9}}"#, 2);
    assert_eq!(numbers().await, json!([9, null]));
    save("{\"wor", 3);
    assert_eq!(numbers().await, json!([9, null]), "a damaged file keeps the links there are");
    std::fs::remove_file(&file).unwrap();
    assert_eq!(numbers().await, json!([9, null]));
}

#[tokio::test]
async fn papers_that_genbanks_records_name_link_to_library_too_by_doi_or_by_pubmed_number() {
    let (folder, shared) = (edition("library-genbank"), sequences().shared);
    fn whole(s: &str) -> Half<'_> { Some((s, 0)) }
    with_genbank(&folder, "genbank", &["AA1", "AA2", "AA3", "AA4"].map(|id| (id, "unsaid", "", None::<(&str, u8)>, whole(&shared))));
    with_genbank(&folder, "genbank-sets", &[("KAAA00000000", "set", "", None, whole(&shared))]);
    for (file, id, paper) in [("genbank.sqlite", "AA1", json!({"title": "A", "doi": "10.1/held", "pubmed": "99"})), ("genbank.sqlite", "AA2", json!({"title": "B", "doi": "10.1/not-held", "pubmed": "12"})),
        ("genbank.sqlite", "AA3", json!({"title": "C", "doi": "10.1/not-held"})), ("genbank-sets.sqlite", "KAAA00000000", json!({"title": "D", "pubmed": "12"}))] {
        rusqlite::Connection::open(folder.join(file)).unwrap().execute("update record set facts = json_set(facts, '$.paper', json(?)) where id = ?", [paper.to_string(), id.to_owned()]).unwrap();
    }
    list_again(&folder, &["genbank.sqlite", "genbank-sets.sqlite"], &[]);
    let file = folder.join("works.json");
    std::fs::write(&file, r#"{"works": {"10.1/held": 7, "pmid:12": 9}}"#).unwrap();
    let (access, _) = Access::from_env(|k| (k == "DATAMINE_ACCESS").then(|| "open".to_owned()));
    let app = site::router(Edition::open(&folder).unwrap(), Services { library: Library::new(Some(file)), ..alone() }, access, Path::new(WEB)).unwrap();
    let (status, page) = json_of(&app, &format!("/api/v1/sequences/{}", short(&shared))).await;
    let on = &page["genbank"];
    let numbers: Vec<&Value> = on["listed"].as_array().unwrap().iter().map(|r| &r["paper"]["library_id"]).collect();
    assert_eq!((status, numbers), (200, vec![&json!(7), &json!(9), &Value::Null, &Value::Null]));
    assert!(on["listed"][3]["paper"].is_null(), "a record without a paper gets none");
    assert_eq!(on["sets"]["listed"][0]["paper"]["library_id"], 9);
}

#[tokio::test]
async fn library_reads_the_studies_behind_its_papers_without_signing_in() {
    let folder = edition("library-studies");
    let (access, _) = Access::from_env(|k| (k == "DATAMINE_ACCESS").then(|| "signin".to_owned()));
    let app = site::router(Edition::open(&folder).unwrap(), Services { library: Library::new(Some(folder.join("works.json"))), ..alone() }, access, Path::new(WEB)).unwrap();
    let path = "/data/library-studies.json";
    assert_eq!(json_of(&app, path).await.0, 404, "before the first answers");
    let said = json!({"asked": "2026-12-30T19:00:00+00:00", "works": {"7": [{"id": "SRP1", "title": "Soil fungi of Indiana"}]}});
    std::fs::write(folder.join("library-studies.json"), said.to_string()).unwrap();
    let (status, headers, text) = ask(&app, "GET", path, "").await;
    assert_eq!((status, headers["content-type"].to_str().unwrap(), serde_json::from_str::<Value>(&text).unwrap()), (200, "application/json", said), "it shows without a restart");
    assert_eq!(ask(&app, "GET", "/data/studies.json", "").await.0, 401, "nothing else opened with it");
}

#[tokio::test]
async fn a_search_lists_what_is_within_the_cutoff_and_says_what_it_refuses() {
    let app = site("search", "open");
    let s = sequences();
    let search = |body: Value| { let app = app.clone(); async move {
        let (status, _, body) = ask(&app, "POST", "/api/v1/search", &body.to_string()).await;
        (status, serde_json::from_str::<Value>(&body).unwrap())
    }};
    let differences = |answer: &Value| -> Vec<i64> {
        let lists = answer["results"].as_array().into_iter().flatten().flat_map(|r| r["pieces"].as_array().into_iter().flatten());
        lists.flat_map(|p| p["matches"].as_array().unwrap()).map(|m| m["differences"].as_i64().unwrap()).collect()
    };
    let (status, found) = search(json!({"sequences": format!(">a\n{}", s.shared), "difference": 0.03})).await;
    assert_eq!((status, differences(&found)), (200, vec![0, 1]), "{found}");
    let (_, found) = search(json!({"sequences": [s.shared], "difference": 0})).await;
    assert_eq!(differences(&found), [0], "at 0% only identical sequences are listed");
    let turned = String::from_utf8(dna::parse(s.shared.as_bytes()).map(|b| dna::to_string(&dna::reverse_complement(&b)).into_bytes()).unwrap()).unwrap();
    let (_, found) = search(json!({"sequences": [turned]})).await;
    assert_eq!(differences(&found), [0, 1], "a sequence read from the other strand is turned round");

    for refused in [json!({}), json!({"sequences": ""}), json!({"sequences": [s.shared], "difference": 0.5}), json!({"sequences": [s.shared], "diference": 0.01}), json!({"sequences": vec!["ACGT"; 101]})] {
        let (status, body) = search(refused.clone()).await;
        assert_eq!(status, 400, "{refused}");
        assert!(body["error"].to_string().len() > 10, "{body}");
    }
    let (status, body) = search(json!({"sequences": ["ACGT", s.shared]})).await;
    assert!(status == 200 && body.to_string().contains("at least 50") && differences(&body) == [0, 1], "a sequence that is too short does not stop the others");
}

#[tokio::test]
async fn a_match_names_the_specimens_whose_reads_stop_at_the_boundary_too() {
    let app = site("stops-at-the-boundary", "open");
    let (_, _, body) = ask(&app, "POST", "/api/v1/search", &json!({"sequences": [sequences().shared], "difference": 0}).to_string()).await;
    let found: Value = serde_json::from_str(&body).unwrap();
    let matches = found["results"][0]["pieces"].as_array().unwrap().iter().flat_map(|p| p["matches"].as_array().unwrap()).collect::<Vec<_>>();
    assert_eq!((matches.len(), &matches[0]["complete"], &matches[0]["samples"]), (1, &json!(true), &json!(3)), "{found}");
    let mut named: Vec<_> = matches[0]["vouchers"].as_array().unwrap().iter().map(|v| v["id"].as_str().unwrap()).collect();
    named.sort_unstable();
    assert_eq!(named, ["MM1", "MM3", "MM4", "QB1"]);
}

#[tokio::test]
async fn a_search_counts_samples_and_a_match_lists_them_when_asked() {
    let app = site("counts", "open");
    let s = sequences();
    let (_, _, body) = ask(&app, "POST", "/api/v1/search", &json!({"sequences": [s.shared]}).to_string()).await;
    let found: Value = serde_json::from_str(&body).unwrap();
    let piece = found["results"][0]["pieces"].as_array().unwrap().iter().find(|p| p["region"] == "ITS2").unwrap();
    let (first, second) = (&piece["matches"][0], &piece["matches"][1]);
    assert_eq!((&first["samples"], &first["studies"], &first["places"]), (&json!(3), &json!(2), &json!([["Ohio", "USA", 2], ["Indiana", "USA", 1]])));
    assert_eq!((&second["samples"], &second["studies"], &second["places"]), (&json!(1), &json!(1), &json!([["Indiana", "USA", 1]])));
    assert_eq!(piece["checked"], json!({"samples": 3, "studies": 2}));
    // The neighbour's one sample also holds the first match, so it is not counted again.
    assert_eq!(piece["within"], json!([{"differences": 0, "samples": 3, "studies": 2, "materials": [["soil", 2]]}, {"differences": 1, "samples": 3, "studies": 2, "materials": [["soil", 2]]}]));

    // Merged, the two hold three samples and not four. A sequence that is only on a specimen adds none.
    let together = |body: Value| { let app = app.clone(); async move { let (status, _, text) = ask(&app, "POST", "/api/v1/sequences/together", &body.to_string()).await; (status, serde_json::from_str::<Value>(&text).unwrap()) } };
    let (status, sum) = together(json!({"ITS2": [first["id"], second["id"]]})).await;
    assert_eq!((status, &sum["samples"], &sum["studies"], &sum["places"], &sum["materials"]), (200, &json!(3), &json!(2), &json!([["Ohio", "USA", 2], ["Indiana", "USA", 1]]), &json!([["soil", 2]])));
    assert_eq!(sum["checked"], piece["checked"]);
    let (_, one) = together(json!({"ITS2": [second["id"]]})).await;
    assert_eq!((&one["samples"], &one["places"]), (&second["samples"], &second["places"]));
    // The same ID asked for in the other region is another sequence, or none, and it never counts a sample twice.
    let (_, both) = together(json!({"ITS1": [first["id"]], "ITS2": [first["id"], second["id"]]})).await;
    assert_eq!((&both["samples"], &both["regions"]), (&json!(3), &json!(["ITS1", "ITS2"])));
    assert_eq!(together(json!({"ITS2": ["0".repeat(64)]})).await.1["samples"], 0);
    let (_, none) = together(json!({"ITS1": [], "ITS2": []})).await;
    assert_eq!((&none["samples"], &none["checked"]["samples"]), (&json!(0), &json!(3)));
    for wrong in [json!({}), json!([]), json!({"ITS2": first["id"]}), json!({"ITS2": ["DM12"]}), json!({"ITS2": [first["id"]], "at": 1}), json!({"ITS2": vec!["0".repeat(64); 1001]})] {
        assert_eq!(together(wrong).await.0, 400);
    }

    // For a map: each of those samples once, with its reads of all of them, and the spots of the records that are asked for.
    let finds = |body: Value| { let app = app.clone(); async move { let (status, _, text) = ask(&app, "POST", "/api/v1/sequences/finds", &body.to_string()).await; (status, serde_json::from_str::<Value>(&text).unwrap()) } };
    let (status, map) = finds(json!({"ITS2": [first["id"], second["id"]], "records": ["MM1", "MM2", "MM999"]})).await;
    let column = |name: &str| { let c = &map["columns"][name]; c["at"].as_array().unwrap().iter().map(|at| at.as_u64().map_or(Value::Null, |i| c["values"][i as usize].clone())).collect::<Vec<_>>() };
    assert_eq!((status, map["reads"].as_array().unwrap().len(), column("id").len()), (200, 3, 3));
    assert!(map["reads"].as_array().unwrap().iter().any(|n| n.as_i64() > Some(100)), "reads of both sequences are added up");
    assert_eq!(column("state").iter().filter(|x| **x == "Ohio").count(), 2);
    assert_eq!(map["studies"].as_object().unwrap().len(), 2);
    assert_eq!(map["records"], json!({"MM1": {"map": [500, 400], "approximate": true}, "MM2": {}}), "nothing else of a record is told, and an unknown one is left out");
    assert_eq!(finds(json!({"ITS2": []})).await.1["reads"], json!([]));
    for wrong in [json!({"records": ["MM1"]}), json!({"ITS2": [first["id"]], "records": "MM1"}), json!({"ITS2": [first["id"]], "records": [1]}), json!({"ITS3": []}), json!([])] {
        assert_eq!(finds(wrong).await.0, 400);
    }

    let address = format!("/api/v1/sequences/{}/samples", short(&s.shared));
    let (status, all) = json_of(&app, &address).await;
    let (_, page) = json_of(&app, &format!("/api/v1/sequences/{}", short(&s.shared))).await;
    let id = |list: &Value| list.as_array().unwrap().iter().map(|x| x["id"].clone()).collect::<Vec<_>>();
    assert_eq!((status, &all["total"], id(&all["samples"])), (200, &json!(3), id(&page["samples"])));
    assert_eq!((&all["samples"][0]["study_title"], &all["samples"][0]["reads"]), (&json!("Study SRP1"), &json!(100)));
    let (_, rest) = json_of(&app, &format!("{address}?offset=2&limit=5")).await;
    assert_eq!((&rest["total"], id(&rest["samples"])), (&json!(3), id(&page["samples"])[2..].to_vec()));
    assert_eq!(json_of(&app, &format!("{address}?offset=9")).await.1["samples"], json!([]));
    assert_eq!(json_of(&app, &format!("/api/v1/sequences/{}/samples", short(&s.partial))).await.1["total"], 0, "only on a specimen");
    assert_eq!(json_of(&app, "/api/v1/sequences/DM000000000000/samples").await.0, 404);
    assert_eq!(json_of(&app, &format!("{address}?limt=5")).await.0, 400);
    assert_eq!(ask(&app, "GET", &format!("{address}?format=tsv"), "").await.2.lines().count(), 4);
}

#[tokio::test]
async fn a_page_gets_all_samples_by_column_and_the_rest_of_one_when_asked() {
    let folder = edition("columns");
    std::fs::write(folder.join("pages/pilot.json"), json!({"negatives": 7, "mocks": 8, "bins": {"ITS2": [[1, 1, 5]]}, "samples": []}).to_string()).unwrap();
    let app = site_at(&folder, "open");
    let s = sequences();
    let address = format!("/api/v1/sequences/{}/samples", short(&s.shared));
    let (_, all) = json_of(&app, &address).await;
    let (status, columns) = json_of(&app, &format!("{address}/columns")).await;
    assert_eq!((status, &columns["total"], &columns["reads"], &columns["share"]), (200, &json!(3), &json!([100, 100, 100]), &json!([0.1, 0.1, 0.1])));
    for field in ["state", "country", "study", "material", "habitat"] {
        let c = &columns["columns"][field];
        let told: Vec<Value> = c["at"].as_array().unwrap().iter().map(|at| at.as_u64().map_or(Value::Null, |i| c["values"][i as usize].clone())).collect();
        assert_eq!(told, all["samples"].as_array().unwrap().iter().map(|x| x[field].clone()).collect::<Vec<_>>(), "{field}");
    }

    let rows = |body: &'static str| { let (app, address) = (app.clone(), format!("{address}/rows")); async move { ask(&app, "POST", &address, body).await } };
    let two: Value = serde_json::from_str(&rows("[2, 0]").await.2).unwrap();
    assert_eq!((&two["samples"][0]["id"], &two["samples"][1]["id"]), (&all["samples"][2]["id"], &all["samples"][0]["id"]));
    for refused in ["[3]", "{}", "[-1]"] {
        assert_eq!(rows(refused).await.0, 400, "{refused}");
    }

    let (_, found) = json_of(&app, &format!("{address}/saying?words=samn1%20SRR%20oak")).await;
    assert_eq!(found, json!({"samn1": [1], "SRR": [0, 1, 2], "oak": []}));
    assert_eq!(json_of(&app, &format!("{address}/saying?words=%20")).await.0, 400);

    let (_, checked) = json_of(&app, "/api/v1/checked?region=its2").await;
    assert_eq!((&checked["negative_controls"], &checked["mock_communities"], &checked["found_by_studies"], &checked["spots"]), (&json!(7), &json!(8), &json!([[1, 1, 5]]), &json!([[null, null, null, 3]])));
    assert_eq!(json_of(&app, "/api/v1/checked?region=ITS1").await.1["spots"], json!([]));
    assert_eq!(json_of(&app, "/api/v1/checked").await.0, 400);
    assert_eq!(json_of(&app, "/api/v1/studies/SRP1").await.1["checked_against"], json!({"negative_controls": 7, "mock_communities": 8}));
}

#[tokio::test]
async fn a_likely_machine_error_is_flagged_everywhere_and_left_out_only_when_asked() {
    let (folder, s) = (edition("likely-errors"), sequences());
    let (common, error) = (identify(&s.shared), identify(&s.neighbour));
    let build = include_str!("../../edition/build.py");
    let db = rusqlite::Connection::open(folder.join("datamine.sqlite")).unwrap();
    db.execute_batch(build.split("LIKELY_ERRORS = \"\"\"").nth(1).unwrap().split("\"\"\"").next().unwrap()).unwrap();
    db.execute("insert into likely_error select 2, number, 2, ?, 900 from sequence where id = ? and collection = 1", [common[..16].to_vec(), error.to_vec()]).unwrap();
    std::fs::write(folder.join("pages/pilot.json"), json!({"bins": {"ITS2": [[1, 1, 5]]}, "unflagged": {"ITS2": [[1, 1, 4]]}, "samples": []}).to_string()).unwrap();
    let app = site_at(&folder, "open");
    let id = |s: &[u8]| s.iter().map(|b| format!("{b:02x}")).collect::<String>();

    let page = json_of(&app, &format!("/api/v1/sequences/{}", id(&error))).await.1;
    assert_eq!(page["checks"]["likely_error"], json!({"reads": 2, "neighbour": id(&common[..16]), "neighbour_reads": 900}));
    assert_eq!(json_of(&app, &format!("/api/v1/sequences/{}", id(&common[..16]))).await.1["checks"]["likely_error"], false, "the link to the common sequence works, and it is not flagged");

    let found: Value = serde_json::from_str(&ask(&app, "POST", "/api/v1/search", &json!({"sequences": s.shared}).to_string()).await.2).unwrap();
    let flags: Vec<_> = found["results"][0]["pieces"].as_array().unwrap().iter().flat_map(|p| p["matches"].as_array().unwrap()).map(|m| (m["id"].as_str().unwrap().to_owned(), m["likely_error"].clone())).collect();
    assert!(flags.contains(&(id(&error), json!(true))) && flags.contains(&(id(&common), json!(false))), "both are listed, and only one is flagged: {flags:?}");

    let list = |options: &'static str| { let app = app.clone(); async move { json_of(&app, &format!("/api/v1/studies/SRP1/sequences{options}")).await } };
    let all = list("").await.1;
    assert_eq!((&all["total"], &all["sequences"][0]["likely_error"], &all["sequences"][1]["likely_error"]), (&json!(2), &json!(false), &json!(true)), "nothing is hidden unless asked");
    let kept = list("?likely_errors=hide").await.1;
    assert_eq!((&kept["total"], &kept["sequences"][0]["id"]), (&json!(1), &json!(id(&common))));
    assert_eq!(list("?likely_errors=yes").await.0, 400);
    assert_eq!(json_of(&app, "/api/v1/checked?region=ITS2").await.1["unflagged_by_studies"], json!([[1, 1, 4]]));
}

#[tokio::test]
async fn an_edition_without_flags_does_not_say_that_a_sequence_is_fine() {
    let app = site("no-flags", "open");
    let page = json_of(&app, "/api/v1/studies/SRP1/sequences").await.1;
    assert_eq!(page["sequences"][0]["likely_error"], Value::Null);
    let id = page["sequences"][0]["id"].as_str().unwrap();
    assert_eq!(json_of(&app, &format!("/api/v1/sequences/{id}")).await.1["checks"]["likely_error"], Value::Null);
    assert_eq!(json_of(&app, "/api/v1/studies/SRP1/sequences?likely_errors=hide").await.0, 400);
}

#[tokio::test]
async fn a_sequence_says_where_it_stands_out_and_its_predicted_lifestyle_only_when_the_edition_knows() {
    let (folder, s) = (edition("ecology"), sequences());
    let build = include_str!("../../edition/ecology.py");
    let db = rusqlite::Connection::open(folder.join("ecology.sqlite")).unwrap();
    db.execute_batch(build.split("SCHEMA = \"\"\"").nth(1).unwrap().split("\"\"\"").next().unwrap()).unwrap();
    db.execute_batch("insert into ecology_sampled values (2, 'material', 0, 'leaf', 90), (2, 'material', 1, 'soil', 600), (2, 'material', 2, 'stem or bark', 2), (2, 'habitat', 0, 'forest', 200), (1, 'material', 0, 'leaf', 5)").unwrap();
    let predicted = json!({"identity": 98.5, "through_group": false, "genus": "Fusarium", "lifestyle": "plant pathogen", "fungaltraits": ["plant_pathogen"], "funguild": []});
    let facts = json!({"studies": 8, "material": [[7, 1.0], [0, 3.0], [2, 2.4]], "habitat": null, "stands_out": {"leaf": "within"}, "predicted": predicted}).to_string();
    db.execute("insert into ecology values (2, ?, ?)", rusqlite::params![identify(&s.shared)[..16].to_vec(), facts]).unwrap();
    let app = site_at(&folder, "open");
    let page = json_of(&app, &format!("/api/v1/sequences/{}", short(&s.shared))).await.1;
    assert_eq!(page["ecology"], json!({"studies": 8, "habitat": null, "may_not_be_a_fungus": null, "predicted": predicted, "material": [
        {"name": "leaf", "studies": 7, "studies_sampled": 90, "usual": 1.0, "stands_out": "within"}, {"name": "soil", "studies": 0, "studies_sampled": 600, "usual": 3.0, "stands_out": null},
        {"name": "stem or bark", "studies": 2, "studies_sampled": 2, "usual": 2.0, "stands_out": null}]}), "no more can be usual than all the studies that looked");
    assert_eq!(json_of(&app, &format!("/api/v1/sequences/{}", short(&s.neighbour))).await.1["ecology"], Value::Null, "too few studies found it");
    assert_eq!(json_of(&site("no-ecology", "open"), &format!("/api/v1/sequences/{}", short(&s.shared))).await.1["ecology"], Value::Null, "an older edition still works");
    std::fs::write(folder.join("ecology.sqlite"), "not a database, as after a copy that stopped half way").unwrap();
    let (status, page) = json_of(&site_at(&folder, "open"), &format!("/api/v1/sequences/{}", short(&s.shared))).await;
    assert_eq!((status, &page["ecology"], &page["counts"]["samples"]), (200, &Value::Null, &json!(3)), "a broken file takes away only its own section");
}

#[tokio::test]
async fn a_study_lists_the_same_sequences_with_and_without_a_table_of_them() {
    let folder = edition("by-study");
    let ask_all = |app: Router| async move {
        let mut said = Vec::new();
        for options in ["", "?limit=1", "?limit=1&offset=1", "?offset=9", "?region=ITS1", "?region=ITS2", "?format=tsv"] {
            said.push(ask(&app, "GET", &format!("/api/v1/studies/SRP1/sequences{options}"), "").await.2);
        }
        said
    };
    let with = ask_all(site_at(&folder, "open")).await;
    rusqlite::Connection::open(folder.join("datamine.sqlite")).unwrap().execute_batch("drop table studied").unwrap();
    assert_eq!(with, ask_all(site_at(&folder, "open")).await);
    let page: Value = serde_json::from_str(&with[2]).unwrap();
    assert_eq!((&page["total"], page["sequences"].as_array().unwrap().len(), &page["sequences"][0]["reads_here"]), (&json!(2), 1, &json!(2)));
}

/// Gives an edition the columns that site/edition/study_lists.py has the server make. `named` lists sequences with how alike they are, in tenths of a percent,
/// and their place in `groups`, from 1.
fn with_lists(folder: &Path, groups: Value, named: &[(&str, u16, u32)]) {
    let names = folder.join("names-made");
    std::fs::create_dir_all(&names).unwrap();
    std::fs::write(names.join("names.json"), groups.to_string()).unwrap();
    let mut rows: Vec<Vec<u8>> = named.iter().map(|(bases, alike, name)| [&identify(bases)[..16], &[2], &alike.to_le_bytes(), &name.to_le_bytes()].concat()).collect();
    rows.sort();
    std::fs::write(names.join("named.bin"), rows.concat()).unwrap();
    Edition::open(folder).unwrap().write_lists(Some(&names), &folder.join("studied")).unwrap();
}

#[tokio::test]
async fn a_study_s_sequences_are_the_same_from_columns_and_can_be_filtered_and_sorted() {
    let (folder, s) = (edition("columns"), sequences());
    let ask_all = |app: Router| async move {
        let mut said = Vec::new();
        for options in ["", "?limit=1", "?limit=1&offset=1", "?offset=9", "?region=ITS1", "?region=ITS2", "?limit=0"] {
            said.push(json_of(&app, &format!("/api/v1/studies/SRP1/sequences{options}")).await.1);
        }
        said
    };
    let before = ask_all(site_at(&folder, "open")).await;
    with_lists(&folder, json!([]), &[]);
    assert_eq!(before, ask_all(site_at(&folder, "open")).await, "the columns say what the table says");
    let app = site_at(&folder, "open");
    assert_eq!(json_of(&app, "/api/v1/studies/SRP1").await.1["filters"], json!(["columns"]));
    assert_eq!(json_of(&app, "/api/v1/studies/SRP1/sequences?q=Psathyrella").await.0, 400, "nobody looked for names, so none is not an answer");

    std::fs::remove_dir_all(folder.join("studied")).unwrap();
    with_lists(&folder, json!([["genbank", ["Psathyrella candolleana", "Psathyrella typica"]], ["nearest", ["Russula emetica"]]]), &[(&s.shared, 996, 1), (&s.neighbour, 971, 2), (&s.partial, 1000, 1)]);
    let app = site_at(&folder, "open");
    let ids = |options: &'static str| { let app = app.clone(); async move {
        let (status, found) = json_of(&app, &format!("/api/v1/studies/SRP1/sequences{options}")).await;
        assert_eq!(status, 200, "{options}: {found}");
        let ids: Vec<String> = found["sequences"].as_array().unwrap().iter().map(|r| r["id"].as_str().unwrap().to_owned()).collect();
        assert_eq!(found["total"], ids.len(), "{options}");
        ids
    } };
    let (common, rare) = (hex(&identify(&s.shared)), hex(&identify(&s.neighbour)));
    let (both, first, second, none) = (vec![common.clone(), rare.clone()], vec![common.clone()], vec![rare.clone()], Vec::<String>::new());
    let all = json_of(&app, "/api/v1/studies/SRP1/sequences").await.1;
    assert_eq!((&all["sequences"][0]["closest_names"], &all["sequences"][0]["closest_identity"], &all["sequences"][0]["closest_source"]), (&json!(["Psathyrella candolleana", "Psathyrella typica"]), &json!(99.6), &json!("genbank")));
    for (options, expected) in [
        ("?q=psathyrella", &first), ("?q=typica", &first), ("?q=psath%20cand", &first), ("?q=candolleana%20typica", &none), ("?q=russula", &none), ("?q=russula&min_identity=95", &second), ("?q=russula&min_identity=97.2", &none),
        ("?named=species", &first), ("?named=genbank", &first), ("?named=mycomap", &none), ("?named=nearest", &second), ("?named=none", &second), ("?min_identity=99.7", &none),
        ("?min_reads_here=200", &first), ("?min_reads_here=201", &none), ("?min_samples_here=2", &first), ("?min_samples=3", &first), ("?min_studies=2", &first), ("?min_studies=1", &both),
        ("?negative_controls=hide", &second), ("?own_controls=hide", &second), ("?mock_communities=hide", &both), ("?region=ITS1&named=species", &none),
        ("?order=ascending", &vec![rare.clone(), common.clone()]), ("?sort=samples&order=ascending", &vec![rare.clone(), common.clone()]), ("?sort=studies", &both), ("?sort=samples_here", &both),
        ("?sort=name", &both), ("?sort=name&order=descending", &vec![rare.clone(), common.clone()]),
    ] {
        assert_eq!(&ids(options).await, expected, "{options}");
    }
    let one = json_of(&app, &format!("/api/v1/studies/SRP1/sequences?q=DM%20{}", short(&s.neighbour))).await.1;
    assert_eq!((&one["total"], &one["sequences"][0]["id"]), (&json!(1), &json!(rare)));
    assert_eq!(json_of(&app, "/api/v1/studies/SRP1/sequences?q=0123456789ab").await.1["total"], 0);
    assert_eq!(json_of(&app, "/api/v1/studies/SRP1/sequences?sort=samples&offset=1&limit=1").await.1["sequences"][0]["id"], json!(rare));
    assert_eq!(json_of(&app, "/api/v1/studies/SRP1/sequences?sort=samples&offset=7").await.1["sequences"], json!([]));
    for wrong in ["?sort=age", "?order=up", "?named=me", "?min_identity=12", "?own_controls=yes", "?min_reads=1"] {
        assert_eq!(json_of(&app, &format!("/api/v1/studies/SRP1/sequences{wrong}")).await.0, 400, "{wrong}");
    }
    let tsv = ask(&app, "GET", "/api/v1/studies/SRP1/sequences?q=typica&format=tsv", "").await.2;
    assert!(tsv.lines().nth(1).unwrap().ends_with("Psathyrella candolleana; Psathyrella typica\t99.6\tgenbank"), "{tsv}");
    let names = json_of(&app, "/api/v1/studies/SRP1/names?q=psa").await.1;
    assert_eq!((&names["total"], &names["names"]), (&json!(2), &json!([{"name": "Psathyrella", "rank": "genus", "sequences": 1}, {"name": "Psathyrella candolleana", "rank": "species", "sequences": 1}, {"name": "Psathyrella typica", "rank": "species", "sequences": 1}])));
    assert_eq!(json_of(&app, "/api/v1/studies/SRP1/names?q=russula").await.1["total"], 0, "a nearest relative is no species found");
}

/// Twelve soil samples of three sites, half from spring and half from fall, and one from a fourth site that has nothing to set it beside.
/// "Fungus autumni" is in each fall sample, "Fungus communis" in all, with few reads in the first.
fn with_neon(folder: &Path) {
    let to = folder.join("neon");
    std::fs::create_dir_all(&to).unwrap();
    let (mut samples, mut at, mut what, mut share) = (Vec::new(), vec![0u32], Vec::new(), Vec::new());
    for (n, (site, day)) in ["AAAA", "BBBB", "CCCC"].iter().flat_map(|s| ["2018-04-01", "2018-10-01"].map(|d| (*s, d))).flat_map(|x| [x; 4]).chain([("DDDD", "2019-07-01")]).enumerate() {
        samples.push(json!([format!("N{n}"), "soil", site, "001", "mineral", "", "", day, 10000]));
        if day == "2018-10-01" { what.push(0u32); share.push(2u8); }
        what.push(1);
        share.push(u8::from(n > 0));
        at.push(what.len() as u32);
    }
    let sites: serde_json::Map<String, Value> = ["AAAA", "BBBB", "CCCC", "DDDD"].iter().map(|s| (s.to_string(), json!([format!("Site {s}"), "Maine", 45.0, -70.0, 700.0, 300.0]))).collect();
    let ids = ["a".repeat(32), "b".repeat(32)];
    let index = json!({"format": 1, "sites": sites, "samples": samples, "names": [["Fungus autumni", 0, 0, ids[0], 1], ["Fungus communis", 2, 3, ids[1], 1]],
        "sequences": [[ids[0], 1, ["Fungus autumni"], 100.0, 0], [ids[1], 1, [], null, null]]});
    std::fs::write(to.join("index.json"), index.to_string()).unwrap();
    let bytes = |v: &[u32]| v.iter().flat_map(|n| n.to_le_bytes()).collect::<Vec<u8>>();
    for kind in ["names", "sequences"] {
        std::fs::write(to.join(format!("{kind}.at.u32")), bytes(&at)).unwrap();
        std::fs::write(to.join(format!("{kind}.what.u32")), bytes(&what)).unwrap();
        std::fs::write(to.join(format!("{kind}.share.u8")), &share).unwrap();
    }
}

#[tokio::test]
async fn neon_s_samples_can_be_filtered_and_two_groups_compared() {
    let folder = edition("neon");
    assert_eq!(json_of(&site_at(&folder, "open"), "/api/v1/neon").await.0, 404, "an edition without it says so");
    with_neon(&folder);
    let app = site_at(&folder, "open");
    let ask_for = |options: &'static str| { let app = app.clone(); async move {
        let (status, found) = json_of(&app, &format!("/api/v1/neon{options}")).await;
        assert_eq!(status, 200, "{options}: {found}");
        found
    } };
    let all = ask_for("").await;
    assert_eq!((&all["samples"], &all["total"], &all["totals"]["season"]), (&json!(25), &json!(2), &json!({"fall": 12, "spring": 12, "summer": 1})));
    assert_eq!((&all["rows"][0]["name"], &all["rows"][0]["samples"], &all["rows"][0]["sites"], &all["rows"][0]["plots"]), (&json!("Fungus communis"), &json!(25), &json!(4), &json!(4)));
    assert_eq!((&all["sites"][0]["site"], &all["sites"][0]["seasons"]), (&json!("AAAA"), &json!([0, 4, 0, 4])));
    for (options, samples, total) in [("?season=spring", 12, 1), ("?site=AAAA&season=fall", 4, 2), ("?site=DDDD&plot=001", 1, 1), ("?layer=organic", 0, 0), ("?q=autumn", 25, 1), ("?of=sequences&named=none", 25, 1), ("?year=2019", 1, 1)] {
        let found = ask_for(options).await;
        assert_eq!((&found["samples"], &found["total"]), (&json!(samples), &json!(total)), "{options}");
    }
    assert_eq!(ask_for("?q=communis&least=0.1").await["rows"][0]["samples"], 24, "the first sample has fewer than 0.1% of it");

    let two = ask_for("?compare=season&a=fall&b=spring").await;
    let c = &two["comparison"];
    assert_eq!((&c["samples_a"], &c["samples_b"], &c["sites"], &c["clear_a"], &c["clear_b"]), (&json!(12), &json!(12), &json!(3), &json!(1), &json!(0)));
    let autumni = two["rows"].as_array().unwrap().iter().find(|r| r["name"] == "Fungus autumni").unwrap();
    assert_eq!((&autumni["samples_a"], &autumni["samples_b"], &autumni["expected_b"], &autumni["clear"]), (&json!(12), &json!(0), &json!(6.0), &json!("a")));
    let turned = ask_for("?compare=season&a=spring&show=b").await;
    assert_eq!((&turned["total"], &turned["rows"][0]["clear"], &turned["comparison"]["samples_b"]), (&json!(1), &json!("b"), &json!(12)), "the summer sample has nothing beside it");
    let one = ask_for("?compare=season&a=fall&b=spring&site=AAAA").await;
    assert_eq!((&one["comparison"]["sites"], &one["comparison"]["clear_a"]), (&json!(1), &json!(0)), "one site is not enough");

    let tsv = ask(&app, "GET", "/api/v1/neon?q=autumni&format=tsv", "").await.2;
    assert!(tsv.lines().count() == 2 && tsv.contains("Fungus autumni"), "{tsv}");
    for wrong in ["?season=autumn", "?compare=site&a=AAAA", "?compare=season", "?compare=season&a=fall&b=fall", "?least=5", "?of=genera", "?sort=age", "?limit=9999", "?colour=red", "?compare=season&a=fall&b=autumn", "?kind=air"] {
        assert_eq!(json_of(&app, &format!("/api/v1/neon{wrong}")).await.0, 400, "{wrong}");
    }
}

#[tokio::test]
async fn lists_of_another_edition_are_left_out() {
    let folder = edition("lists-of-another");
    with_lists(&folder, json!([]), &[]);
    let index = folder.join("studied/index.json");
    let mut said: Value = serde_json::from_slice(&std::fs::read(&index).unwrap()).unwrap();
    said["of"] = "another".into();
    std::fs::write(&index, said.to_string()).unwrap();
    let app = site_at(&folder, "open");
    assert_eq!(json_of(&app, "/api/v1/studies/SRP1").await.1["filters"], json!([]));
    assert_eq!(json_of(&app, "/api/v1/studies/SRP1/sequences").await.1["total"], 2, "the page still has its plain list");
    assert_eq!(json_of(&app, "/api/v1/studies/SRP1/sequences?min_studies=2").await.0, 400);
}

#[tokio::test]
async fn a_study_says_why_some_of_its_samples_cannot_be_searched() {
    let folder = edition("not-searched");
    assert_eq!(json_of(&site_at(&folder, "open"), "/api/v1/studies/SRP1").await.1["not_searched"], Value::Null, "an edition that doesn't know says nothing");
    let mut studies: Value = serde_json::from_slice(&std::fs::read(folder.join("pages/studies.json")).unwrap()).unwrap();
    (studies[0]["samples"], studies[1]["samples"]) = (9.into(), 1.into());
    std::fs::write(folder.join("pages/studies.json"), studies.to_string()).unwrap();
    let why = |said: Value| std::fs::write(folder.join("pages/not-searched.json"), said.to_string()).unwrap();
    why(json!({"SRP1": {"copies": 3, "copied_from": [["SRP2", 3]], "negative": 1, "broken": 1, "unread": 1}}));
    let app = site_at(&folder, "open");
    // Nine samples, two of them searched: three copies, one control, one with an empty file, one read for another gene, and one that nobody has collected.
    assert_eq!(json_of(&app, "/api/v1/studies/SRP1").await.1["not_searched"], json!({"samples": 7, "copies": 3, "copied_from": [{"study": "SRP2", "samples": 3, "title": "Oak leaves"}], "repeats": 0, "negative": 1, "mock": 0, "unclear": 0, "broken": 1, "unread": 1, "waiting": 1}));
    assert_eq!(json_of(&app, "/api/v1/studies/SRP2").await.1["not_searched"], Value::Null, "all are searched");
    why(json!({"SRP1": {"copies": 8}}));
    assert_eq!(json_of(&site_at(&folder, "open"), "/api/v1/studies/SRP1").await.1["not_searched"], Value::Null, "reasons that don't add up are not shown");
}

#[tokio::test]
async fn studies_samples_and_specimens_can_be_listed_and_filtered() {
    let app = site("lists", "open");
    assert_eq!(json_of(&app, "/api/v1/studies").await.1["total"], 2);
    assert_eq!(json_of(&app, "/api/v1/studies?state=indiana").await.1["studies"][0]["id"], "SRP1");
    assert_eq!(json_of(&app, "/api/v1/studies?region=ITS1").await.1["total"], 1);
    assert_eq!(json_of(&app, "/api/v1/studies/PRJNA2").await.1["id"], "SRP2");
    let (_, searched) = json_of(&app, "/api/v1/studies?searched=yes").await;
    assert_eq!((&searched["total"], &searched["studies"][0]["samples_searched"]), (&json!(2), &json!(2)));
    assert_eq!(json_of(&app, "/api/v1/studies?searched=no").await.1["total"], 0);
    assert_eq!(json_of(&app, "/api/v1/studies?stat=ohio").await.0, 400, "a misspelled filter is refused, not ignored");
    assert_eq!(json_of(&app, "/api/v1/samples?state=Ohio").await.1["total"], 2);
    let (_, voucher) = json_of(&app, "/api/v1/vouchers/mm1/matches").await;
    assert_eq!((&voucher["sequences"][0]["samples"], &voucher["sequences"][0]["studies"]), (&json!(3), &json!(2)));
    assert_eq!(json_of(&app, "/api/v1/vouchers/MM9/matches").await.0, 404);
}

#[tokio::test]
async fn linked_records_of_one_specimen_count_once() {
    for (name, specimens) in [("linked", 1), ("linked-to-nothing", 2)] {
        let (_, found) = json_of(&site(name, "open"), "/api/v1/studies/SRP1/sequences").await;
        assert_eq!(found["sequences"][0]["specimens"], specimens, "{name}");
    }
}

#[tokio::test]
async fn the_dna_of_a_species_is_added_up_from_its_own_sequences_and_counts_each_sample_once() {
    let (folder, s) = (edition("species"), sequences());
    let db = rusqlite::Connection::open(folder.join("datamine.sqlite")).unwrap();
    db.execute_batch("update sample set facts = json_set(facts, '$.latitude', 39.7712, '$.longitude', -86.1581, '$.collected_from', '2020-09-03', '$.collected_to', '2020-09-03') where number < 2").unwrap();
    let app = site_at(&folder, "open");
    let of = |body: Value| { let app = app.clone(); async move { let (status, _, text) = ask(&app, "POST", "/api/v1/species/dna", &body.to_string()).await; (status, serde_json::from_str::<Value>(&text).unwrap()) } };
    let all: Vec<String> = (1..=12).map(|n| format!("MM{n}")).collect();
    let (status, page) = of(json!({"name": "Psathyrella candolleana", "sequences": all})).await;
    assert_eq!(status, 200, "{page}");
    assert_eq!(page["records"], json!({"asked": 12, "counted": 4, "left_out": {"flagged": 1, "not_here": 1, "not_validated": 3, "other_name": 3}, "other_names": [["Candolleomyces typhae", 2], ["Candida sp.", 1]]}));
    assert_eq!(page["specimens"], 2, "a pair of linked observations is one specimen");
    let rows: Vec<Value> = page["sequences"]["list"].as_array().unwrap().iter().map(|r| json!([r["id"], r["main"], r["specimens"], r["samples"], r["studies"], r["shared"], r["other_species"]])).collect();
    assert_eq!(rows, [json!([hex(&identify(&s.shared)), true, 1, 3, 2, false, []]), json!([hex(&identify(&s.neighbour)), false, 1, 1, 1, true, [{"name": "Candolleomyces typhae", "specimens": 2}]])]);
    assert_eq!(page["sequences"]["unlike"], json!([{"dm": format!("DM{}", short(&bases(3, 190)).to_uppercase()), "id": hex(&identify(&bases(3, 190))), "region": "ITS2", "specimens": 1, "samples": 0}]), "the yeast adds nothing");
    let found = &page["found"];
    assert_eq!((&found["samples"], &found["studies"], &found["samples_only_shared"]), (&json!(3), &json!(2), &json!(0)), "the sample with both variants counts once");
    assert_eq!(found["searched"], json!({"samples": 3, "studies": 2}));
    assert_eq!(found["points"], json!([[39.77, -86.16, 2, 1]]));
    assert_eq!((&found["samples_without_point"], &found["months"][8], &found["years"], &found["samples_without_date"]), (&json!(1), &json!(2), &json!({"2020": 2}), &json!(1)));
    assert_eq!(found["places"]["list"][0], json!({"state": "Ohio", "country": "USA", "samples": 2, "studies": 2, "searched_samples": 2, "searched_studies": 2}));
    assert_eq!(found["materials"]["list"][0]["name"], "soil");
    assert_eq!(found["by_share"]["samples"], json!([0, 0, 0, 3]));
    assert_eq!(page["ecology"], Value::Null, "this edition has none");
    assert_eq!(page.get("specimens_dna"), Some(&Value::Null), "nor lists of verified variants");

    // The other species: it shares its only sequence, and no sample would show it by anything else.
    let (_, page) = of(json!({"name": "Candolleomyces typhae", "sequences": ["mm7", "MM8"]})).await;
    assert_eq!((&page["found"]["samples"], &page["found"]["samples_only_shared"], &page["sequences"]["list"][0]["shared"]), (&json!(1), &json!(0), &json!(false)), "one specimen of another species can be a mistake");
    let (_, page) = of(json!({"name": "Candolleomyces typhae", "names": ["Psathyrella candolleana"], "sequences": ["MM1", "MM7"]})).await;
    assert_eq!(page["records"]["counted"], 2, "a page can gather several names");
    // What only shares its DNA with another species can be left out of every count, and is still counted.
    let shared = |without: bool| of(json!({"name": "Psathyrella candolleana", "sequences": ["MM5"], "without_shared": without}));
    let count = |page: &Value| json!([page["found"]["samples"], page["found"]["samples_only_shared"], page["found"]["without_shared"], page["found"]["months"][8], page["found"]["months_searched"][8]]);
    assert_eq!((count(&shared(false).await.1), count(&shared(true).await.1)), (json!([1, 1, false, 1, 2]), json!([0, 1, true, 0, 2])));
    let (_, own) = of(json!({"name": "Psathyrella candolleana", "sequences": ["MM1", "MM5"], "without_shared": true})).await;
    assert_eq!(count(&own), json!([3, 0, true, 2, 2]), "a sample that also holds a sequence of its own stays");
    let (status, page) = of(json!({"name": "Nothing here", "sequences": ["MM99"]})).await;
    assert_eq!((status, &page["found"]["samples"], &page["sequences"]["total"]), (200, &json!(0), &json!(0)));
    for wrong in [json!({"sequences": ["MM1"]}), json!({"name": "A b"}), json!({"name": "A b", "sequences": [1]}), json!({"name": "A b", "sequences": vec!["MM1"; 3001]}), json!({"name": "A b", "sequences": [], "limit": 1}), json!({"name": "A b", "sequences": [], "without_shared": "yes"})] {
        assert_eq!(of(wrong.clone()).await.0, 400, "{}", wrong.to_string().chars().take(60).collect::<String>());
    }
}

#[tokio::test]
async fn a_study_page_lists_its_papers_samples_and_sequences() {
    let app = site("study", "open");
    let s = sequences();
    let (_, study) = json_of(&app, "/api/v1/studies/prjna1").await;
    assert_eq!((&study["id"], study["papers"].as_array().unwrap().len(), study["searched"].as_array().unwrap().len()), (&json!("SRP1"), 2, 2));
    let (_, found) = json_of(&app, "/api/v1/studies/SRP1/sequences").await;
    assert_eq!(found["total"], 2);
    let first = &found["sequences"][0];
    assert_eq!((&first["id"], &first["reads_here"], &first["samples_here"], &first["samples"], &first["studies"]), (&json!(hex(&identify(&s.shared))), &json!(200), &json!(2), &json!(3), &json!(2)));
    assert_eq!((&first["specimen_name"], &first["specimens"]), (&json!("Psathyrella candolleana"), &json!(1)), "only confirmed names count");
    assert_eq!((&first["negative_controls"], &first["mock_communities"]), (&json!(1), &json!(0)));
    assert_eq!((&first["own_negative_reads"], &first["own_positive_reads"]), (&json!(5), &Value::Null), "a control nobody read is not a zero");
    assert_eq!(found["sequences"][1]["own_negative_reads"], 0);
    assert_eq!(study["controls"].as_array().unwrap().len(), 2);
    assert_eq!(json_of(&app, "/api/v1/studies/SRP2").await.1["controls"], json!([]));
    assert_eq!(found["sequences"][1]["specimen_name"], Value::Null, "one base apart is another sequence");
    assert_eq!(json_of(&app, "/api/v1/studies/SRP1/sequences?region=ITS1").await.1["total"], 0);
    assert_eq!(json_of(&app, "/api/v1/studies/SRP1/sequences?limit=1&offset=1").await.1["sequences"].as_array().unwrap().len(), 1);
    assert_eq!(ask(&app, "GET", "/api/v1/studies/SRP2/sequences?format=tsv", "").await.2.lines().count(), 2);
    assert_eq!(json_of(&app, "/api/v1/studies/SRP9").await.0, 404);
    assert_eq!(json_of(&app, "/api/v1/studies/SRP9/sequences").await.0, 404);
}

#[test]
fn an_edition_that_is_not_what_its_manifest_says_is_not_switched_on() {
    let folder = edition("check");
    Edition::open(&folder).unwrap().check(None).unwrap();
    let manifest: Value = serde_json::from_slice(&std::fs::read(folder.join("manifest.json")).unwrap()).unwrap();
    let with = |change: &dyn Fn(&mut Value)| {
        let mut m = manifest.clone();
        change(&mut m);
        std::fs::write(folder.join("manifest.json"), m.to_string()).unwrap();
        Edition::open(&folder).and_then(|e| e.check(None)).map_err(|e| e.to_string())
    };
    assert!(with(&|m| m["counts"]["found"] = 5.into()).unwrap_err().contains("table found"));
    assert!(with(&|m| m["checks"][0]["samples"] = 4.into()).unwrap_err().contains("has counts"));
    assert!(with(&|m| m["checks"] = json!([])).unwrap_err().contains("no test questions"));
    assert!(with(&|m| m["format"] = 2.into()).unwrap_err().contains("format 1"));
    std::fs::write(folder.join("pages/studies.json"), "[]").unwrap();
    assert!(with(&|_| ()).unwrap_err().contains("checksum"));
}

#[test]
fn what_an_edition_shares_with_a_checked_one_is_not_read_again_but_everything_else_is() {
    let (old, new) = (edition("checked"), edition("checked-next"));
    let link = |name: &str| {
        std::fs::remove_file(new.join(name)).unwrap();
        std::fs::hard_link(old.join(name), new.join(name)).unwrap();
    };
    let check = || Edition::open(&new).and_then(|e| e.check(Some(&old))).map_err(|e| e.to_string());
    let manifest: Value = serde_json::from_slice(&std::fs::read(old.join("manifest.json")).unwrap()).unwrap();
    let says = |folder: &std::path::Path, m: &Value| std::fs::write(folder.join("manifest.json"), m.to_string()).unwrap();
    says(&new, &manifest);
    link("datamine.sqlite");
    check().unwrap();

    // The shared file was not read: damage that both manifests agree on goes unseen. A check without the old edition sees it.
    let mut both = manifest.clone();
    both["files"]["datamine.sqlite"]["sha256"] = "0".into();
    both["counts"]["found"] = 5.into();
    says(&old, &both);
    says(&new, &both);
    check().unwrap();
    assert!(Edition::open(&new).unwrap().check(None).is_err());

    says(&old, &manifest);
    assert!(check().unwrap_err().contains("datamine.sqlite does not match"), "the two manifests must say the same of it");
    let mut fewer = manifest.clone();
    fewer["counts"]["record"] = 1.into();
    says(&new, &fewer);
    assert!(check().unwrap_err().contains("table record"), "the specimens are always counted");
    says(&new, &manifest);
    std::fs::write(new.join("pages/studies.json"), "[]").unwrap();
    assert!(check().unwrap_err().contains("studies.json"), "a file of its own is read");
}

#[tokio::test]
async fn studies_that_hold_the_same_samples_count_as_one_but_are_listed_apart() {
    let folder = edition("study-groups");
    let id = short(&sequences().shared);
    let db = rusqlite::Connection::open(folder.join("datamine.sqlite")).unwrap();
    assert_eq!(db.execute("update sample set facts = json_set(facts, '$.study_group', 'SRP1') where study = 'SRP2'", []).unwrap(), 1);
    db.execute("update summary set studies = 1", []).unwrap();
    drop(db);
    let app = site_at(&folder, "open");
    let (_, page) = json_of(&app, &format!("/api/v1/sequences/{id}")).await;
    assert_eq!((&page["counts"]["studies"], page["studies"].as_array().unwrap().len()), (&json!(1), 2));
    let (_, _, found) = ask_json(&app, "/api/v1/search", &json!({"sequences": sequences().shared})).await;
    let text = found.to_string();
    assert!(text.contains("\"studies\":1") && !text.contains("\"studies\":2"), "{found}");
    let (_, all) = json_of(&app, "/api/v1/samples/totals").await;
    assert_eq!((&all["studies"], all["by"]["study"].as_array().unwrap().len()), (&json!(1), 2));
    assert_eq!(all["by"]["state"], json!([["Ohio", 2, 1], ["Indiana", 1, 1]]));
}

#[tokio::test]
async fn a_study_whose_samples_are_at_several_sites_counts_once_for_each_but_is_listed_once() {
    let folder = edition("study-sites");
    let id = short(&sequences().shared);
    let db = rusqlite::Connection::open(folder.join("datamine.sqlite")).unwrap();
    // All three samples in one study, the first two at one site and the third at another.
    db.execute("update sample set facts = json_set(facts, '$.study', 'SRP1', '$.study_group', 'NEON-' || (number / 2)), study = 'SRP1'", []).unwrap();
    drop(db);
    let app = site_at(&folder, "open");
    let (_, page) = json_of(&app, &format!("/api/v1/sequences/{id}")).await;
    assert_eq!((&page["counts"]["studies"], page["studies"].as_array().unwrap().len()), (&json!(2), 1), "{page}");
    let (_, all) = json_of(&app, "/api/v1/samples/totals").await;
    assert_eq!((&all["studies"], all["by"]["study"].as_array().unwrap().len()), (&json!(2), 1));
    let narrowed = ask_json(&app, "/api/v1/sequences/together", &json!({"ITS2": [page["id"]]})).await.2;
    assert_eq!(narrowed["studies"], json!(2), "{narrowed}");
}

/// A site that asks for a sign-in, and the cookies of three people who have signed in to it.
fn signed_in(name: &str, mycoblast: MycoBlast) -> (Router, [String; 3]) {
    signed_in_to(name, Services { mycoblast, ..alone() })
}

fn signed_in_to(name: &str, services: Services) -> (Router, [String; 3]) {
    signed_in_at(name, "signin", services)
}

fn signed_in_at(name: &str, access: &str, services: Services) -> (Router, [String; 3]) {
    let signer = SigningKey::from_bytes(&[7; 32]);
    let pem = signer.verifying_key().to_public_key_pem(LineEnding::LF).unwrap();
    let (access, alerts) = Access::from_env(|k| Some(match k {
        "DATAMINE_ACCESS" => access.into(),
        "DATAMINE_PUBLIC_ORIGIN" => "https://datamine.mycomap.org".into(),
        "DATAMINE_SESSION_SECRET" => "s".repeat(40),
        "DATAMINE_BRIDGE_PUBLIC_KEY" => pem.clone(),
        _ => return None,
    }));
    assert!(alerts.is_empty(), "{alerts:?}");
    let cookies = ["1", "2", "3"].map(|person| {
        let now = now();
        let start = access.start("/search", now);
        let nonce = start.location.as_ref().unwrap().split(['=', '&']).nth(1).unwrap();
        let body = URL_SAFE_NO_PAD.encode(json!({"v": 1, "sub": person, "aud": "https://datamine.mycomap.org", "nonce": nonce, "iat": now, "exp": now + 60}).to_string());
        let token = format!("{body}.{}", URL_SAFE_NO_PAD.encode(signer.sign(body.as_bytes()).to_bytes()));
        let done = access.callback(start.cookies[0].split(';').next().unwrap(), &token, now);
        done.cookies.last().unwrap().split(';').next().unwrap().to_owned()
    });
    (site::router(Edition::open(&edition(name)).unwrap(), services, access, Path::new(WEB)).unwrap(), cookies)
}

/// What the pretend mycomap.org was asked: "<path> for:<the person, if the key came with it> <body>".
type Heard = Arc<Mutex<Vec<String>>>;

/// A small mycomap.org, where Cyd's account (3) is not linked: every job has one MycoMap match and one Types match. Types answers "wait" once, GenBank is down.
async fn pretend_mycomap() -> (String, Heard) {
    let heard = Heard::default();
    let log = heard.clone();
    let app = Router::new().fallback(move |request: Request<Body>| {
        let log = log.clone();
        async move {
            let path = request.uri().to_string();
            let (key, person) = {
                let header = |name: &str| request.headers().get(name).map(|v| v.to_str().unwrap().to_owned());
                (header("x-datamine-key"), header("x-datamine-user"))
            };
            let body = String::from_utf8(request.into_body().collect().await.unwrap().to_bytes().to_vec()).unwrap();
            let asked_before = {
                let mut log = log.lock().unwrap();
                log.push(format!("{path} for:{} {body}", if key.is_some() { person.as_deref().unwrap_or("?") } else { "nobody" }));
                log.iter().filter(|l| l.starts_with(&format!("{path} "))).count() - 1
            };
            let bases = "ACGT".repeat(20);
            let report = |id: &str, def: &str| (200, format!("<BlastOutput><Hit><Hit_id>{id}</Hit_id><Hit_def>{def}</Hit_def><Hit_accession>{id}</Hit_accession><Hsp><Hsp_query-from>1</Hsp_query-from><Hsp_query-to>80</Hsp_query-to><Hsp_hit-from>1</Hsp_hit-from><Hsp_hit-to>80</Hsp_hit-to><Hsp_identity>79</Hsp_identity><Hsp_qseq>{bases}</Hsp_qseq><Hsp_hseq>{bases}</Hsp_hseq></Hsp></Hit></BlastOutput>"));
            let (status, answer) = match path.as_str() {
                "/api/mycoblast/submit" if key.as_deref() != Some("good") => (401, json!({"error": "Invalid DataMine key", "code": "unauthorized"}).to_string()),
                "/api/mycoblast/submit" if person.as_deref() == Some("3") => (400, json!({"error": "Your account is not linked", "code": "not_linked"}).to_string()),
                "/api/mycoblast/submit" => (200, json!({"job_id": if body.contains("\"localOnly\":true") { 5 } else { 6 }}).to_string()),
                "/api/mycoblast/5" => (200, json!({"local": {"status": "complete", "has_results": asked_before > 0}, "ncbi": {"status": null, "has_results": false}}).to_string()),
                "/api/mycoblast/6" => (200, json!({"local": {"has_results": true}, "ncbi": {"status": "pending", "has_results": false}, "ncbi_service": {"state": "unavailable"}}).to_string()),
                "/api/mycoblast/5/local" => report("11", "A1-iNat5"),
                "/api/mycoblast/5/types" if key.is_none() => (404, "{}".into()),
                "/api/mycoblast/5/types" if asked_before == 0 => (202, json!({"status": "queued"}).to_string()),
                "/api/mycoblast/5/types" => report("N_AB123456", "A type |sp=Russula typica |type=holotype"),
                "/api/mycoblast/adjusted-identity/batch" => (200, json!({"results": {"0": {"identity": 98.75, "score_aligned": "|".repeat(79) + " "}}}).to_string()),
                "/api/mycomap/sequences/batch?ids=11" => (200, json!({"sequences": [{"id": "11", "scientificName": "Russula mariae", "inatObservationId": 5, "validationStatus": "verified", "flags": []}]}).to_string()),
                "/api/mycoblast/hit-observations" => (200, json!({"observations": {"inat:5": {"state": "Indiana", "country": "US", "observedOn": "2024-08-01", "by": "Ada Field"}}}).to_string()),
                _ => (500, "{}".into()),
            };
            (axum::http::StatusCode::from_u16(status).unwrap(), answer)
        }
    });
    let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
    let address = format!("http://{}", listener.local_addr().unwrap());
    tokio::spawn(async move { axum::serve(listener, app).await.unwrap() });
    (address, heard)
}

#[tokio::test]
async fn a_link_opens_the_same_search_for_anyone_who_can_sign_in_and_for_nobody_else() {
    let file = std::env::temp_dir().join(format!("datamine-test-{}-searches.sqlite", std::process::id()));
    let _ = std::fs::remove_file(&file);
    let open = || Services { searches: Searches::open(&file).unwrap(), ..alone() };
    let (app, [ada, ben, _]) = signed_in_to("links", open());
    let search = json!({"sequences": ">mine\nACGT", "settings": {"view": "classic", "merge": {"on": true, "at": 98.9}}});
    let (status, made) = as_person(&app, &ada, "POST", "/api/v1/searches", &search.to_string()).await;
    assert_eq!(status, 200, "{made}");
    let id = made["id"].as_str().unwrap().to_owned();
    assert_eq!(id.len(), 16);
    assert_eq!(as_person(&app, &ben, "POST", "/api/v1/searches", &search.to_string()).await.1["id"], id, "the same search has one link");
    let other = json!({"sequences": ">mine\nACGT", "settings": {"view": "modern"}});
    assert_ne!(as_person(&app, &ada, "POST", "/api/v1/searches", &other.to_string()).await.1["id"], id, "other settings are another link");

    // After a restart with a newer edition, for someone else.
    let (app, [_, ben, _]) = signed_in_to("links-later", open());
    let (status, found) = as_person(&app, &ben, "GET", &format!("/api/v1/searches/{id}"), "").await;
    assert_eq!((status, &found["sequences"], &found["settings"]), (200, &search["sequences"], &search["settings"]));
    assert_eq!((&found["edition"], &found["current_edition"]), (&json!("links"), &json!("links-later")));
    assert!(found["made"].as_i64().unwrap() > 1_700_000_000 && found.get("person").is_none(), "who made it is not told");
    assert_eq!(as_person(&app, &ben, "GET", "/api/v1/searches/AAAAAAAAAAAAAAAA", "").await.0, 404);

    assert_eq!(ask(&app, "GET", &format!("/api/v1/searches/{id}"), "").await.0, 200, "a reader needs no sign-in");
    assert_eq!(ask(&app, "POST", "/api/v1/searches", &search.to_string()).await.0, 401);
    let (status, headers, _) = ask(&app, "GET", "/search/AAAAAAAAAAAAAAAA", "").await;
    assert_eq!((status, headers["location"].to_str().unwrap()), (302, "/signin?to=/search/AAAAAAAAAAAAAAAA"), "signing in leads back to the link");

    for (why, wrong) in [("nothing", json!({"sequences": " ", "settings": {}})), ("no settings", json!({"sequences": "ACGT"})), ("long settings", json!({"sequences": "ACGT", "settings": {"a": "x".repeat(5000)}})),
        ("too many", json!({"sequences": ">a\nACGT\n".repeat(101), "settings": {}}))] {
        assert_eq!(as_person(&app, &ben, "POST", "/api/v1/searches", &wrong.to_string()).await.0, 400, "{why}");
    }
    let many = Searches::open(&file).unwrap();
    for i in 0..999 {
        many.save(Some("2"), json!({"sequences": "ACGT", "settings": {"i": i}}).to_string().as_bytes(), "e", now()).map_err(|e| e.2).unwrap();
    }
    let one = |i: i32| json!({"sequences": "ACGTA", "settings": {"i": i}}).to_string();
    assert_eq!(as_person(&app, &ben, "POST", "/api/v1/searches", &one(1)).await.0, 200, "the 1,000th of the day");
    assert_eq!(as_person(&app, &ben, "POST", "/api/v1/searches", &one(2)).await.0, 429);
}

/// Waits until a search's results are kept, as the page does.
async fn kept(app: &Router, cookie: &str, id: &str) -> Value {
    for _ in 0..200 {
        let now = as_person(app, cookie, "GET", &format!("/api/v1/searches/{id}/versions"), "").await.1;
        if now["keeping"] == false {
            return now;
        }
        tokio::time::sleep(Duration::from_millis(50)).await;
    }
    panic!("the results of {id} are still being kept");
}

#[tokio::test]
async fn the_results_of_a_link_are_kept_as_versions_that_never_change() {
    let (searches, results) = (results_file("versions-searches"), results_file("versions"));
    let _ = std::fs::remove_file(results.with_file_name(format!("{}-cited.sqlite", results.file_stem().unwrap().to_str().unwrap())));
    let open = || Services { searches: Searches::open(&searches).unwrap(), results: Results::open(&results).unwrap(), ..alone() };
    let (app, [ada, ben, _]) = signed_in_at("versions", "browse", open());
    let s = sequences();
    let text = format!(">one\n{}\n>two\n{}", s.shared, s.neighbour);
    let made = as_person(&app, &ada, "POST", "/api/v1/searches", json!({"sequences": text, "settings": {}, "automatic": true}).to_string()).await.1;
    assert_eq!(made["versions"], json!([]));
    let id = made["id"].as_str().unwrap().to_owned();
    let (page, versions) = (format!("/search/{id}"), format!("/api/v1/searches/{id}/versions"));
    assert_eq!(ask(&app, "GET", &page, "").await.0, 200, "the first reader need not have signed in");

    let wish = |edition: &str, difference: f64| json!({"edition": edition, "difference": difference, "merged": [{"region": "ITS2", "identity": 99.2}, null]}).to_string();
    assert_eq!(as_person(&app, &ben, "POST", &versions, wish("older", 0.03)).await.0, 409, "what the page shows is from other data");
    for wrong in [wish("versions", 0.04), "x".into(), json!({"edition": "versions", "likely_errors": 1}).to_string()] {
        assert_eq!(as_person(&app, &ben, "POST", &versions, wrong).await.0, 400);
    }
    assert_eq!(as_person(&app, &ben, "POST", &versions, wish("versions", 0.03)).await, (200, json!({"keeping": true})));
    let list = kept(&app, &ben, &id).await;
    assert_eq!((&list["failed"], list["versions"].as_array().unwrap().len()), (&Value::Null, 1), "{list}");
    let first = &list["versions"][0];
    assert_eq!((&first["number"], &first["edition"], &first["difference"], &first["likely_errors"]), (&json!(1), &json!("versions"), &json!(0.03), &json!(false)));
    assert!(first.get("person").is_none(), "who kept it is not told");
    assert_eq!(as_person(&app, &ada, "POST", &versions, wish("versions", 0.03)).await.1, json!({"number": 1}), "the same data is not kept twice");
    let search = as_person(&app, &ada, "POST", "/api/v1/search", json!({"sequences": s.neighbour}).to_string()).await.1;
    let file = |n: i64, place: usize| format!("{versions}/{n}/{place}");
    let two = json_of(&app, &file(1, 1)).await.1;
    assert_eq!((&two["sequence"], &two["search"]["pieces"][0]["matches"], &two["merged"]), (&json!(s.neighbour), &search["results"][0]["pieces"][0]["matches"], &Value::Null));
    assert!(json_of(&app, &file(1, 0)).await.1["merged"]["answer"]["matches"].as_u64() > Some(0));
    assert_eq!(ask(&app, "GET", &file(1, 2), "").await.0, 404);

    // A reader who has not signed in gets the page and what was kept, and nothing else.
    let (status, headers, text_of_page) = ask(&app, "GET", &page, "").await;
    assert!(status == 200 && text_of_page.contains("<body data-reader>") && headers["x-robots-tag"].to_str().unwrap().contains("noindex"));
    assert!(!as_person(&app, &ben, "GET", &format!("/api/v1/searches/{id}"), "").await.1["versions"].as_array().unwrap().is_empty());
    assert_eq!(ask(&app, "GET", &format!("/api/v1/searches/{id}"), "").await.0, 200);
    assert_eq!(ask(&app, "POST", "/api/v1/search", &json!({"sequences": s.shared}).to_string()).await.0, 401);

    assert_eq!(ask(&app, "POST", &versions, &wish("versions", 0.05)).await.0, 403, "a reader adds no version");

    // The first to open a link has not signed in: the results are kept as the page of whoever made it asked.
    let keep = json!({"difference": 0.03, "merged": [{"region": "ITS2", "identity": 99.2}]});
    let made = as_person(&app, &ada, "POST", "/api/v1/searches", json!({"sequences": s.shared, "settings": {"first": 1}, "automatic": true, "keep": keep}).to_string()).await.1;
    let theirs = format!("/api/v1/searches/{}/versions", made["id"].as_str().unwrap());
    let (status, _, answer) = ask(&app, "POST", &theirs, &json!({"edition": "versions", "difference": 0.03, "merged": [{"identity": 50}]}).to_string()).await;
    assert_eq!((status, answer.as_str()), (200, r#"{"keeping":true}"#));
    assert_eq!(kept(&app, &ben, made["id"].as_str().unwrap()).await["versions"].as_array().unwrap().len(), 1);
    assert_eq!(json_of(&app, &format!("{theirs}/1/0")).await.1["merged"]["options"], keep["merged"][0], "nothing is taken from the reader but how far to look");
    assert_eq!(ask(&app, "POST", &format!("/api/v1/searches/{}", made["id"].as_str().unwrap()), "{}").await.0, 401);

    // With newer data the old version stays as it was, and a new one goes beside it.
    let before = ask(&app, "GET", &file(1, 0), "").await.2;
    let (app, [ada, ..]) = signed_in_at("versions-later", "browse", open());
    as_person(&app, &ada, "POST", &versions, wish("versions-later", 0.03)).await;
    let list = kept(&app, &ada, &id).await["versions"].clone();
    assert_eq!(list.as_array().unwrap().iter().map(|v| (v["number"].as_i64().unwrap(), v["edition"].as_str().unwrap())).collect::<Vec<_>>(), [(1, "versions"), (2, "versions-later")]);
    assert_eq!(ask(&app, "GET", &file(1, 0), "").await.2, before);

    // A link from before said that a sign-in is needed, and nothing is known of how to keep it. It opens for everyone all the same.
    let older = as_person(&app, &ada, "POST", "/api/v1/searches", json!({"sequences": s.shared, "settings": {}}).to_string()).await.1;
    let id = older["id"].as_str().unwrap();
    assert_eq!(ask(&app, "POST", &format!("/api/v1/searches/{id}/versions"), &json!({"edition": "versions-later", "difference": 0.03}).to_string()).await.0, 200);
    assert_eq!(kept(&app, &ada, id).await["versions"].as_array().unwrap().len(), 1);
    for path in [format!("/search/{id}"), format!("/api/v1/searches/{id}"), format!("/api/v1/searches/{id}/versions/1/0")] {
        assert!(opened_to_all(&app, &path).await, "{path}");
    }
    assert!(!opened_to_all(&app, "/search/AAAAAAAAAAAAAAAA").await, "a link that is none leads to the sign-in");
}

async fn opened_to_all(app: &Router, path: &str) -> bool {
    let (status, headers, _) = ask(app, "GET", path, "").await;
    opened(status, &headers)
}

/// A file of its own for the saved results of one test.
fn results_file(name: &str) -> PathBuf {
    let file = std::env::temp_dir().join(format!("datamine-test-{}-{name}.sqlite", std::process::id()));
    let _ = std::fs::remove_file(&file);
    file
}

#[tokio::test]
async fn a_saved_result_holds_what_its_page_asks_for_and_opens_for_anyone_who_has_its_id() {
    let file = results_file("results");
    let open = || Services { results: Results::open(&file).unwrap(), ..alone() };
    let (app, [ada, _, _]) = signed_in_to("results", open());
    let s = sequences();
    let ask_ada = |path: &'static str, body: Value| { let (app, ada) = (app.clone(), ada.clone()); async move { as_person(&app, &ada, "POST", &format!("/api/v1/{path}"), body.to_string()).await } };
    let (status, made) = ask_ada("saved-results", json!({"sequence": s.shared, "difference": 0.03})).await;
    assert_eq!((status, &made["edition"], &made["difference"]), (200, &json!("results"), &json!(0.03)), "{made}");
    let address = format!("/api/v1/saved-results/{}", made["id"].as_str().unwrap());

    // Signed out, after a restart with another edition, in a site where everything else needs a sign-in.
    let (later, _) = signed_in_to("results-later", open());
    let (status, headers, text) = ask(&later, "GET", &address, "").await;
    assert_eq!((status, headers["datamine-sha256"].to_str().unwrap()), (200, made["sha256"].as_str().unwrap()));
    assert_eq!((hex(&Sha256::digest(&text)), text.len()), (made["sha256"].as_str().unwrap().to_owned(), made["bytes"].as_u64().unwrap() as usize));
    let saved: Value = serde_json::from_str(&text).unwrap();
    assert_eq!((&saved["edition"], &saved["sequence"], &saved["made"], &saved["format"]), (&json!("results"), &json!(s.shared), &made["made"], &json!(1)));
    assert!(!text.contains("\"person\""), "who made it is not told");
    let packed = Request::builder().uri(&address).header("accept-encoding", "gzip").body(Body::empty()).unwrap();
    let packed = later.clone().oneshot(packed).await.unwrap();
    assert_eq!(packed.headers()["content-encoding"], "gzip");
    assert_eq!(datamine_server::results::unpack(&packed.into_body().collect().await.unwrap().to_bytes()).map_err(|e| e.2).unwrap(), text.as_bytes());

    // It says what the server answers to the same questions.
    let search = ask_ada("search", json!({"sequences": s.shared})).await.1;
    assert_eq!(saved["search"]["pieces"], search["results"][0]["pieces"]);
    let matches = search["results"][0]["pieces"][1]["matches"].as_array().unwrap().clone();
    let public: Vec<&Value> = matches.iter().filter(|m| m["samples"].as_i64() > Some(0)).collect();
    assert_eq!(public.len(), 2);
    for m in &public {
        let id = m["id"].as_str().unwrap();
        let (_, columns) = as_person(&app, &ada, "GET", &format!("/api/v1/sequences/{id}/samples?region=ITS2"), "").await;
        let own = &saved["held"]["ITS2"][id];
        let (names, places) = (&saved["samples"]["id"]["values"], own["at"].as_array().unwrap());
        assert_eq!(places.iter().map(|i| &names[i.as_u64().unwrap() as usize]).collect::<Vec<_>>(), columns["samples"].as_array().unwrap().iter().map(|x| &x["id"]).collect::<Vec<_>>(), "in the same order");
        assert_eq!(own["reads"].as_array().unwrap().iter().collect::<Vec<_>>(), columns["samples"].as_array().unwrap().iter().map(|x| &x["reads"]).collect::<Vec<_>>());
    }
    assert_eq!(saved["checked"]["ITS2"], ask_ada("sequences/together", json!({"ITS2": []})).await.1["checked"]);
    assert_eq!(saved["distances"]["ITS2 show"], ask_ada("distances", json!({"sequence": s.shared, "region": "ITS2", "difference": 0.03})).await.1);
    let finds = ask_ada("sequences/finds", json!({"ITS2": [], "records": ["MM1", "MM3", "QB1"]})).await.1;
    assert_eq!(saved["records"], finds["records"], "{saved}");
    assert_eq!(saved["studies"]["SRP1"], json!({"title": "Study SRP1", "group": "SRP1"}));
    assert_eq!(saved["names"], json!({"complete": false, "found": {}}), "MycoMap.org did not answer");
    assert!(saved["matches"].as_u64() > Some(0));
    assert_eq!(saved["matches"], made["matches"]);
}

#[tokio::test]
async fn saving_a_result_needs_a_sign_in_and_one_good_sequence() {
    let (app, [ada, _, _]) = signed_in_at("results-refused", "browse", Services { results: Results::open(&results_file("refused")).unwrap(), ..alone() });
    let good = json!({"sequence": sequences().shared}).to_string();
    assert_eq!(ask(&app, "POST", "/api/v1/saved-results", &good).await.0, 401);
    assert_eq!(ask(&app, "GET", "/api/v1/saved-results/AAAAAAAAAAAAAAAA", "").await.0, 404);
    assert_eq!(ask(&app, "GET", "/api/v1/saved-results", "").await.0, 401);
    for wrong in [json!({}), json!({"sequence": "ACGT"}), json!({"sequence": format!(">a\n{0}\n>b\n{0}", sequences().shared)}), json!({"sequence": sequences().shared, "difference": 0.04}), json!({"sequences": sequences().shared})] {
        assert_eq!(as_person(&app, &ada, "POST", "/api/v1/saved-results", wrong.to_string()).await.0, 400, "{wrong}");
    }
    assert_eq!(as_person(&app, &ada, "POST", "/api/v1/saved-results", good.clone()).await.0, 200);
    let off = signed_in("results-off", no_mycoblast());
    assert_eq!(as_person(&off.0, &off.1[0], "POST", "/api/v1/saved-results", good.clone()).await.0, 503, "without a file for them");
    let everyone = site::router(Edition::open(&edition("results-open")).unwrap(), Services { results: Results::open(&results_file("open")).unwrap(), ..alone() }, Access::Open, Path::new(WEB)).unwrap();
    assert_eq!(ask(&everyone, "POST", "/api/v1/saved-results", &good).await.0, 403, "nor for nobody in particular where all is open");
}

#[test]
fn a_saved_result_goes_after_90_days_only_if_nobody_opened_it() {
    let (kept, day) = (Results::open(&results_file("unopened")).unwrap(), 24 * 60 * 60);
    let save = |person: &str, on: i64| kept.save(Some(person), json!({"edition": "e"}), false, on * day).map_err(|e| e.2).map(|r| r["id"].as_str().unwrap().to_owned());
    let (unopened, opened) = (save("1", 0).unwrap(), save("1", 0).unwrap());
    assert!(kept.find(&opened).is_ok());
    save("1", 91).unwrap();
    assert!(kept.find(&unopened).is_err() && kept.find(&opened).is_ok());
    for _ in 0..500 {
        save("2", 200).unwrap();
    }
    assert!(save("2", 200).unwrap_err().contains("500") && save("3", 200).is_ok() && save("2", 202).is_ok(), "a day has a limit for each person");
}

#[test]
fn a_cited_result_stays_for_good_in_a_file_of_its_own() {
    let file = results_file("cited");
    let own = file.with_file_name(format!("{}-cited.sqlite", file.file_stem().unwrap().to_str().unwrap()));
    let _ = std::fs::remove_file(&own);
    let (kept, day) = (Results::open(&file).unwrap(), 24 * 60 * 60);
    let save = |person: &str, cite: bool, on: i64| kept.save(Some(person), json!({"edition": "e"}), cite, on * day).map_err(|e| e.2).map(|r| r["id"].as_str().unwrap().to_owned());
    let (saved, cited) = (save("1", false, 0).unwrap(), save("1", true, 0).unwrap());
    save("1", false, 4000).unwrap();
    assert!(kept.find(&saved).is_err() && kept.find(&cited).is_ok(), "nobody opened it for years");
    for _ in 0..50 {
        save("2", true, 5000).unwrap();
    }
    assert!(save("2", true, 5000).unwrap_err().contains("50") && save("2", false, 5000).is_ok() && save("3", true, 5000).is_ok(), "a day has a limit for each person");
    drop(kept);
    std::fs::remove_file(&file).unwrap();
    assert!(own.exists() && Results::open(&file).unwrap().find(&cited).is_ok(), "the copied file alone is enough");
}

#[tokio::test]
async fn a_cited_result_opens_for_every_reader_on_a_page_of_its_own() {
    let (app, [ada, _, _]) = signed_in_at("cited", "browse", Services { results: Results::open(&results_file("cited-page")).unwrap(), ..alone() });
    let ask_for = |cite: Value| json!({"sequence": sequences().shared, "cite": cite}).to_string();
    let (status, made) = as_person(&app, &ada, "POST", "/api/v1/saved-results", ask_for(json!(true))).await;
    assert_eq!(status, 200, "{made}");
    let id = made["id"].as_str().unwrap();
    let (status, headers, page) = ask(&app, "GET", &format!("/cited/{id}"), "").await;
    assert!(status == 200 && page.contains("id=\"out\"") && headers["x-robots-tag"].to_str().unwrap().contains("noindex"));
    assert_eq!(ask(&app, "GET", &format!("/api/v1/saved-results/{id}"), "").await.0, 200);
    assert_eq!(ask(&app, "POST", "/api/v1/saved-results", &ask_for(json!(true))).await.0, 401, "citing needs a sign-in");
    assert_eq!(ask(&app, "GET", "/search", "").await.0, 302, "and so does the search page");
    assert_eq!(as_person(&app, &ada, "POST", "/api/v1/saved-results", ask_for(json!("yes"))).await.0, 400);

    // What the page adds up past its list is kept as the page got it.
    let options = json!({"region": "ITS2", "identity": 99.2});
    let with = |cite: bool, merged: Value| json!({"sequence": sequences().shared, "cite": cite, "merged": merged}).to_string();
    let (status, made) = as_person(&app, &ada, "POST", "/api/v1/saved-results", with(true, options.clone())).await;
    assert_eq!(status, 200, "{made}");
    let file = json_of(&app, &format!("/api/v1/saved-results/{}", made["id"].as_str().unwrap())).await.1;
    let now = as_person(&app, &ada, "POST", "/api/v1/merged", json!({"sequence": sequences().shared, "region": "ITS2", "identity": 99.2}).to_string()).await.1;
    assert_eq!(file["merged"], json!({"options": options, "answer": now}));
    assert!(now["matches"].as_u64() > Some(0));
    for wrong in [with(true, json!("all")), with(true, json!({"region": "ITS2", "identity": 20})), with(false, options)] {
        assert_eq!(as_person(&app, &ada, "POST", "/api/v1/saved-results", wrong.clone()).await.0, 400, "{wrong}");
    }
}

#[test]
fn a_search_saved_by_itself_goes_after_90_days_unless_its_link_was_used() {
    let file = std::env::temp_dir().join(format!("datamine-test-{}-unused.sqlite", std::process::id()));
    let _ = std::fs::remove_file(&file);
    let (kept, day) = (Searches::open(&file).unwrap(), 24 * 60 * 60);
    let save = |text: &str, automatic: bool, on: i64| kept.save(Some("1"), json!({"sequences": text, "settings": {}, "automatic": automatic}).to_string().as_bytes(), "e", on * day).map_err(|e| e.2).unwrap()["id"].as_str().unwrap().to_owned();
    let [unused, opened, again, asked, both] = [save("A", true, 0), save("C", true, 0), save("G", true, 0), save("T", false, 0), save("AC", true, 0)];
    assert!(kept.find(&opened, "e").is_ok());
    assert_eq!(save("G", true, 60), again, "the same search keeps its address");
    assert_eq!(save("AC", false, 1), both, "a link was asked for after all");
    save("later", true, 91);
    let there = |id: &str| kept.find(id, "e").is_ok();
    assert!(!there(&unused), "nobody used its link");
    assert!(there(&opened) && there(&asked) && there(&both), "a link that was used or asked for stays");
    assert!(there(&again), "it was made again 31 days ago");
}

#[tokio::test]
async fn without_a_file_for_them_links_are_off_and_the_search_still_works() {
    let (app, [ada, _, _]) = signed_in("no-links", no_mycoblast());
    let (status, why) = as_person(&app, &ada, "POST", "/api/v1/searches", r#"{"sequences": "ACGT", "settings": {}}"#).await;
    assert_eq!((status, &why["error"]["code"]), (503, &json!("not_set_up")));
    let (none, alert) = Searches::from_env(|_| Some("/no/such/folder/searches.sqlite".into()));
    assert!(alert.unwrap().contains("DATAMINE_SEARCHES") && none.find("x", "e").is_err());
    assert_eq!(as_person(&app, &ada, "POST", "/api/v1/search", &json!({"sequences": sequences().shared}).to_string()).await.0, 200);
}

async fn blast(app: &Router, cookie: &str, bases: &str, database: &str) -> (u16, Value) {
    let request = Request::builder().method("POST").uri("/api/v1/mycoblast").header("cookie", cookie).body(Body::from(json!({"bases": bases, "database": database}).to_string())).unwrap();
    let r = app.clone().oneshot(request).await.unwrap();
    let status = r.status().as_u16();
    (status, serde_json::from_slice(&r.into_body().collect().await.unwrap().to_bytes()).unwrap())
}

/// Asks until the search has ended, as the page does.
async fn finished(app: &Router, cookie: &str, bases: &str, database: &str) -> Value {
    for _ in 0..500 {
        let (status, answer) = blast(app, cookie, bases, database).await;
        assert_eq!(status, 200, "{answer}");
        if answer["status"] != "running" {
            return answer;
        }
        tokio::time::sleep(Duration::from_millis(10)).await;
    }
    panic!("the search never ended");
}

fn mycoblast(address: &str, key: &str) -> MycoBlast {
    MycoBlast::new(address, Some(key.into()), Duration::from_millis(5))
}

#[tokio::test(flavor = "multi_thread")]
async fn a_mycoblast_search_runs_only_when_asked_for_and_once() {
    let (address, heard) = pretend_mycomap().await;
    let (app, [ada, ben, _]) = signed_in("blast", mycoblast(&address, "good"));
    let bases = bases(9, 200);
    let request = Request::builder().method("POST").uri("/api/v1/search").header("cookie", &ada).body(Body::from(json!({"sequences": [bases]}).to_string())).unwrap();
    assert_eq!(app.clone().oneshot(request).await.unwrap().status(), 200);
    assert!(heard.lock().unwrap().is_empty(), "a DataMine search sends nothing to MycoBLAST");

    let found = finished(&app, &ada, &bases, "mycomap").await;
    let m = &found["result"]["matches"][0];
    assert_eq!((&m["name"], &m["place"], &m["by"], &m["validation"], &m["adjusted"], &m["identity"]),
        (&json!("Russula mariae"), &json!("Indiana, US"), &json!("Ada Field"), &json!("validated"), &json!(98.75), &json!(98.75)), "{found}");
    assert_eq!(found["result"]["complete"], true);

    let types = finished(&app, &ada, &bases, "types").await;
    assert_eq!((&types["result"]["matches"][0]["name"], &types["result"]["matches"][0]["label"]), (&json!("Russula typica"), &json!("AB123456")));
    assert_eq!(types["result"]["complete"], false, "places could not be read, and the matches still show");

    let before = heard.lock().unwrap().len();
    assert_eq!(finished(&app, &ada, &bases, "mycomap").await, found, "the same search again is answered from memory");
    assert_eq!(heard.lock().unwrap().len(), before);
    finished(&app, &ben, &bases, "mycomap").await;

    let heard = heard.lock().unwrap();
    let submits: Vec<_> = heard.iter().filter(|h| h.contains("/submit")).collect();
    assert_eq!(submits.len(), 2, "a person's sequence is sent once for both databases");
    assert!(submits[0].contains(" for:1 ") && submits[1].contains(" for:2 "), "each search runs under the account of the person who asked: {submits:?}");
    assert!(heard.iter().all(|h| h.contains(" for:nobody ") != (h.contains("/submit") || h.contains("/types"))), "the key and the person go only where they are needed: {heard:?}");
}

#[tokio::test(flavor = "multi_thread")]
async fn a_person_whose_account_is_not_linked_is_told_how_to_link_it() {
    let (address, _) = pretend_mycomap().await;
    let (app, [_, _, cyd]) = signed_in("blast-unlinked", mycoblast(&address, "good"));
    let answer = finished(&app, &cyd, &bases(9, 200), "mycomap").await;
    assert_eq!((&answer["status"], &answer["code"]), (&json!("failed"), &json!("not_linked")));
    assert!(answer["message"].as_str().unwrap().contains("Confirm email"), "{answer}");
}

#[tokio::test(flavor = "multi_thread")]
async fn a_mycoblast_search_that_cannot_run_says_why_and_can_be_tried_again() {
    let (address, heard) = pretend_mycomap().await;
    let bases = bases(9, 200);
    let (app, [ada, _, _]) = signed_in("blast-down", mycoblast(&address, "good"));
    let answer = finished(&app, &ada, &bases, "genbank").await;
    assert!(answer["status"] == "failed" && answer["message"].as_str().unwrap().contains("GenBank"), "{answer}");
    assert_eq!(blast(&app, &ada, &bases, "genbank").await.1["status"], "running", "asking again tries again");

    let (app, [ada, _, _]) = signed_in("blast-key", mycoblast(&address, "bad"));
    let answer = finished(&app, &ada, &bases, "mycomap").await;
    assert!(answer["message"].as_str().unwrap().contains("key"), "{answer}");

    let (app, [ada, _, _]) = signed_in("blast-gone", mycoblast("http://127.0.0.1:1", "good"));
    assert_eq!(finished(&app, &ada, &bases, "unite").await["status"], "failed");
    assert!(heard.lock().unwrap().iter().all(|h| !h.contains("/unite")));
}

#[tokio::test(flavor = "multi_thread")]
async fn mycoblast_needs_a_key_a_person_and_a_fair_request() {
    let (address, heard) = pretend_mycomap().await;
    let good = bases(9, 200);
    let (app, [ada, ben, _]) = signed_in("blast-rules", mycoblast(&address, "bad"));
    assert_eq!(blast(&app, "", &good, "mycomap").await.0, 401);
    for (b, database) in [("ACGT", "mycomap"), (&"ACGT!".repeat(20), "mycomap"), (&good, "nothing"), (&"A".repeat(6000), "types")] {
        assert_eq!(blast(&app, &ada, b, database).await.0, 400);
    }
    assert!(heard.lock().unwrap().is_empty());
    for n in 0..15 {
        assert_eq!(blast(&app, &ada, &bases(100 + n, 60), "mycomap").await.0, 200);
    }
    let (status, answer) = blast(&app, &ada, &bases(200, 60), "mycomap").await;
    assert_eq!((status, &answer["error"]["code"]), (429, &json!("too_many")));
    assert_eq!(blast(&app, &ben, &bases(200, 60), "mycomap").await.0, 200, "each person has their own allowance");

    let (app, [ada, _, _]) = signed_in("blast-off", no_mycoblast());
    let (status, answer) = blast(&app, &ada, &good, "mycomap").await;
    assert_eq!((status, &answer["error"]["code"]), (503, &json!("not_set_up")));
    let (open, _) = Access::from_env(|k| (k == "DATAMINE_ACCESS").then(|| "open".into()));
    let app = site::router(Edition::open(&edition("blast-open")).unwrap(), Services { mycoblast: mycoblast(&address, "good"), ..alone() }, open, Path::new(WEB)).unwrap();
    assert_eq!(blast(&app, "", &good, "mycomap").await.0, 403, "a site open to everyone does not lend its key to everyone");
}

#[tokio::test]
async fn what_mycomap_knows_of_a_species_is_asked_once_and_a_missing_part_hides_nothing_else() {
    let asked = Arc::new(Mutex::new(Vec::new()));
    let log = asked.clone();
    let app = Router::new().fallback(move |request: Request<Body>| {
        let log = log.clone();
        async move {
            let path = request.uri().to_string();
            log.lock().unwrap().push(path.clone());
            let answer = match path.as_str() {
                "/api/species/Russula%20mariae/stats" => json!({"totalObservations": 157, "uniqueStates": 21, "uniqueContributors": 55}),
                "/api/species/Russula%20mariae/lineage" => json!({"lineage": null, "authority": "Peck"}),
                "/api/species/Russula%20mariae/dna-name-check" => json!({"status": "ok", "computedAt": "2026-12-21T06:40:52Z", "result": {"records": 144,
                    "metric1": {"key": "held", "type": null, "held": [{"status": "lectotype", "institution": "NY", "catalog": "1", "filedAs": "x"}], "cannotSeparateFrom": []},
                    "metric2": {"key": "separates", "gap": 16.3, "nearestSpecies": {"name": "Russula sp. 'IN01'", "d": 0.02}, "shares": []}, "leads": {"list": [{"observationId": "5"}]}}}),
                "/api/species-links?name=Russula%20mariae" => json!({"asked": "Russula mariae", "name": "Russula mariae", "url": "https://mycomap.org/species/Russula%20mariae", "records": 157,
                    "atlasUrl": "https://atlas.mycomap.org/taxa/Russula%20mariae", "dataMineUrl": null, "libraryUrl": "javascript:alert(1)"}),
                "/api/species-links?name=Russula%20absens" => return (axum::http::StatusCode::NOT_FOUND, json!({"error": "No such species."}).to_string()),
                "/api/species/Russula%20nova/stats" => json!({"totalObservations": 0, "uniqueStates": 0, "uniqueContributors": 0}),
                "/api/species/Russula%20nova/dna-name-check" => json!({"status": "none", "name": "Russula nova"}),
                _ => return (axum::http::StatusCode::INTERNAL_SERVER_ERROR, "{}".to_owned()),
            };
            (axum::http::StatusCode::OK, answer.to_string())
        }
    });
    let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
    let address = format!("http://{}", listener.local_addr().unwrap());
    tokio::spawn(async move { axum::serve(listener, app).await.unwrap() });
    let (open, _) = Access::from_env(|k| (k == "DATAMINE_ACCESS").then(|| "open".to_owned()));
    let app = site::router(Edition::open(&edition("species")).unwrap(), Services { species: Species::new(&address), ..alone() }, open, Path::new(WEB)).unwrap();

    for _ in 0..2 {
        let (status, found) = json_of(&app, "/api/v1/species/Russula%20mariae").await;
        assert_eq!((status, &found["totals"], &found["author"]), (200, &json!({"records": 157, "states": 21, "contributors": 55}), &json!("Peck")));
        assert_eq!(found["name_check"]["type"]["held"], json!({"status": "lectotype", "institution": "NY", "catalog": "1"}));
        assert_eq!(found["name_check"]["marker"], json!({"verdict": "separates", "gap": 16.3, "nearest": "Russula sp. 'IN01'", "shares_with": null}));
        assert_eq!(found["elsewhere"], json!({"atlas": "https://atlas.mycomap.org/taxa/Russula%20mariae", "library": null}), "only pages of those sites are linked");
        assert!(!found.to_string().contains("observationId"), "only what the page says is passed on");
    }
    assert_eq!(asked.lock().unwrap().len(), 4, "the second look comes from memory");

    let (status, found) = json_of(&app, "/api/v1/species/Russula%20nova").await;
    assert_eq!((status, found), (200, json!({"name": "Russula nova", "totals": null, "author": null, "name_check": null, "elsewhere": null})), "no records and a failed part are left out");
    assert_eq!(json_of(&app, "/api/v1/species/Russula%20absens").await.1["elsewhere"], json!({"atlas": null, "library": null}), "a species that MycoMap.org doesn't have has no links");
    json_of(&app, "/api/v1/species/Russula").await;
    assert!(!asked.lock().unwrap().iter().any(|path| path.ends_with("name=Russula")), "a genus is not asked about");
    assert_eq!(json_of(&app, "/api/v1/species/..%2Fadmin").await.0, 400);
}

#[tokio::test]
async fn an_observation_validated_since_the_edition_was_made_is_known_and_asked_for_once_a_minute() {
    let asked = Arc::new(Mutex::new(Vec::new()));
    let log = asked.clone();
    let mycomap = Router::new().fallback(move |request: Request<Body>| {
        let log = log.clone();
        async move {
            let path = request.uri().to_string();
            log.lock().unwrap().push(path.clone());
            if path.contains("mo:9") {
                return (axum::http::StatusCode::BAD_GATEWAY, "{}".to_owned());
            }
            let read = |id: &str, field: &str, number: u64, own: &str, flags: Value| json!({"id": id, field: number, "validationStatus": own, "validated": false, "scientificName": "Cortinarius sp. 'IN48'",
                "flags": flags, "approvalStatus": "approved", "location": "{\"region\":\"Pennsylvania\",\"county\":\"Westmoreland County\",\"country\":\"US\"}", "latitude": 41.123456, "validatedByName": "Somebody"});
            let sequences = if path.contains("?ids=") { json!([read("7", "inatObservationId", 3, "not_assessed", json!(["low"]))]) }
                else { json!([read("5", "inatObservationId", 1, "verified", json!([])), read("6", "inatObservationId", 1, "not_assessed", json!(["contaminant"]))]) };
            (axum::http::StatusCode::OK, json!({"sequences": sequences}).to_string())
        }
    });
    let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
    let address = format!("http://{}", listener.local_addr().unwrap());
    tokio::spawn(async move { axum::serve(listener, mycomap).await.unwrap() });
    let (open, _) = Access::from_env(|k| (k == "DATAMINE_ACCESS").then(|| "open".to_owned()));
    let app = site::router(Edition::open(&edition("current")).unwrap(), Services { current: Current::new(&address), ..alone() }, open, Path::new(WEB)).unwrap();
    let look = |records: Value| { let app = app.clone(); async move { let (status, _, body) = ask(&app, "POST", "/api/v1/current", &json!({"records": records}).to_string()).await; (status, serde_json::from_str::<Value>(&body).unwrap()) } };

    for _ in 0..2 {
        let (status, now) = look(json!(["inat:1", "inat:2", "MM7"])).await;
        assert_eq!((status, &now["complete"]), (200, &json!(true)));
        assert_eq!(now["found"]["inat:1"], json!([{"record": "MM5", "name": "Cortinarius sp. 'IN48'", "flags": "", "standing": "validated", "place": "Pennsylvania, US", "trashed": false},
            {"record": "MM6", "name": "Cortinarius sp. 'IN48'", "flags": "contaminant", "standing": "", "place": "Pennsylvania, US", "trashed": false}]));
        assert_eq!((&now["found"]["inat:2"], &now["found"]["MM7"][0]["flags"]), (&json!([]), &json!("low")));
        assert!(!now.to_string().contains("41.1") && !now.to_string().contains("Somebody") && !now.to_string().contains("Westmoreland"), "only what the page needs is passed on");
    }
    assert_eq!(asked.lock().unwrap().len(), 2, "one request for observations, one for sequences, and the second look comes from memory");

    let (status, now) = look(json!(["inat:1", "mo:9"])).await;
    assert_eq!((status, &now["complete"], now["found"].as_object().unwrap().len()), (200, &json!(false), 1), "what is known is still given");
    for bad in [json!([]), json!(["inat:1&ids=2"]), json!(["gb:OP743416"]), json!("inat:1"), json!((0..2001).map(|n| format!("inat:{n}")).collect::<Vec<_>>())] {
        assert_eq!(look(bad).await.0, 400);
    }
}

#[tokio::test]
async fn a_sequence_too_far_down_to_be_listed_is_still_counted_once() {
    let s = sequences();
    let app = site("crowded", "open");
    let (status, _, body) = ask(&app, "POST", "/api/v1/search", &json!({"sequences": [s.shared]}).to_string()).await;
    assert_eq!(status, 200);
    let answer: Value = serde_json::from_str(&body).unwrap();
    let piece = answer["results"][0]["pieces"].as_array().unwrap().iter().find(|p| p["region"] == "ITS2").unwrap();
    let nearby: std::collections::HashSet<String> = crowd(&s.shared).into_iter().chain([s.shared.clone(), s.neighbour.clone(), s.far.clone()]).collect();
    assert!(nearby.len() > 1001);
    assert_eq!(piece["total"], nearby.len());
    assert_eq!(piece["matches"].as_array().unwrap().len(), 1000);
    assert!(piece["matches"].as_array().unwrap().iter().all(|m| m["bases"] != s.far));
}

async fn tree_sequences(app: &Router, options: Value) -> (u16, Value) {
    let mut ask = json!({"sequence": format!(">Secret name\n{}", sequences().shared)});
    ask.as_object_mut().unwrap().extend(options.as_object().unwrap().clone());
    let (status, _, body) = ask_json(app, "/api/v1/tree-sequences", &ask).await;
    (status, body)
}

async fn ask_json(app: &Router, path: &str, body: &Value) -> (u16, axum::http::HeaderMap, Value) {
    let (status, headers, text) = ask(app, "POST", path, &body.to_string()).await;
    (status, headers, serde_json::from_str(&text).unwrap_or_else(|_| panic!("{path}: {text}")))
}

/// The sequences picked, as their first ID and what they stand for.
fn picked(found: &Value) -> Vec<(String, String)> {
    found["sequences"].as_array().unwrap().iter().map(|s| (s["parts"][0]["id"].as_str().unwrap()[..12].to_owned(), s["kinds"].as_array().unwrap().iter().map(|k| k.as_str().unwrap()).collect::<Vec<_>>().join("+"))).collect()
}

#[tokio::test]
async fn a_sequence_says_whether_it_could_be_a_chimera_only_when_the_edition_knows() {
    let (folder, s) = (edition("chimeras"), sequences());
    let build = include_str!("../../edition/chimeras.py");
    let file = folder.join("chimeras.sqlite");
    let db = rusqlite::Connection::open(&file).unwrap();
    db.execute_batch(build.split("SCHEMA = \"\"\"").nth(1).unwrap().split("\"\"\"").next().unwrap()).unwrap();
    let (key, shared) = (identify(&s.neighbour)[..16].to_vec(), identify(&s.shared)[..16].to_vec());
    db.execute("insert into chimera values (2, ?, 3, 2, 0, 'SRR0', 2, 12, ?, ?, 100, 60, 95, 110, null)", rusqlite::params![key, shared, vec![7u8; 16]]).unwrap();
    let ask = async |bases: &str| json_of(&site_at(&folder, "open"), &format!("/api/v1/sequences/{}", short(bases))).await.1["checks"]["chimera"].clone();
    let mut said = json!({"result": "suspected", "studies": 3, "explained": 2, "without_parents": 0, "specimens": 0, "run": "SRR0", "reads": 2, "edits": 12, "join": [95, 110], "copy_of": null,
        "parents": [{"id": hex(&shared), "reads": 100, "has_page": true}, {"id": "07".repeat(16), "reads": 60, "has_page": false}]});
    assert_eq!(ask(&s.neighbour).await, said);
    assert_eq!(ask(&s.shared).await, json!({"result": "not flagged"}));
    assert_eq!(ask(&s.partial).await, Value::Null, "only whole sequences in public samples are tested");
    for (without, result) in [(1, "disputed"), (2, "seen without parents")] {
        db.execute("update chimera set without_parents = ?", [without]).unwrap();
        (said["without_parents"], said["result"]) = (without.into(), result.into());
        assert_eq!(ask(&s.neighbour).await, said);
    }
    // On two specimens it is real, however it looks. MM1 and MM3 have the bases of `shared`; the type record from GenBank doesn't count.
    db.execute("update chimera set id = ?, without_parents = 0", [&shared]).unwrap();
    let found = ask(&s.shared).await;
    assert_eq!((&found["result"], &found["specimens"]), (&json!("matches specimens"), &json!(2)));
    // The neighbour is in one sample. Nanopore runs are not tested.
    let samples = rusqlite::Connection::open(folder.join("datamine.sqlite")).unwrap();
    samples.execute("update sample set facts = json_set(facts, '$.instrument', 'MinION') where number = 0", []).unwrap();
    drop(samples);
    assert_eq!(ask(&s.neighbour).await, json!({"result": "not testable"}));
    std::fs::write(&file, "not a database").unwrap();
    assert_eq!(ask(&s.shared).await, Value::Null, "a broken file takes away only its own part");
    assert_eq!(json_of(&site("no-chimeras", "open"), &format!("/api/v1/sequences/{}", short(&s.shared))).await.1["checks"]["chimera"], Value::Null, "an older edition still works");
}

#[tokio::test]
async fn sequences_for_a_tree_can_be_specimens_types_or_public_samples() {
    let app = site("tree-pick", "open");
    let s = sequences();
    let (shared, neighbour) = (short(&s.shared), short(&s.neighbour));
    let (status, all) = tree_sequences(&app, json!({"likely_errors": "show"})).await;
    assert_eq!(status, 200, "{all}");
    assert_eq!(picked(&all), [(shared.clone(), "specimens+types+samples".into()), (neighbour.clone(), "samples".into())]);
    assert_eq!((&all["query"]["label"], &all["regions"]["ITS2"]), (&json!("QUERY"), &json!(2)));
    assert!(!all.to_string().contains("Secret"), "the name given to a sequence is not used");
    let first = &all["sequences"][0];
    assert_eq!((&first["parts"][0]["samples"], &first["parts"][0]["studies"], &first["parts"][0]["negative_controls"], &first["bases"]), (&json!(3), &json!(2), &json!(1), &json!(s.shared)));
    assert!(first["label"].as_str().unwrap().starts_with(&format!("DM{shared} Psathyrella")), "{first}");
    assert!(!all.to_string().contains("Russula"), "a flagged record stays out");

    let (_, some) = tree_sequences(&app, json!({"include": ["samples"], "likely_errors": "show", "state": "indiana"})).await;
    assert_eq!(picked(&some), [(shared.clone(), "samples".into()), (neighbour.clone(), "samples".into())]);
    assert_eq!((&some["sequences"][0]["parts"][0]["samples"], &some["sequences"][0]["specimens"]), (&json!(1), &json!(0)), "only the samples from there count");
    assert_eq!(picked(&tree_sequences(&app, json!({"include": ["samples"], "min_studies": 2})).await.1), [(shared.clone(), "samples".into())]);
    assert_eq!(picked(&tree_sequences(&app, json!({"include": ["types"]})).await.1), [(shared.clone(), "types".into())]);
    assert_eq!(picked(&tree_sequences(&app, json!({"include": ["samples"], "study": "SRP9"})).await.1), []);
    assert_eq!(tree_sequences(&app, json!({"include": ["samples"], "material": "soil"})).await.1["sequences"][0]["parts"][0]["samples"], 2);

    let (status, headers, text) = ask(&app, "POST", "/api/v1/tree-sequences", &json!({"sequence": s.shared, "format": "fasta"}).to_string()).await;
    assert!(status == 200 && headers["content-type"].to_str().unwrap().starts_with("text/plain") && text.starts_with(&format!(">QUERY\n{}\n>DM{shared} ", s.shared)), "{text}");
    for bad in [json!({"include": []}), json!({"include": ["edna"]}), json!({"region": "LSU"}), json!({"limit": 5000}), json!({"difference": 0.2}), json!({"statee": "Ohio"}), json!({"choose": "best"}), json!({"min_studies": "2"}), json!({"format": 1})] {
        assert_eq!(tree_sequences(&app, bad.clone()).await.0, 400, "{bad}");
    }
}

#[tokio::test]
async fn a_likely_machine_error_stays_out_of_a_tree_unless_asked_for() {
    let folder = edition("tree-errors");
    let db = rusqlite::Connection::open(folder.join("datamine.sqlite")).unwrap();
    db.execute_batch("create table if not exists likely_error (region int, number int, copies int, neighbour blob, neighbour_copies int, primary key (region, number)) without rowid").unwrap();
    db.execute("insert into likely_error select region, number, 2, id, 400 from sequence where id = ? and collection = 1", [identify(&sequences().neighbour).to_vec()]).unwrap();
    drop(db);
    let app = site_at(&folder, "open");
    let (_, without) = tree_sequences(&app, json!({})).await;
    assert_eq!((picked(&without).len(), &without["left_out"]["likely_errors"]), (1, &json!(1)));
    assert_eq!(picked(&tree_sequences(&app, json!({"likely_errors": "show"})).await.1).len(), 2);
}

#[tokio::test]
async fn a_tree_of_a_crowded_species_has_a_limit_and_reaches_its_farther_relatives() {
    let app = site("crowded-far", "open");
    let far = short(&sequences().far);
    let (_, spread) = tree_sequences(&app, json!({"limit": 20})).await;
    assert_eq!(spread["sequences"].as_array().unwrap().len(), 20);
    assert!(spread["near"].as_u64().unwrap() > 1000 && spread["left_out"]["over_limit"].as_u64().unwrap() > 900);
    assert!(picked(&spread).iter().any(|p| p.0 == far), "past the 1,000 a search lists, and still in the tree");
    let (_, closest) = tree_sequences(&app, json!({"limit": 20, "choose": "closest", "include": ["samples"]})).await;
    assert!(closest["sequences"].as_array().unwrap().iter().all(|s| s["differences"].as_u64().unwrap() <= 1));
}

#[tokio::test]
async fn a_key_opens_the_data_for_a_server_and_nothing_that_needs_a_person() {
    let hash = hex(&Sha256::digest("a-long-random-key"));
    let (keys, _) = Keys::from_env(|_| Some(format!("dikarya:{hash}")));
    let trees = Trees::new("http://127.0.0.1:1", Some("token".into()), true, Duration::from_millis(1));
    let (app, _) = signed_in_to("api-key", Services { keys, trees, ..alone() });
    let with = |method: &'static str, path: &'static str, key: &'static str, body: String| {
        let app = app.clone();
        async move {
            let request = Request::builder().method(method).uri(path).header("authorization", format!("Bearer {key}")).body(Body::from(body)).unwrap();
            app.oneshot(request).await.unwrap().status().as_u16()
        }
    };
    let ask = json!({"sequence": sequences().shared}).to_string();
    assert_eq!(with("POST", "/api/v1/tree-sequences", "a-long-random-key", ask.clone()).await, 200);
    assert_eq!(with("GET", "/api/v1/releases", "a-long-random-key", String::new()).await, 200);
    assert_eq!(with("POST", "/api/v1/tree-sequences", "another", ask.clone()).await, 401);
    assert_eq!(with("POST", "/api/v1/tree", "a-long-random-key", ask.clone()).await, 403);
    assert_ne!(with("POST", "/api/v1/mycoblast", "a-long-random-key", ask).await, 200);
    assert_eq!(with("GET", "/data/studies.json", "a-long-random-key", String::new()).await, 401);
    assert_ne!(with("GET", "/files/datamine-studies.csv", "a-long-random-key", String::new()).await, 200);
}

/// A small Dikarya: a job is done the second time it is looked at. It fails if its notes say so, and knows one token.
async fn pretend_dikarya() -> (String, Heard) {
    let heard = Heard::default();
    let log = heard.clone();
    let app = Router::new().fallback(move |request: Request<Body>| {
        let log = log.clone();
        async move {
            let (method, path) = (request.method().to_string(), request.uri().to_string());
            let allowed = request.headers().get("authorization").is_some_and(|v| v == "Bearer good");
            let key = request.headers().get("idempotency-key").map_or(String::new(), |v| v.to_str().unwrap().to_owned());
            let body = String::from_utf8(request.into_body().collect().await.unwrap().to_bytes().to_vec()).unwrap();
            let before = {
                let mut log = log.lock().unwrap();
                log.push(format!("{method} {path} {key} {body}"));
                log.iter().filter(|l| l.starts_with(&format!("{method} {path} "))).count() - 1
            };
            let job = |status: &str| json!({"data": {"id": "ab1", "status": status}}).to_string();
            let (status, answer) = match (method.as_str(), path.as_str()) {
                _ if !allowed => (401, "{}".into()),
                ("POST", "/api/v1/jobs") => (202, job("queued")),
                ("GET", "/api/v1/jobs/ab1") => (200, job(if before == 0 { "running" } else { "completed" })),
                ("GET", "/api/v1/jobs/ab1/files/tree.newick") => (200, "(QUERY:0.1,'DM1 x':0.2);\n".into()),
                _ => (404, "{}".into()),
            };
            (axum::http::StatusCode::from_u16(status).unwrap(), answer)
        }
    });
    let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
    let address = format!("http://{}", listener.local_addr().unwrap());
    tokio::spawn(async move { axum::serve(listener, app).await.unwrap() });
    (address, heard)
}

async fn as_person(app: &Router, cookie: &str, method: &str, path: &str, body: impl Into<String>) -> (u16, Value) {
    let request = Request::builder().method(method).uri(path).header("cookie", cookie).body(Body::from(body.into())).unwrap();
    let r = app.clone().oneshot(request).await.unwrap();
    let status = r.status().as_u16();
    (status, serde_json::from_slice(&r.into_body().collect().await.unwrap().to_bytes()).unwrap())
}

async fn tree(app: &Router, cookie: &str, ask: &Value) -> Value {
    let (status, mut answer) = as_person(app, cookie, "POST", "/api/v1/tree", ask.to_string()).await;
    assert_eq!(status, 200, "{answer}");
    for _ in 0..500 {
        if answer["status"] != "running" {
            return answer;
        }
        tokio::time::sleep(Duration::from_millis(5)).await;
        answer = as_person(app, cookie, "GET", &format!("/api/v1/tree/{}", answer["key"].as_str().unwrap()), String::new()).await.1;
    }
    panic!("the tree never ended");
}

fn trees(address: &str, token: &str) -> Services {
    Services { trees: Trees::new(address, Some(token.into()), true, Duration::from_millis(2)), ..alone() }
}

#[tokio::test(flavor = "multi_thread")]
async fn a_tree_is_built_once_and_dikarya_hears_nothing_about_the_person() {
    let (address, heard) = pretend_dikarya().await;
    let ask = json!({"sequence": format!(">Secret name\n{}", sequences().shared), "limit": 10});
    let (app, [ada, ben, _]) = signed_in_to("crowded-tree", trees(&address, "good"));
    assert_eq!(as_person(&app, &ada, "GET", "/api/v1/tree", String::new()).await.1, json!({"ready": true, "every_search": true}));
    let done = tree(&app, &ada, &ask).await;
    assert_eq!((&done["status"], &done["newick"], &done["method"]), (&json!("done"), &json!("(QUERY:0.1,'DM1 x':0.2);"), &json!("fast")), "{done}");
    assert_eq!(done["page"], format!("{address}/job/ab1"));
    assert_eq!(done["about"]["sequences"].as_array().unwrap().len(), 10);
    let before = heard.lock().unwrap().len();
    assert_eq!(tree(&app, &ben, &ask).await, done, "the same tree is not built twice");
    assert_eq!(heard.lock().unwrap().len(), before);
    let full = tree(&app, &ben, &json!({"sequence": sequences().shared, "limit": 10, "method": "full"})).await;
    assert_eq!((&full["status"], &full["method"]), (&json!("done"), &json!("full")));

    let heard = heard.lock().unwrap();
    let sent: Vec<_> = heard.iter().filter(|h| h.starts_with("POST")).collect();
    assert_eq!(sent.len(), 2);
    assert!(sent[0].contains("iqtree_fast") && !sent[1].contains("iqtree_fast") && sent[1].contains("\"bootstrap\":1000"));
    assert!(sent[0].contains("/jobs datamine-") && sent[0].contains(">QUERY\\n") && sent.iter().all(|h| !h.contains("Secret")), "{sent:?}");
}

#[tokio::test(flavor = "multi_thread")]
async fn a_tree_that_cannot_be_built_says_why() {
    let (address, _) = pretend_dikarya().await;
    let ask = json!({"sequence": sequences().shared, "limit": 10});
    let (app, [ada, _, _]) = signed_in_to("crowded-token", trees(&address, "bad"));
    let answer = tree(&app, &ada, &ask).await;
    assert!(answer["status"] == "failed" && answer["message"].as_str().unwrap().contains("token"), "{answer}");
    let (app, [ada, _, _]) = signed_in_to("crowded-gone", trees("http://127.0.0.1:1", "good"));
    assert_eq!(tree(&app, &ada, &ask).await["status"], "failed");
    assert_eq!(as_person(&app, &ada, "GET", "/api/v1/tree/nothing", String::new()).await.0, 404);
    assert_eq!(as_person(&app, &ada, "POST", "/api/v1/tree", json!({"sequence": sequences().shared, "method": "slow"}).to_string()).await.0, 400);
    let (app, [ada, _, _]) = signed_in_to("tree-off", alone());
    assert_eq!(as_person(&app, &ada, "POST", "/api/v1/tree", ask.to_string()).await.1["error"]["code"], "not_set_up");
}

#[tokio::test]
async fn distances_count_every_match_by_how_far_it_is_and_only_records_the_modern_view_shows() {
    let app = site("crowded-distances", "open");
    let s = sequences();
    let (status, _, all) = ask_json(&app, "/api/v1/distances", &json!({"sequence": s.shared, "region": "ITS2"})).await;
    assert_eq!((status, &all["region"], &all["length"]), (200, &json!("ITS2"), &json!(200)));
    let counts: Vec<u64> = all["counts"].as_array().unwrap().iter().map(|n| n.as_u64().unwrap()).collect();
    assert_eq!(counts.len(), 21, "0 to 10% of 200 bases");
    assert_eq!((counts[0], counts[4]), (33, 1), "itself, once though on a specimen and in samples, and 32 where only the lengths of runs differ");
    let near = crowd(&s.shared).into_iter().chain([s.neighbour.clone(), s.shared.clone(), s.far.clone()]).collect::<std::collections::BTreeSet<_>>().len() as u64;
    assert_eq!(counts.iter().sum::<u64>(), near, "all of them, though a search lists 1,000");
    assert_eq!(all["next_cluster"], Value::Null, "one stray is no cluster");
    let (_, _, flagged) = ask_json(&app, "/api/v1/distances", &json!({"sequence": s.partial, "region": "ITS2"})).await;
    assert!(flagged["counts"].as_array().unwrap().iter().all(|n| n == 0), "only a flagged specimen has it: {flagged}");
}

#[tokio::test]
async fn merging_takes_in_every_match_that_close_though_a_search_lists_1000() {
    let app = site("crowded-merged", "open");
    let s = sequences();
    let merged = |identity: f64| { let (app, bases) = (app.clone(), s.shared.clone()); async move { ask_json(&app, "/api/v1/merged", &json!({"sequence": bases, "region": "ITS2", "identity": identity})).await } };
    let (_, _, chart) = ask_json(&app, "/api/v1/distances", &json!({"sequence": s.shared, "region": "ITS2"})).await;
    let bars: Vec<u64> = chart["counts"].as_array().unwrap().iter().map(|n| n.as_u64().unwrap()).collect();
    assert_eq!((&chart["closest"][0], &chart["closest"][4], &chart["closest"][20]), (&json!(100.0), &json!(98.0), &Value::Null));

    let (status, _, all) = merged(97.0).await;
    assert_eq!((status, all["matches"].as_u64().unwrap()), (200, bars.iter().sum::<u64>()), "as many as the chart counts, past 1,000: {}", all["counts"]);
    assert_eq!((all["counts"].as_array().unwrap().len(), &all["identity"]), (5, &json!([98.0, 100.0])));
    let (_, _, exact) = merged(100.0).await;
    assert_eq!((&exact["matches"], &exact["counts"]), (&json!(bars[0]), &json!([bars[0]])));
    // The samples are those that the listed way gives, each once.
    let (_, _, listed) = ask_json(&app, "/api/v1/sequences/finds", &json!({"ITS2": [hex(&identify(&s.shared))], "records": exact["records"].as_array().unwrap().iter().map(|r| &r["id"]).collect::<Vec<_>>()})).await;
    assert_eq!(exact["finds"], listed);
    assert!(exact["records"].as_array().unwrap().iter().any(|r| r["id"] == "MM1"), "{}", exact["records"]);

    let (_, _, held) = ask_json(&app, "/api/v1/merged", &json!({"sequence": s.shared, "region": "ITS2", "identity": 97, "specimens": "only"})).await;
    assert!(held["matches"].as_u64() < all["matches"].as_u64() && held["matches"] != 0, "{}", held["counts"]);
    for body in [json!({"sequence": s.shared, "region": "ITS2"}), json!({"sequence": s.shared, "region": "ITS2", "identity": 40}), json!({"sequence": s.shared, "region": "ITS2", "identity": 99, "specimens": "all"}), json!({"sequence": s.shared, "region": "ITS2", "identity": 99, "limit": 3})] {
        assert_eq!(ask_json(&app, "/api/v1/merged", &body).await.0, 400, "{body}");
    }
    let (_, _, none) = ask_json(&app, "/api/v1/merged", &json!({"sequence": bases(9, 200), "region": "ITS2", "identity": 99})).await;
    assert_eq!((&none["matches"], &none["identity"], &none["counts"]), (&json!(0), &Value::Null, &json!([])));
}

#[tokio::test]
async fn distances_refuse_what_they_cannot_count() {
    let app = site("distances-refused", "open");
    let shared = sequences().shared;
    for body in [json!({"sequence": shared}), json!({"sequence": shared, "region": "LSU"}), json!({"sequence": shared, "region": "both"}), json!({"sequence": shared, "region": "ITS2", "difference": 0.2}),
        json!({"sequence": shared, "region": "ITS2", "likely_errors": "maybe"}), json!({"sequence": shared, "region": "ITS2", "limit": 3}), json!({"sequence": format!(">a\n{shared}\n>b\n{shared}"), "region": "ITS2"}), json!([1])] {
        assert_eq!(ask_json(&app, "/api/v1/distances", &body).await.0, 400, "{body}");
    }
}

#[tokio::test]
async fn the_home_page_gets_no_line_for_each_sample_and_a_genuss_sequences_only_when_asked() {
    let app = with_names("home-files");
    let (status, names) = json_of(&app, "/data/names.json").await;
    assert_eq!((status, &names["genera"]["Psathyrella"]), (200, &json!([{"0": [0, 3, 1, 2], "1": [0, 1]}])));
    assert_eq!(names["names"][1], json!("Psathyrella typica"));
    let (status, found) = json_of(&app, "/data/names/Psathyrella").await;
    assert_eq!((status, found), (200, json!([[short(&sequences().shared), "ITS2"]])));
    assert_eq!(json_of(&app, "/data/names/Nosuch").await.0, 404);

    let folder = edition("home-totals");
    std::fs::write(folder.join("pages/pilot.json"), json!({"runs": 3, "bins": {"ITS2": [[1, 1, 5]]}, "samples": [[1, 2, "Soil", "forest", 0, 9]]}).to_string()).unwrap();
    // Two of its three samples are from the same spot, and one has none.
    let db = rusqlite::Connection::open(folder.join("datamine.sqlite")).unwrap();
    assert_eq!(db.execute("update sample set facts = json_set(facts, '$.map', json('[700,400]')) where number < 2", []).unwrap(), 2);
    drop(db);
    let (_, totals) = json_of(&site_at(&folder, "open"), "/data/pilot.json").await;
    assert_eq!((&totals["runs"], &totals["bins"]["ITS2"], &totals["samples"]), (&json!(3), &json!([[1, 1, 5]]), &Value::Null));
    assert_eq!(totals["checked"], json!({"ITS1": {"samples": 0, "spots": []}, "ITS2": {"samples": 3, "spots": [[700, 400]]}}));
}

#[tokio::test]
async fn a_large_file_is_packed_once_and_a_browser_that_has_it_gets_it_no_more() {
    let app = with_names("packed-files");
    let (status, headers, plain) = ask(&app, "GET", "/data/studies.json", "").await;
    let mark = headers["etag"].to_str().unwrap().to_owned();
    assert_eq!((status, headers.get("content-encoding"), &headers["content-type"]), (200, None, &"application/json".parse::<axum::http::HeaderValue>().unwrap()));
    assert!(serde_json::from_str::<Value>(&plain).unwrap().is_array());
    let with = |name: &'static str, value: String| {
        let request = Request::builder().uri("/data/studies.json").header(name, value).body(Body::empty()).unwrap();
        app.clone().oneshot(request)
    };
    let r = with("accept-encoding", "gzip, br".into()).await.unwrap();
    assert_eq!((r.status().as_u16(), &r.headers()["content-encoding"], r.headers()["etag"].to_str().unwrap()), (200, &"gzip".parse::<axum::http::HeaderValue>().unwrap(), &*mark));
    let (mut text, file) = (String::new(), r.into_body().collect().await.unwrap().to_bytes());
    std::io::Read::read_to_string(&mut flate2::read::GzDecoder::new(&file[..]), &mut text).unwrap();
    assert_eq!(text, plain);
    let r = with("if-none-match", mark).await.unwrap();
    assert_eq!(r.status().as_u16(), 304);
    assert!(r.into_body().collect().await.unwrap().to_bytes().is_empty());
    assert_eq!(with("if-none-match", "W/\"another\"".into()).await.unwrap().status().as_u16(), 200);
    assert_eq!(ask(&app, "GET", "/data/leads.json", "").await.0, 404, "this edition has none");
}

/// The test edition with the files behind the totals and the names.
fn with_names(name: &str) -> Router {
    let folder = edition(name);
    let shared = short(&sequences().shared);
    let names = json!({"names": ["Psathyrella candolleana", "Psathyrella typica"], "places": [["Indiana", "USA"], ["Québec", "Canada"]],
        "genera": {"Psathyrella": [{"0": [0, 3, 1, 2], "1": [0, 1]}, [[shared, "ITS2"]]]}});
    std::fs::write(folder.join("pages/names.json"), names.to_string()).unwrap();
    let facts = json!({"states": [["USA", "Indiana", 40], ["USA", "Ohio", 60]], "regions": {"all": {"samples": 120, "studies": 2}}});
    std::fs::write(folder.join("pages/facts.json"), facts.to_string()).unwrap();
    site_at(&folder, "open")
}

#[tokio::test]
async fn totals_count_the_samples_that_fit_and_say_how_many_the_catalog_has() {
    let app = with_names("totals");
    let (status, all) = json_of(&app, "/api/v1/samples/totals").await;
    assert_eq!((status, &all["samples"], &all["studies"], &all["edition"]), (200, &json!(3), &json!(2), &json!("totals")));
    assert_eq!(all["cataloged"], json!({"samples": 120, "studies": 2}));
    assert_eq!(all["by"]["state"], json!([["Ohio", 2, 2], ["Indiana", 1, 1]]));
    assert_eq!(all["by"]["material"], json!([["soil", 2, 1], [null, 1, 1]]), "a sample that doesn't state its material is still counted");
    assert_eq!(all["by"]["study"], json!([["SRP1", "Soil fungi of Indiana", 2], ["SRP2", "Oak leaves", 1]]));
    let (_, ohio) = json_of(&app, "/api/v1/samples/totals?state=ohio&material=Soil").await;
    assert_eq!((&ohio["samples"], &ohio["cataloged"]), (&json!(1), &Value::Null), "the catalog isn't counted by material");
    let (_, indiana) = json_of(&app, "/api/v1/samples/totals?state=Indiana").await;
    assert_eq!((&indiana["samples"], &indiana["cataloged"]["samples"]), (&json!(1), &json!(40)));
    assert!(!all.to_string().contains("run"), "samples are counted, never runs");
    let (status, no) = json_of(&app, "/api/v1/samples/totals?state=Indianna").await;
    assert!(status == 404 && no["error"]["message"].as_str().unwrap().contains("indianna"), "a misspelled place is not an empty one: {no}");
    assert_eq!(json_of(&app, "/api/v1/samples/totals?sate=Ohio").await.0, 400);
}

#[tokio::test]
async fn a_name_gives_its_specimens_and_where_its_own_sequences_turned_up() {
    let app = with_names("names");
    let (status, genus) = json_of(&app, "/api/v1/names/psathyrella").await;
    assert_eq!((status, &genus["rank"], &genus["names"], &genus["specimens"]), (200, &json!("genus"), &json!(2), &json!(6)));
    let (_, species) = json_of(&app, "/api/v1/names/Psathyrella%20candolleana").await;
    assert_eq!(species["by_place"], json!([["Indiana", "USA", 3], ["Québec", "Canada", 2]]));
    assert_eq!(species["sequences"]["list"], json!([{"id": hex(&identify(&sequences().shared)), "region": "ITS2", "samples": 3, "studies": 2}]));
    assert_eq!((&species["found"]["samples"], &species["found"]["studies"]), (&json!(3), &json!(2)));
    let (_, there) = json_of(&app, "/api/v1/names/Psathyrella%20candolleana?state=indiana").await;
    assert_eq!((&there["specimens"], &there["found"]["samples"], &there["found"]["searched"]["samples"]), (&json!(3), &json!(1), &json!(1)));
    // Whose DNA it is, and whether that name has specimens in the place too.
    assert_eq!(genus["found"]["by_name"], json!([{"names": ["Psathyrella candolleana"], "samples": 3, "studies": 2, "specimens": 5}]), "{genus}");
    assert_eq!(there["found"]["by_name"], json!([{"names": ["Psathyrella candolleana"], "samples": 1, "studies": 1, "specimens": 3}]));
    let (_, ohio) = json_of(&app, "/api/v1/names/Psathyrella?state=Ohio").await;
    assert_eq!(ohio["found"]["by_name"], json!([{"names": ["Psathyrella candolleana"], "samples": 2, "studies": 2, "specimens": 0}]), "found there without a specimen");
    for kind in ["habitats", "hosts"] {
        let counted: i64 = genus["found"][kind].as_array().unwrap().iter().map(|x| x[1].as_i64().unwrap()).sum();
        assert_eq!(counted, 3, "every sample is under one of the {kind}, or under null");
    }
    let (_, other) = json_of(&app, "/api/v1/names/Psathyrella%20typica").await;
    assert_eq!((&other["specimens"], &other["sequences"]["total"]), (&json!(1), &json!(0)));
    for (path, status) in [("Psathyrella%20nosuch", 404), ("Nosuch", 404), ("Psathyrella?state=Nowhere", 404), ("Psathyrella?limit=2", 400)] {
        assert_eq!(json_of(&app, &format!("/api/v1/names/{path}")).await.0, status, "{path}");
    }
    let (_, text) = json_of(&app, "/api/v1/names/Psathyrella").await;
    assert!(!text.to_string().contains("\"map\"") && !text.to_string().contains("latitude"), "places are states, never spots");
}

#[tokio::test]
async fn the_genera_found_most_in_a_place_say_how_much_was_searched_and_what_they_leave_out() {
    let app = with_names("genera");
    let (status, all) = widespread(&app, "/api/v1/genera").await;
    assert_eq!((status, &all["searched"]), (200, &json!({"samples": 3, "studies": 2})), "{all}");
    assert_eq!(all["genera"], json!([{"name": "Psathyrella", "samples": 3, "studies": 2}]));
    assert!(all["note"].as_str().unwrap().contains("not a list of the most common fungi"));
    let (_, ohio) = widespread(&app, "/api/v1/genera?state=ohio").await;
    assert_eq!((&ohio["genera"][0]["samples"], &ohio["searched"]["samples"]), (&json!(2), &json!(2)));
    assert_eq!(widespread(&app, "/api/v1/genera?limit=0").await.1["total"], 1);
    assert_eq!(widespread(&app, "/api/v1/genera?state=Nowhere").await.0, 404);
    assert_eq!(widespread(&app, "/api/v1/genera?genus=Russula").await.0, 400);
}

/// Asks for the widespread sequences, again for as long as the site says it is still working them out.
async fn widespread(app: &Router, path: &str) -> (u16, Value) {
    for _ in 0..1000 {
        let (status, headers, body) = ask(app, "GET", path, "").await;
        let answer: Value = serde_json::from_str(&body).unwrap();
        if status != 503 {
            return (status, answer);
        }
        assert!(answer["error"]["code"] == "starting" && headers.contains_key("retry-after"), "{answer}");
        tokio::time::sleep(Duration::from_millis(5)).await;
    }
    panic!("the list was never ready");
}

#[tokio::test]
async fn a_widespread_sequence_is_listed_only_if_no_named_specimen_is_near() {
    let (_, named) = widespread(&site("widespread", "open"), "/api/v1/widespread").await;
    assert_eq!(named["total"], 0, "{named}");
    let app = with_names("no-named-specimens");
    let (status, found) = widespread(&app, "/api/v1/widespread").await;
    let one = &found["sequences"][0];
    assert_eq!((status, &found["total"], &one["id"], &one["samples"], &one["studies"]), (200, &json!(1), &json!(hex(&identify(&sequences().shared))), &json!(3), &json!(2)), "{found}");
    assert_eq!((&one["negative_controls"], &one["samples_there"]), (&json!(1), &Value::Null));
    let (_, there) = widespread(&app, "/api/v1/widespread?state=Indiana").await;
    assert_eq!((&there["total"], &there["sequences"][0]["samples_there"]), (&json!(1), &json!(1)));
    assert_eq!(widespread(&app, "/api/v1/widespread?region=ITS1").await.1["total"], 0);
    assert_eq!(widespread(&app, "/api/v1/widespread?limit=1000").await.0, 400);
}

#[tokio::test]
async fn the_methods_say_the_totals_of_the_edition() {
    let folder = edition("methods-totals");
    std::fs::write(folder.join("pages/facts.json"), json!({"regions": {"all": {"studies": 1234, "samples": 98765, "reads": 4_300_000_000_i64}}}).to_string()).unwrap();
    std::fs::write(folder.join("pages/pilot.json"), json!({"runs": 87654, "studies": 1200, "negatives": 7, "complete": {"ITS2": 2_500_000}, "bins": {"ITS2": [[1, 1, 9_000_000], [2, 2, 1_000_000]]}, "samples": []}).to_string()).unwrap();
    let app = site_at(&folder, "open");
    let (_, _, page) = ask(&app, "GET", "/methods", "").await;
    for total in ["<b>1,234</b>", "<b>98,765</b>", "<b>4.3 billion</b>", "<b>2.5 million</b>", "87,654 samples", "<b>1</b>MycoMap specimen", "of 10 million in all", "One study, 90.0%"] {
        assert!(page.contains(total), "{total}");
    }
    assert!(!page.contains("{{") && !ask(&app, "GET", "/api/v1/methods", "").await.2.contains("{{"));
    let (status, _, page) = ask(&site("methods-no-totals", "open"), "GET", "/methods", "").await;
    assert!(status == 200 && page.contains("<b>–</b>"), "an edition without totals still has the page");
}

#[tokio::test]
async fn the_methods_can_be_read_as_plain_text() {
    let app = site("methods-text", "open");
    for page in ["", "?page=methods", "?page=search", "?page=chimeras", "?page=downloads"] {
        let (status, headers, text) = ask(&app, "GET", &format!("/api/v1/methods{page}"), "").await;
        assert!(status == 200 && headers["content-type"].to_str().unwrap().starts_with("text/plain") && text.len() > 500, "{page}");
        assert!(!text.contains("</") && !text.contains("<p"), "{page}");
    }
    assert_eq!(json_of(&app, "/api/v1/methods?page=home").await.0, 400);
}

#[tokio::test]
async fn fungais_own_key_reads_the_data() {
    let hash = hex(&Sha256::digest("a-long-random-key"));
    let (app, _) = signed_in_to("fungai-reader", Services { keys: Keys::from_env(|_| Some(format!("fungai:{hash}"))).0, ..alone() });
    let totals = |key: &str| Request::builder().uri("/api/v1/samples/totals").header("authorization", format!("Bearer {key}")).body(Body::empty()).unwrap();
    assert_eq!(app.clone().oneshot(totals("a-long-random-key")).await.unwrap().status(), 200);
    assert_eq!(app.clone().oneshot(totals("another-key")).await.unwrap().status(), 401);
}

// ------------------------------------------------------------ keys, jobs, filters and credits

fn account(name: &str) -> Services {
    let folder = account_folder(name);
    let _ = std::fs::remove_dir_all(&folder);
    drop(Account::open(&folder).unwrap());
    // Keys that people made here, before they moved to mycomap.org.
    let db = rusqlite::Connection::open(folder.join("account.sqlite")).unwrap();
    for (key, person, name) in [("dm_ada", "1", "my script"), ("dm_ada2", "1", "my script"), ("dm_ben", "2", "bens script"), ("dm_gone", "9", "my script")] {
        db.execute("insert into key values (?, ?, ?, ?, 1798070400)", [key, &hex(&Sha256::digest(key)), person, name]).unwrap();
    }
    account_again(name)
}

/// The same folder after a restart.
fn account_again(name: &str) -> Services {
    Services { account: Account::open(&account_folder(name)).unwrap(), ..alone() }
}

fn account_folder(name: &str) -> PathBuf {
    std::env::temp_dir().join(format!("datamine-test-{}-account-{name}", std::process::id()))
}

/// A request of a script: with a key, or with none.
async fn script(app: &Router, key: &str, method: &str, path: &str, body: Value) -> (u16, Value) {
    let mut request = Request::builder().method(method).uri(path).header("x-forwarded-for", "192.0.2.1");
    if !key.is_empty() {
        request = request.header("authorization", format!("Bearer {key}"));
    }
    let r = app.clone().oneshot(request.body(Body::from(if body.is_null() { String::new() } else { body.to_string() })).unwrap()).await.unwrap();
    let status = r.status().as_u16();
    let body = r.into_body().collect().await.unwrap().to_bytes();
    (status, serde_json::from_slice(&body).unwrap_or_else(|_| String::from_utf8_lossy(&body).into_owned().into()))
}

/// Whether a script's key opens the data.
async fn opens(app: &Router, key: &str) -> u16 {
    script(app, key, "GET", "/api/v1/releases", Value::Null).await.0
}

/// What a pretend mycomap.org says of each key, whom it has accounts for, and what it was asked. A status other than 200 is all it answers with.
struct Org {
    status: u16,
    keys: HashMap<String, Value>,
    people: Vec<&'static str>,
    /// A name of a key that it can't read.
    refuses: &'static str,
    heard: Vec<(String, Value)>,
}

type Shared = Arc<Mutex<Org>>;

fn good(person: &str) -> Value {
    json!({"active": true, "service": "datamine", "keyId": "1", "tier": "standard", "userId": person})
}

async fn pretend_org() -> (String, Shared) {
    let org = Arc::new(Mutex::new(Org { status: 200, keys: HashMap::new(), people: vec!["1", "2"], refuses: "", heard: Vec::new() }));
    let shared = org.clone();
    let app = Router::new().fallback(move |request: Request<Body>| {
        let org = shared.clone();
        async move {
            let (path, allowed) = (request.uri().to_string(), request.headers().get("authorization").is_some_and(|v| v == "Bearer secret"));
            let body: Value = serde_json::from_slice(&request.into_body().collect().await.unwrap().to_bytes()).unwrap();
            let mut org = org.lock().unwrap();
            org.heard.push((path.clone(), body.clone()));
            let (status, answer) = match path.as_str() {
                _ if org.status != 200 => (org.status, json!({"error": "no"})),
                _ if !allowed => (401, json!({"error": "unauthorized"})),
                "/api/service-keys/introspect" => (200, org.keys.get(&hex(&Sha256::digest(body["key"].as_str().unwrap()))).cloned().unwrap_or(json!({"active": false, "reason": "unknown"}))),
                "/api/service-keys/carry-over" if body["keys"].as_array().unwrap().iter().any(|k| k["name"] == org.refuses) => (400, json!({"error": "keys[0].name"})),
                "/api/service-keys/carry-over" => {
                    let (mut carried, mut already, mut strangers) = (0, 0, Vec::new());
                    for k in body["keys"].as_array().unwrap() {
                        let (hash, person) = (k["hash"].as_str().unwrap(), k["person"].as_str().unwrap());
                        if !org.people.contains(&person) {
                            strangers.push(person.to_owned());
                        } else if org.keys.contains_key(hash) {
                            already += 1;
                        } else {
                            carried += 1;
                            org.keys.insert(hash.to_owned(), good(person));
                        }
                    }
                    (200, json!({"carried": carried, "already": already, "noAccount": strangers}))
                }
                _ => (404, json!({})),
            };
            (axum::http::StatusCode::from_u16(status).unwrap(), answer.to_string())
        }
    });
    let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
    let address = format!("http://{}", listener.local_addr().unwrap());
    tokio::spawn(async move { axum::serve(listener, app).await.unwrap() });
    (address, org)
}

const MS: fn(u64) -> Duration = Duration::from_millis;

fn members(address: &str, good: u64, without: u64) -> Members {
    Members::new(address, Some("secret".into()), Times { good: MS(good), bad: MS(20), without: MS(without), again: MS(20) })
}

fn asked(org: &Shared, path: &str) -> usize {
    org.lock().unwrap().heard.iter().filter(|(p, _)| p.ends_with(path)).count()
}

/// Waits for something that another thread does.
async fn until(what: &str, done: impl Fn() -> bool) {
    for _ in 0..500 {
        if done() {
            return;
        }
        tokio::time::sleep(MS(10)).await;
    }
    panic!("it never happened: {what}");
}

#[tokio::test]
async fn a_members_key_reads_the_data_and_nothing_that_needs_a_person() {
    let (address, org) = pretend_org().await;
    org.lock().unwrap().keys.insert(hex(&Sha256::digest("dm_new")), good("1"));
    let (app, [ada, ..]) = signed_in_to("member-key", Services { members: members(&address, 60_000, 60_000), ..account("member-key") });
    assert_eq!(opens(&app, "dm_new").await, 200);
    assert_eq!(script(&app, "dm_new", "POST", "/api/v1/tree", Value::Null).await.0, 503);
    assert_eq!(script(&app, "dm_new", "GET", "/data/studies.json", Value::Null).await.0, 401);
    // Its jobs are the person's own, as their account number says.
    let job = script(&app, "dm_new", "POST", "/api/v1/jobs", json!({"kind": "sequences", "region": "ITS2"})).await;
    assert_eq!(job.0, 200, "{}", job.1);
    assert_eq!(as_person(&app, &ada, "GET", "/api/v1/jobs", "").await.1["jobs"][0]["id"], job.1["id"]);
    // Keys are not made here any more.
    for (method, path) in [("GET", "/api/v1/keys"), ("POST", "/api/v1/keys"), ("DELETE", "/api/v1/keys/x")] {
        assert_eq!(as_person(&app, &ada, method, path, r#"{"name": "x"}"#).await.0, 404, "{method} {path}");
    }
    assert!(!org.lock().unwrap().heard.iter().any(|(_, body)| body.to_string().contains("secret")), "the secret goes in the header only");
}

#[tokio::test]
async fn a_key_that_is_not_good_is_refused_with_the_reason() {
    let (address, org) = pretend_org().await;
    let (app, _) = signed_in_to("bad-keys", Services { members: members(&address, 60_000, 60_000), ..alone() });
    for (reason, words) in [("pending", "waiting for approval"), ("disabled", "switched off"), ("revoked", "revoked"), ("account_inactive", "closed"), ("wrong_service", "another MycoMap site"), ("unknown", "not known"), ("new-reason", "not known")] {
        org.lock().unwrap().keys.insert(hex(&Sha256::digest(format!("dm_{reason}"))), json!({"active": false, "reason": reason}));
        let (status, said) = script(&app, &format!("dm_{reason}"), "GET", "/api/v1/releases", Value::Null).await;
        assert!(status == 401 && said["error"]["code"] == "bad_key" && said["error"]["message"].as_str().unwrap().contains(words), "{reason}: {said}");
    }
    // What can't be a member's key is never sent there.
    let before = asked(&org, "introspect");
    for key in ["atlas_x", "x", "dm_\u{7f}", &format!("dm_{}", "x".repeat(100))] {
        if key.bytes().all(|c| c.is_ascii_graphic()) {
            assert_eq!(opens(&app, key).await, 401, "{key}");
        }
    }
    assert_eq!(asked(&org, "introspect"), before);
    // A key that is approved a moment later works soon.
    org.lock().unwrap().keys.insert(hex(&Sha256::digest("dm_pending")), good("2"));
    tokio::time::sleep(MS(30)).await;
    assert_eq!(opens(&app, "dm_pending").await, 200);
}

#[tokio::test]
async fn a_key_that_is_switched_off_stops_when_the_answer_is_old() {
    let (address, org) = pretend_org().await;
    let hash = hex(&Sha256::digest("dm_a"));
    org.lock().unwrap().keys.insert(hash.clone(), good("1"));
    let (app, _) = signed_in_to("key-off", Services { members: members(&address, 400, 60_000), ..alone() });
    let many: Vec<_> = (0..20).map(|_| {
        let app = app.clone();
        tokio::spawn(async move { opens(&app, "dm_a").await })
    }).collect();
    for one in many {
        assert_eq!(one.await.unwrap(), 200);
    }
    assert_eq!(asked(&org, "introspect"), 1, "one question for requests that come together");
    org.lock().unwrap().keys.insert(hash, json!({"active": false, "reason": "revoked"}));
    assert_eq!(opens(&app, "dm_a").await, 200, "the answer is still young");
    tokio::time::sleep(MS(450)).await;
    assert_eq!(opens(&app, "dm_a").await, 401);
}

#[tokio::test]
async fn while_mycomap_cannot_say_a_key_that_was_good_goes_on_for_a_while() {
    let (address, org) = pretend_org().await;
    org.lock().unwrap().keys.insert(hex(&Sha256::digest("dm_a")), good("1"));
    let (app, _) = signed_in_to("org-down", Services { members: members(&address, 1, 700), ..alone() });
    assert_eq!(opens(&app, "dm_a").await, 200);
    // A wrong secret, a rush, a fault and a page of an older program are no verdict on a key.
    for status in [401, 403, 404, 429, 500, 503] {
        org.lock().unwrap().status = status;
        tokio::time::sleep(MS(30)).await;
        assert_eq!((opens(&app, "dm_a").await, opens(&app, &format!("dm_new{status}")).await), (200, 503), "{status}");
    }
    tokio::time::sleep(MS(700)).await;
    assert_eq!(opens(&app, "dm_a").await, 503, "not for ever");
    org.lock().unwrap().status = 200;
    tokio::time::sleep(MS(30)).await;
    assert_eq!(opens(&app, "dm_a").await, 200);
}

#[tokio::test]
async fn made_up_keys_are_asked_about_only_so_often() {
    let (address, org) = pretend_org().await;
    let (app, _) = signed_in_to("made-up", Services { members: members(&address, 60_000, 60_000), ..alone() });
    for i in 0..40 {
        assert_eq!(opens(&app, &format!("dm_{i}")).await, if i < 30 { 401 } else { 429 }, "{i}");
    }
    assert_eq!(asked(&org, "introspect"), 30);
}

#[tokio::test]
async fn keys_that_were_made_here_go_to_mycomap_once_and_are_checked_there() {
    let (address, org) = pretend_org().await;
    org.lock().unwrap().status = 503;
    let services = |members: Members, again: bool| Services { members, ..if again { account_again("carried") } else { account("carried") } };
    let (app, _) = signed_in_to("carried", services(members(&address, 1, 1), false));
    until("it was tried twice", || asked(&org, "carry-over") >= 2).await;
    for key in ["dm_ada", "dm_ada2", "dm_ben", "dm_gone"] {
        assert_eq!(opens(&app, key).await, 200, "{key} works while mycomap.org has not taken it");
    }
    assert_eq!(asked(&org, "introspect"), 0);
    org.lock().unwrap().status = 200;
    until("they were taken", || org.lock().unwrap().keys.len() == 3).await;
    let sent = org.lock().unwrap().heard.iter().rfind(|(p, _)| p.ends_with("carry-over")).unwrap().1["keys"][0].clone();
    assert_eq!(sent, json!({"hash": hex(&Sha256::digest("dm_ada")), "person": "1", "name": "my script", "made": "2026-12-24T00:00:00Z"}));
    // This server writes down that they were taken a moment after mycomap.org has them, and only then asks there.
    for _ in 0..200 {
        assert_eq!(opens(&app, "dm_ada").await, 200, "dm_ada");
        if asked(&org, "introspect") > 0 {
            break;
        }
        tokio::time::sleep(MS(10)).await;
    }
    // Person 9 has no account there. Their key stays here and works.
    for key in ["dm_ada2", "dm_ben", "dm_gone"] {
        assert_eq!(opens(&app, key).await, 200, "{key}");
    }
    let of_gone = || org.lock().unwrap().heard.iter().filter(|(_, b)| b["key"] == "dm_gone").count();
    assert_eq!((asked(&org, "introspect"), of_gone()), (3, 0));

    // Switched off there, it stops here, also after a restart, which sends only the one that was not taken.
    org.lock().unwrap().keys.insert(hex(&Sha256::digest("dm_ada")), json!({"active": false, "reason": "revoked"}));
    tokio::time::sleep(MS(30)).await;
    assert_eq!((opens(&app, "dm_ada").await, opens(&app, "dm_ada2").await), (401, 200));
    let before = asked(&org, "carry-over");
    let (app, _) = signed_in_to("carried-again", services(members(&address, 1, 1), true));
    until("it was sent again", || asked(&org, "carry-over") > before).await;
    assert_eq!(org.lock().unwrap().heard.iter().rfind(|(p, _)| p.ends_with("carry-over")).unwrap().1["keys"].as_array().unwrap().len(), 1);
    assert_eq!((opens(&app, "dm_ada").await, opens(&app, "dm_ben").await, opens(&app, "dm_gone").await), (401, 200, 200));
}

#[tokio::test]
async fn a_key_that_mycomap_cannot_read_does_not_hold_up_the_others() {
    let (address, org) = pretend_org().await;
    org.lock().unwrap().refuses = "bens script";
    let (app, _) = signed_in_to("one-bad", Services { members: members(&address, 60_000, 60_000), ..account("one-bad") });
    until("the others were taken", || org.lock().unwrap().keys.len() == 2).await;
    for key in ["dm_ada", "dm_ada2", "dm_ben"] {
        assert_eq!(opens(&app, key).await, 200, "{key}");
    }
}

#[tokio::test]
async fn one_persons_keys_share_a_limit() {
    let (app, [ada, ..]) = signed_in_to("key-limit", account("key-limit"));
    for i in 0..120 {
        assert_eq!(opens(&app, if i % 2 == 0 { "dm_ada" } else { "dm_ada2" }).await, 200, "{i}");
    }
    assert_eq!(opens(&app, "dm_ada").await, 429);
    assert_eq!(opens(&app, "dm_ben").await, 200);
    assert_eq!(as_person(&app, &ada, "GET", "/api/v1/releases", "").await.0, 200, "the pages still work");
}

#[tokio::test]
async fn once_open_scripts_without_a_key_have_a_lower_limit_and_pages_have_none() {
    let access = Access::from_env(|k| (k == "DATAMINE_ACCESS").then(|| "open".to_owned())).0;
    let app = site::router(Edition::open(&edition("open-limit")).unwrap(), account("open-limit"), access, Path::new(WEB)).unwrap();
    for _ in 0..60 {
        assert_eq!(script(&app, "", "GET", "/api/v1/releases", Value::Null).await.0, 200);
    }
    assert_eq!(script(&app, "", "GET", "/api/v1/releases", Value::Null).await.0, 429);
    let page = Request::builder().uri("/api/v1/releases").header("x-forwarded-for", "192.0.2.1").header("sec-fetch-site", "same-origin").body(Body::empty()).unwrap();
    assert_eq!(app.clone().oneshot(page).await.unwrap().status(), 200);
    assert_eq!(script(&app, "dm_not-a-key", "GET", "/api/v1/releases", Value::Null).await.0, 401, "a wrong key is told, not ignored");
    assert_eq!(ask(&app, "GET", "/downloads", "").await.0, 200);
    let (status, headers, _) = ask(&app, "OPTIONS", "/api/v1/search", "").await;
    assert_eq!((status, headers["access-control-allow-origin"].to_str().unwrap()), (204, "*"));
    assert_eq!(script(&app, "", "POST", "/api/v1/jobs", json!({"kind": "sequences"})).await.0, 429);
    let r = ask(&app, "POST", "/api/v1/jobs", r#"{"kind": "sequences"}"#).await;
    assert_eq!(r.0, 401, "a job needs a key: {}", r.2);
}

async fn narrowed(app: &Router, options: Value) -> (u16, Value) {
    let mut ask = json!({"sequences": sequences().shared, "difference": 0.03});
    ask.as_object_mut().unwrap().extend(options.as_object().unwrap().clone());
    let (status, _, body) = ask_json(app, "/api/v1/search", &ask).await;
    (status, if status == 200 { body["results"][0]["pieces"].as_array().unwrap().iter().find(|p| p["region"] == "ITS2").cloned().unwrap_or(Value::Null) } else { body })
}

/// The matches as (samples, studies, specimens), closest first.
fn counts(piece: &Value) -> Vec<(i64, i64, usize)> {
    piece["matches"].as_array().unwrap().iter().map(|m| (m["samples"].as_i64().unwrap(), m["studies"].as_i64().unwrap(), m["vouchers"].as_array().unwrap().len())).collect()
}

#[tokio::test]
async fn a_search_counts_only_the_samples_that_fit_and_says_how_many_could_have_shown_it() {
    let app = site("narrow", "open");
    let of = async |options: Value| narrowed(&app, options).await.1;
    let all = of(json!({})).await;
    assert_eq!((counts(&all), &all["checked"]), (vec![(3, 2, 3), (1, 1, 0)], &json!({"samples": 3, "studies": 2})));

    let ohio = of(json!({"state": "ohio", "country": "USA"})).await;
    assert_eq!((counts(&ohio), &ohio["checked"]), (vec![(2, 2, 0)], &json!({"samples": 2, "studies": 2})), "the specimens here have no state");
    let soil = of(json!({"material": "soil", "region": "ITS2"})).await;
    assert_eq!((counts(&soil), &soil["checked"]), (vec![(2, 1, 3), (1, 1, 0)], &json!({"samples": 2, "studies": 1})), "what a sample is says nothing about specimens");
    assert_eq!(counts(&of(json!({"study": "SRP2", "min_samples": 1})).await), [(1, 1, 3)]);
    assert_eq!(counts(&of(json!({"min_studies": 2})).await), [(3, 2, 3)]);
    assert_eq!(counts(&of(json!({"min_samples": 9})).await), [(3, 2, 3)], "a sequence that a specimen has stays, with its counts");
    assert_eq!(of(json!({"region": "ITS1"})).await, Value::Null);

    for (options, status) in [(json!({"state": "Ohoi"}), 404), (json!({"material": "sole"}), 404), (json!({"region": "LSU"}), 400), (json!({"sate": "Ohio"}), 400), (json!({"min_samples": "2"}), 400), (json!({"format": "xml"}), 400)] {
        assert_eq!(narrowed(&app, options.clone()).await.0, status, "{options}");
    }
}

#[tokio::test]
async fn a_search_can_be_a_table_or_fasta_and_a_miss_is_a_row_too() {
    let app = site("search-table", "open");
    let s = sequences();
    let body = json!({"sequences": format!(">mine\n{}\n>odd\n{}\n>short\nACGT", s.shared, bases(77, 200)), "format": "tsv"}).to_string();
    let (status, headers, text) = ask(&app, "POST", "/api/v1/search", &body).await;
    assert_eq!((status, headers["content-type"].to_str().unwrap()), (200, "text/tab-separated-values; charset=utf-8"));
    assert_eq!((headers["datamine-edition"].to_str().unwrap(), headers["link"].to_str().unwrap()), ("search-table", "<https://creativecommons.org/licenses/by/4.0/>; rel=\"license\""));
    let rows: Vec<Vec<&str>> = text.lines().map(|l| l.split('\t').collect()).collect();
    assert!(rows.iter().all(|r| r.len() == rows[0].len()), "{text}");
    let column = |name: &str| rows[0].iter().position(|c| *c == name).unwrap();
    let mine: Vec<_> = rows.iter().filter(|r| r[0] == "mine" && !r[column("id")].is_empty()).collect();
    assert_eq!((mine.len(), mine[0][column("samples")], mine[0][column("specimen_names")]), (2, "3", "Psathyrella candolleana; Psathyrella typica"));
    let odd = rows.iter().find(|r| r[0] == "odd" && r[1] == "ITS2").unwrap();
    assert_eq!((odd[column("note")], odd[column("samples_checked")]), ("no match", "3"));
    assert!(rows.iter().any(|r| r[0] == "short" && r[column("note")].starts_with("not searched: ")));
    let fasta = ask(&app, "POST", "/api/v1/search", &body.replace("tsv", "fasta")).await.2;
    assert_eq!((fasta.matches('>').count(), fasta.lines().nth(1).unwrap()), (2, s.shared.as_str()));
}

#[tokio::test]
async fn credits_name_the_studies_and_papers_behind_an_answer() {
    let app = site("credits", "open");
    let s = sequences();
    let studies = async |path: &str| json_of(&app, &format!("/api/v1/credits?{path}")).await.1["studies"].as_array().unwrap().iter().map(|s| s["study"].as_str().unwrap().to_owned()).collect::<Vec<_>>();
    assert_eq!(studies(&format!("sequence={}", short(&s.shared))).await, ["SRP1", "SRP2"]);
    assert_eq!(studies(&format!("sequence={}", short(&s.neighbour))).await, ["SRP1"]);
    assert_eq!(studies("state=Indiana").await, ["SRP1"]);
    let (_, _, found) = ask_json(&app, "/api/v1/credits", &json!({"ITS2": [hex(&identify(&s.neighbour))]})).await;
    assert_eq!((&found["total"], &found["studies"][0]["papers"][0]["doi"]), (&json!(1), &json!("10.1/held")));
    let table = ask(&app, "GET", "/api/v1/credits?country=USA&format=tsv", "").await.2;
    assert_eq!(table.lines().count(), 4, "a row for each paper, and one for a study without any: {table}");
    let bib = ask(&app, "GET", "/api/v1/credits?country=USA&format=bibtex", "").await.2;
    assert_eq!((bib.matches("@misc{").count(), bib.matches("@article{").count(), bib.matches('{').count()), (3, 2, bib.matches('}').count()), "{bib}");
    for bad in ["", "?sequence=a11a9e76e9fd&state=Ohio", "?state=Ohio&format=ris"] {
        assert_eq!(json_of(&app, &format!("/api/v1/credits{bad}")).await.0, 400, "{bad}");
    }
}

#[tokio::test]
async fn a_release_lists_its_files_with_checksums_and_a_key_can_download_them() {
    let (app, _) = signed_in_to("release-files", account("release-files"));
    let key = "dm_ada".to_owned();
    let release = script(&app, &key, "GET", "/api/v1/releases", Value::Null).await.1;
    let file = &release["files"][0];
    assert_eq!((&file["name"], &file["url"], release["files"].as_array().unwrap().len()), (&json!("datamine-studies.csv"), &json!("/api/v1/files/datamine-studies.csv"), 1));
    let text = script(&app, &key, "GET", file["url"].as_str().unwrap(), Value::Null).await;
    assert_eq!((text.0, hex(&Sha256::digest(text.1.as_str().unwrap()))), (200, file["sha256"].as_str().unwrap().to_owned()));
    for outside in ["/api/v1/files/../manifest.json", "/api/v1/files/%2e%2e/manifest.json"] {
        assert_eq!(script(&app, &key, "GET", outside, Value::Null).await.0, 404, "{outside}");
    }
}

async fn finished_job(app: &Router, key: &str, body: Value) -> Value {
    let (status, mut job) = script(app, key, "POST", "/api/v1/jobs", body).await;
    assert_eq!(status, 200, "{job}");
    // A key may ask 120 times in a minute, so a slow computer has 6 seconds.
    for _ in 0..110 {
        if !["waiting", "running"].contains(&job["state"].as_str().unwrap()) {
            return job;
        }
        tokio::time::sleep(Duration::from_millis(50)).await;
        job = script(app, key, "GET", &format!("/api/v1/jobs/{}", job["id"].as_str().unwrap()), Value::Null).await.1;
    }
    panic!("the job never ended: {job}");
}

async fn results(app: &Router, key: &str, job: &Value) -> String {
    let request = Request::builder().uri(job["results"].as_str().unwrap()).header("authorization", format!("Bearer {key}")).header("accept-encoding", "gzip").body(Body::empty()).unwrap();
    let r = app.clone().oneshot(request).await.unwrap();
    assert_eq!((r.status().as_u16(), r.headers().get("content-encoding")), (200, None), "it is compressed once");
    assert!(r.headers()["content-disposition"].to_str().unwrap().contains(".gz\""));
    let body = r.into_body().collect().await.unwrap().to_bytes();
    let mut text = String::new();
    std::io::Read::read_to_string(&mut flate2::read::GzDecoder::new(&body[..]), &mut text).unwrap();
    text
}

#[tokio::test(flavor = "multi_thread")]
async fn a_job_lists_every_sequence_that_fits() {
    let (app, [ada, ..]) = signed_in_to("crowded-jobs", account("jobs"));
    let (key, other) = ("dm_ada".to_owned(), "dm_ben".to_owned());
    let s = sequences();
    let job = finished_job(&app, &key, json!({"kind": "sequences", "state": "Ohio"})).await;
    assert_eq!((&job["state"], &job["rows"], &job["edition"], &job["request"]["state"]), (&json!("done"), &json!(1), &json!("crowded-jobs"), &json!("Ohio")), "{job}");
    let table = results(&app, &key, &job).await;
    let rows: Vec<Vec<&str>> = table.lines().map(|l| l.split('\t').collect()).collect();
    let row: std::collections::HashMap<&str, &str> = rows[0].iter().copied().zip(rows[1].iter().copied()).collect();
    assert_eq!((row["id"], row["samples_here"], row["studies_here"], row["reads_here"], row["samples"], row["bases"]), (hex(&identify(&s.shared)).as_str(), "2", "2", "200", "3", s.shared.as_str()));
    let credits = script(&app, &key, "GET", job["credits"].as_str().unwrap(), Value::Null).await.1;
    assert_eq!(credits["total"], 2);

    // One study, from its own table, and the whole edition, from the totals.
    let study = finished_job(&app, &key, json!({"kind": "sequences", "study": "SRP1", "format": "fasta"})).await;
    let fasta = results(&app, &key, &study).await;
    assert!(fasta.contains(&s.shared) && fasta.contains(&s.neighbour) && fasta.matches('>').count() == 2, "{fasta}");
    let everything = finished_job(&app, &key, json!({"kind": "sequences"})).await;
    assert!(everything["rows"].as_i64().unwrap() > 1000, "{everything}");
    let few = finished_job(&app, &key, json!({"kind": "sequences", "study": "SRP1", "min_studies": 5})).await;
    assert_eq!((&few["state"], &few["rows"]), (&json!("done"), &json!(0)));

    // Only whose it is sees it, with any of their keys or signed in.
    let address = format!("/api/v1/jobs/{}", job["id"].as_str().unwrap());
    for path in [address.clone(), format!("{address}/results"), format!("{address}/credits")] {
        assert_eq!(script(&app, &other, "GET", &path, Value::Null).await.0, 404, "{path}");
    }
    assert_eq!(script(&app, &other, "DELETE", &address, Value::Null).await.0, 404);
    assert_eq!(as_person(&app, &ada, "GET", "/api/v1/jobs", "").await.1["jobs"].as_array().unwrap().len(), 4);
    assert_eq!(as_person(&app, &ada, "DELETE", &address, "").await.0, 200);
    assert_eq!(script(&app, &key, "GET", &format!("{address}/results"), Value::Null).await.0, 404);

    // A mistake is told at once and is no job; five are a day's worth, removed ones too.
    for (wrong, status) in [(json!({}), 400), (json!({"kind": "sequences", "sequences": "ACGT"}), 400), (json!({"kind": "search"}), 400), (json!({"kind": "sequences", "state": "Ohoi"}), 404), (json!({"kind": "sequences", "format": "json"}), 400)] {
        assert_eq!(script(&app, &key, "POST", "/api/v1/jobs", wrong.clone()).await.0, status, "{wrong}");
    }
    finished_job(&app, &key, json!({"kind": "sequences", "state": "Indiana"})).await;
    assert_eq!(script(&app, &key, "POST", "/api/v1/jobs", json!({"kind": "sequences"})).await.0, 429);
}

#[tokio::test(flavor = "multi_thread")]
async fn likely_errors_stay_out_of_a_search_and_a_job_when_asked() {
    let folder = edition("errors-hidden");
    let db = rusqlite::Connection::open(folder.join("datamine.sqlite")).unwrap();
    db.execute_batch("create table if not exists likely_error (region int, number int, copies int, neighbour blob, neighbour_copies int, primary key (region, number)) without rowid").unwrap();
    db.execute("insert into likely_error select region, number, 2, id, 400 from sequence where id = ? and collection = 1", [identify(&sequences().neighbour).to_vec()]).unwrap();
    drop(db);
    let keys = Keys::from_env(|k| (k == "DATAMINE_API_KEYS").then(|| format!("server:{}", hex(&Sha256::digest("a-key"))))).0;
    let access = Access::from_env(|k| (k == "DATAMINE_ACCESS").then(|| "open".to_owned())).0;
    let app = site::router(Edition::open(&folder).unwrap(), Services { keys, ..account("errors-hidden") }, access, Path::new(WEB)).unwrap();
    assert_eq!(counts(&narrowed(&app, json!({"likely_errors": "hide"})).await.1), [(3, 2, 3)]);
    let chart = async |errors: &str| {
        let (_, _, a) = ask_json(&app, "/api/v1/distances", &json!({"sequence": sequences().shared, "region": "ITS2", "likely_errors": errors})).await;
        a["counts"].as_array().unwrap().iter().map(|n| n.as_u64().unwrap()).sum::<u64>()
    };
    assert_eq!(chart("show").await, chart("hide").await + 1, "and out of the distance chart");
    for (narrow, shown, hidden) in [(json!({}), 2, 1), (json!({"state": "Indiana"}), 2, 1), (json!({"study": "SRP1"}), 2, 1)] {
        for (errors, rows) in [("show", shown), ("hide", hidden)] {
            let mut body = json!({"kind": "sequences", "likely_errors": errors});
            body.as_object_mut().unwrap().extend(narrow.as_object().unwrap().clone());
            if narrow == json!({"study": "SRP1"}) && errors == "hide" {
                assert_eq!(script(&app, "a-key", "POST", "/api/v1/jobs", body).await.0, 429, "the sixth of the day");
                continue;
            }
            assert_eq!(finished_job(&app, "a-key", body.clone()).await["rows"], rows, "{body}");
        }
    }
}

#[tokio::test(flavor = "multi_thread")]
async fn a_job_searches_more_sequences_than_one_request_does() {
    let (app, _) = signed_in_to("search-job", account("search-job"));
    let key = "dm_ada".to_owned();
    let s = sequences();
    let many: String = (0..150).map(|i| format!(">q{i}\n{}\n", if i == 149 { s.shared.clone() } else { bases(1000 + i, 200) })).collect();
    assert_eq!(script(&app, &key, "POST", "/api/v1/search", json!({"sequences": many})).await.0, 400);
    let job = finished_job(&app, &key, json!({"kind": "search", "sequences": many, "region": "ITS2", "min_studies": 2})).await;
    assert_eq!(job["state"], "done", "{job}");
    assert!(job["request"]["sequences"].is_null(), "what was pasted is not sent back");
    let table = results(&app, &key, &job).await;
    let others: Vec<&str> = table.lines().skip(1).filter(|l| !l.contains("no match")).collect();
    assert_eq!((table.lines().count(), others.len()), (151, 1), "{others:#?}");
    assert!(others[0].starts_with("q149\t") && others[0].contains(&s.shared), "{others:?}");
    assert_eq!(script(&app, &key, "GET", job["credits"].as_str().unwrap(), Value::Null).await.1["total"], 2);
}

#[tokio::test]
async fn without_a_folder_for_them_jobs_are_off_and_the_rest_works() {
    let (app, [ada, ..]) = signed_in_to("no-account", alone());
    for method in ["POST", "GET"] {
        assert_eq!(as_person(&app, &ada, method, "/api/v1/jobs", r#"{"kind": "sequences", "region": "ITS2"}"#).await.0, 503, "{method}");
    }
    assert_eq!(as_person(&app, &ada, "GET", "/api/v1/releases", "").await.0, 200);
}

/// The addresses that are for the site's own pages or for MycoMap.org alone, and may change with them.
const PAGES_OWN: [&str; 20] = ["/species/dna", "/runs/reports", "/runs/{id}/report", "/runs/{id}/report.html", "/runs/{id}/finds.csv", "/neon", "/saved-results", "/saved-results/{id}", "/feedback", "/tree", "/tree/{key}", "/searches", "/searches/{id}", "/searches/{id}/versions", "/searches/{id}/versions/{number}/{place}", "/mycoblast", "/sequences/{id}/samples/columns", "/sequences/{id}/samples/rows", "/sequences/{id}/samples/saying", "/checked"];

#[tokio::test]
async fn the_description_of_the_api_and_the_page_name_every_address() {
    let app = site("described", "open");
    let (_, about) = json_of(&app, "/api/v1/openapi.json").await;
    let page = ask(&app, "GET", "/downloads", "").await.2;
    let program = include_str!("../src/site.rs");
    let v1 = &program[program.find("let v1 = Router::new()").unwrap()..program.find("let page = |name").unwrap()];
    for path in v1.split(".route(\"").skip(1).map(|r| r.split('"').next().unwrap()) {
        if PAGES_OWN.contains(&path) || ["/species/{name}", "/current"].contains(&path) {
            assert!(about["paths"][path].is_null(), "{path} is not promised to anyone");
            continue;
        }
        assert!(about["paths"][path].is_object(), "openapi.json does not have {path}");
        let bare = path.split('{').next().unwrap();
        assert!(page.contains(&format!("/api/v1{bare}")), "the page does not name {path}");
    }
    // Every reference in it leads somewhere.
    for part in about.to_string().split("\"#/").skip(1).map(|r| r.split('"').next().unwrap()) {
        assert!(about.pointer(&format!("/{part}")).is_some(), "{part}");
    }
}

/// A mail server that says yes to everything, or no to every message. Answers with its address and the messages it got.
fn mail_server(takes: bool) -> (String, Arc<Mutex<Vec<String>>>) {
    use std::io::{BufRead, BufReader, Write};
    let listener = std::net::TcpListener::bind("127.0.0.1:0").unwrap();
    let (address, got) = (format!("smtp://{}", listener.local_addr().unwrap()), Arc::new(Mutex::new(Vec::new())));
    let messages = got.clone();
    std::thread::spawn(move || {
        for stream in listener.incoming() {
            let mut stream = stream.unwrap();
            stream.write_all(b"220 test\r\n").unwrap();
            let mut lines = BufReader::new(stream.try_clone().unwrap()).lines();
            while let Some(Ok(line)) = lines.next() {
                let answer = match line.split(' ').next().unwrap() {
                    "EHLO" => "250-test\r\n250 AUTH PLAIN\r\n",
                    "AUTH" => "235 ok\r\n",
                    "DATA" if !takes => "451 not now\r\n",
                    "DATA" => {
                        stream.write_all(b"354 go on\r\n").unwrap();
                        let text: Vec<String> = lines.by_ref().map(|l| l.unwrap()).take_while(|l| l != ".").collect();
                        messages.lock().unwrap().push(text.join("\n"));
                        "250 ok\r\n"
                    }
                    "QUIT" => "221 bye\r\n",
                    _ => "250 ok\r\n",
                };
                if stream.write_all(answer.as_bytes()).is_err() {
                    break;
                }
            }
        }
    });
    (address, got)
}

/// Feedback kept in a new file of this name, and emailed through `server` if there is one.
fn feedback(name: &str, server: Option<&str>) -> (PathBuf, Feedback) {
    let file = std::env::temp_dir().join(format!("datamine-feedback-{}-{name}.sqlite", std::process::id()));
    let _ = std::fs::remove_file(&file);
    let opened = feedback_at(&file, server);
    (file, opened)
}

fn feedback_at(file: &Path, server: Option<&str>) -> Feedback {
    let (feedback, alerts) = Feedback::from_env(|k| match k {
        "DATAMINE_FEEDBACK" => Some(file.to_str().unwrap().into()),
        "DATAMINE_MAIL_SERVER" => server.map(Into::into),
        "DATAMINE_MAIL_USER" => server.map(|_| "sender@example.org".into()),
        "DATAMINE_MAIL_PASSWORD" => server.map(|_| "abcd efgh".into()),
        _ => None,
    });
    assert!(alerts.is_empty(), "{alerts:?}");
    feedback
}

fn count(file: &Path, which: &str) -> i64 {
    rusqlite::Connection::open(file).unwrap().query_row(&format!("select count(*) from message where {which}"), [], |r| r.get(0)).unwrap()
}

async fn send(app: &Router, from: &str, site: &str, body: Value) -> (u16, Value) {
    let request = Request::builder().method("POST").uri("/api/v1/feedback").header("x-forwarded-for", from).header("sec-fetch-site", site).body(Body::from(body.to_string())).unwrap();
    let r = app.clone().oneshot(request).await.unwrap();
    let status = r.status().as_u16();
    (status, serde_json::from_slice(&r.into_body().collect().await.unwrap().to_bytes()).unwrap())
}

#[tokio::test]
async fn feedback_needs_no_account_is_saved_and_is_emailed() {
    let (address, got) = mail_server(true);
    let (file, feedback) = feedback("emailed", Some(&address));
    let (app, _) = signed_in_to("feedback", Services { feedback, ..alone() });
    let message = json!({"kind": "problem", "message": "The map is empty.\n.\nBcc: x@example.org", "email": "ada@example.org", "page": "/places#in=Ohio"});
    assert_eq!(send(&app, "1.1.1.1", "same-origin", message.clone()).await, (200, json!({"saved": true})), "also without signing in to the preview");
    assert_eq!(send(&app, "1.1.1.1", "same-origin", message).await.0, 200, "sent again after a lost answer");
    for _ in 0..200 {
        if count(&file, "emailed is not null") == 1 { break; }
        tokio::time::sleep(Duration::from_millis(20)).await;
    }
    assert_eq!((count(&file, "true"), count(&file, "emailed is not null")), (1, 1));
    let got = got.lock().unwrap();
    assert_eq!(got.len(), 1);
    let (head, text) = got[0].split_once("\n\n").unwrap();
    assert!(head.contains("To: info@mycomap.org") && head.contains("Reply-To: ada@example.org") && head.contains("feedback 1: Problem") && !head.contains("Bcc"), "{head}");
    assert!(text.contains("The map is empty.") && text.contains("https://datamine.mycomap.org/places#in"), "{text}");
}

#[tokio::test]
async fn what_the_site_notices_itself_is_emailed_once_in_some_days() {
    const DAY: i64 = 24 * 60 * 60;
    let (address, got) = mail_server(true);
    let (_, feedback) = feedback("noticed", Some(&address));
    for (text, day) in [("no new names", 0), ("no new names\n", 2), ("something else", 2), ("no new names", 4)] {
        feedback.tell(text, "/uploads", "e", 1000 + day * DAY);
        feedback.send_waiting(|| 1000 + day * DAY);
    }
    let got = got.lock().unwrap();
    assert_eq!(got.iter().map(|m| m.contains("something else")).collect::<Vec<_>>(), [false, true, false]);
}

#[tokio::test]
async fn feedback_waits_while_email_does_not_work() {
    let (address, _) = mail_server(false);
    let (file, broken) = feedback("waits", Some(&address));
    for message in ["one", "two"] {
        broken.save("a", json!({"kind": "idea", "message": message}).to_string().as_bytes(), "e", 1000).unwrap();
    }
    broken.send_waiting(|| 1000);
    assert_eq!((count(&file, "emailed is null"), count(&file, "tries = 1")), (2, 1), "it stops at the first that fails");
    drop(broken);
    // Without a mailbox they wait as well.
    let kept = feedback_at(&file, None);
    assert!(!kept.emails());
    kept.save("a", br#"{"kind":"idea","message":"three"}"#, "e", 1000).unwrap();
    let (address, got) = mail_server(true);
    feedback_at(&file, Some(&address)).send_waiting(|| 1000);
    assert_eq!((count(&file, "emailed is null"), got.lock().unwrap().len()), (0, 3));
}

#[tokio::test]
async fn feedback_is_limited_and_checked() {
    let (address, got) = mail_server(true);
    let (file, feedback) = feedback("limited", None);
    let access = Access::from_env(|k| (k == "DATAMINE_ACCESS").then(|| "open".to_owned())).0;
    let app = site::router(Edition::open(&edition("feedback-limited")).unwrap(), Services { feedback, ..alone() }, access, Path::new(WEB)).unwrap();
    let say = |message: &str| json!({"kind": "idea", "message": message});
    assert_eq!(send(&app, "1.1.1.1", "cross-site", say("x")).await.0, 403);
    for wrong in [say("  "), say(&"x".repeat(4001)), json!({"kind": "other", "message": "x"}), json!({"kind": "idea", "message": "x", "email": "a@b"}), json!({"kind": "idea", "message": "x", "email": "a@b.org\r\nBcc: c@d.org"}), json!("x")] {
        assert_eq!(send(&app, "1.1.1.1", "same-origin", wrong.clone()).await.0, 400, "{wrong}");
    }
    assert_eq!(count(&file, "true"), 0);
    assert_eq!(send(&app, "1.1.1.1", "same-origin", json!({"kind": "idea", "message": "odd page", "page": "https://example.org"})).await.0, 200);
    assert_eq!(count(&file, "page is null"), 1);
    assert_eq!(send(&app, "1.1.1.1", "same-origin", json!({"kind": "idea", "message": "buy", "website": "https://example.org"})).await.0, 200, "a program is not told");
    for n in 0..8 {
        assert_eq!(send(&app, "1.1.1.1", "same-origin", say(&n.to_string())).await.0, 200);
    }
    assert_eq!(send(&app, "1.1.1.1", "same-origin", say("one too many")).await.0, 429);
    assert_eq!(send(&app, "2.2.2.2", "same-origin", say("from elsewhere")).await.0, 200);

    let all = feedback_at(&file, Some(&address));
    for n in 0..290 {
        all.save(&format!("n{n}"), say(&format!("m{n}")).to_string().as_bytes(), "e", now()).unwrap();
    }
    assert_eq!(count(&file, "spam = 0"), 300);
    assert_eq!(all.save("z", say("z").to_string().as_bytes(), "e", now()).unwrap_err().0, 429, "a day has a limit for everyone together");
    all.send_waiting(now);
    assert_eq!((got.lock().unwrap().len(), count(&file, "emailed is not null and spam = 0")), (50, 50), "the rest go the next day");
    all.send_waiting(|| now() + 25 * 60 * 60);
    assert_eq!((got.lock().unwrap().len(), count(&file, "emailed is not null and spam = 1")), (100, 0));
}

#[test]
fn a_mailbox_is_complete_and_encrypted_or_not_used() {
    let of = |server: &'static str, user: &'static str, password: &'static str| Feedback::from_env(move |k| match k {
        "DATAMINE_MAIL_SERVER" => Some(server.into()),
        "DATAMINE_MAIL_USER" => Some(user.into()),
        "DATAMINE_MAIL_PASSWORD" => Some(password.into()),
        _ => None,
    }).1;
    assert!(of("", "", "").is_empty() && of("", "a@example.org", "secret").is_empty());
    for (server, user, password) in [("smtp://example.org", "a@example.org", "secret"), ("", "a@example.org", ""), ("", "nobody", "secret")] {
        let alerts = of(server, user, password);
        assert!(alerts.len() == 1 && !alerts[0].contains("secret"), "{alerts:?}");
    }
}

/// Whether an answer is a page or data, and not the way to the sign-in.
fn opened(status: u16, headers: &axum::http::HeaderMap) -> bool {
    status != 401 && !headers.get("location").is_some_and(|to| to.to_str().unwrap().starts_with("/signin"))
}

#[tokio::test]
async fn while_people_may_browse_this_opens_without_signing_in_and_nothing_else() {
    let (app, people) = signed_in_at("browse", "browse", alone());
    // Every address the program has. One that is new must be added here, or stay closed.
    let program = include_str!("../src/site.rs");
    let (from, to) = (program.find("let v1 = Router::new()").unwrap(), program.find("let page = |name").unwrap());
    let end = to + program[to..].find(".with_state(site)").unwrap();
    let routes = |text: &str, before: &str| -> Vec<String> {
        [".route(", ".nest_service("].iter().flat_map(|call| text.split(call).skip(1)).map(|r| if r.starts_with("EMBED") { "/embed/search".into() } else { format!("{before}{}", r.split('"').nth(1).unwrap()) }).collect()
    };
    let all = [routes(&program[from..to], "/api/v1"), routes(&program[to..end], ""), vec!["/no-such-page".into(), "/api/v1/no-such-address".into(), "/api/no".into()]].concat();
    assert!(all.len() > 65 && all.iter().any(|r| r == "/api/v1/files") && all.iter().any(|r| r == "/files"), "{all:?}");
    let id = short(&sequences().shared);
    let mut open = std::collections::BTreeSet::new();
    for route in &all {
        let path = match route.as_str() {
            "/files" | "/api/v1/files" => format!("{route}/datamine-studies.csv"),
            "/data" => "/data/studies.json".into(),
            "/assets/{*path}" => "/assets/base.css".into(),
            r => r.replace("/sequences/{id}", &format!("/sequences/{id}")).replace("/studies/{id}", "/studies/SRP1").replace("/vouchers/{id}", "/vouchers/MM1").replace("{genus}", "Psathyrella").replace(['{', '}'], ""),
        };
        for method in ["GET", "HEAD", "POST", "DELETE"] {
            let (status, headers, _) = ask(&app, method, &path, "{}").await;
            if opened(status, &headers) && status != 405 {
                open.insert(format!("{method} {route}"));
            }
            // With a session nothing is sent to the sign-in.
            if method == "GET" && !path.starts_with("/auth/") {
                let (status, headers, _) = ask_as(&app, &people[0], "GET", &path, "").await;
                assert!(opened(status, &headers), "{path} is closed to someone who signed in");
            }
        }
    }
    let gets = ["/", "/places", "/studies", "/studies/{id}", "/neon", "/results", "/results/above-and-below-ground", "/downloads", "/methods", "/methods/chimeras", "/methods/search", "/methods/reading-a-search", "/sequences/{id}", "/cited/{id}", "/no-such-page",
        "/signin", "/embed/search", "/robots.txt", "/healthz", "/auth/me", "/auth/dev-bridge/start", "/auth/dev-bridge/callback", "/assets/{*path}", "/data", "/data/names.json", "/data/pilot.json", "/data/leads.json", "/data/places.json", "/data/studies.json", "/data/place-genera.json", "/data/groups.json", "/data/library-studies.json", "/data/names/{genus}",
        "/api/v1/sequences/{id}", "/api/v1/sequences/{id}/samples", "/api/v1/sequences/{id}/samples/columns", "/api/v1/sequences/{id}/samples/saying", "/api/v1/checked", "/api/v1/vouchers/{id}/matches", "/api/v1/vouchers/{id}/reads",
        "/api/v1/studies", "/api/v1/studies/{id}", "/api/v1/studies/{id}/sequences", "/api/v1/studies/{id}/names", "/api/v1/neon", "/api/v1/releases", "/api/v1/openapi.json", "/api/v1/saved-results/{id}"];
    let mut expected: std::collections::BTreeSet<String> = gets.iter().flat_map(|g| [format!("GET {g}"), format!("HEAD {g}")]).collect();
    expected.extend(["POST /auth/logout", "POST /api/v1/feedback", "POST /api/v1/sequences/{id}/samples/rows"].map(String::from));
    assert_eq!(open, expected, "only open: {:?}, only expected: {:?}", open.difference(&expected).collect::<Vec<_>>(), expected.difference(&open).collect::<Vec<_>>());

    for odd in ["//api/v1/search", "/API/v1/samples", "/%66iles/datamine-studies.csv", "/data/../files/datamine-studies.csv", "/data/%2e%2e/downloads/datamine-studies.csv", "/data/..%2fdownloads/datamine-studies.csv", "//files/datamine-studies.csv", "/files//datamine-studies.csv"] {
        let (status, headers, body) = ask(&app, "GET", odd, "").await;
        assert!(!(status == 200 && opened(status, &headers)) && !body.contains("title\n"), "{odd} answered {status}");
    }
}

#[tokio::test]
async fn visitors_get_fungai_on_the_home_page_as_mycomaps_own_chat_in_a_frame() {
    let (status, headers, page) = ask(&site("fungai-frame", "browse"), "GET", "/", "").await;
    let section = page.split("id=\"fungai\"").nth(1).expect("the home page has the box");
    assert_eq!((status, section.split('>').next().unwrap().contains("hidden")), (200, false), "nobody has to sign in to see it");
    assert!(headers["content-security-policy"].to_str().unwrap().split("; ").any(|x| x == "frame-src https://mycomap.org"));
    let script = std::fs::read_to_string(Path::new(WEB).join("assets/fungai.js")).unwrap();
    assert!(script.contains("const ORG = 'https://mycomap.org'") && !script.contains("/api/v1/"), "MycoMap.org answers, not this server");
}

#[tokio::test]
async fn visitors_see_a_sequence_without_its_relatives_and_are_told_how_to_see_them() {
    let (app, people) = signed_in_at("browse-sequence", "browse", alone());
    let path = format!("/api/v1/sequences/{}", short(&sequences().shared));
    let (status, visitor) = json_of(&app, &path).await;
    assert_eq!((status, &visitor["similar"], &visitor["checks"]["possible_copying_error"]), (200, &Value::Null, &Value::Null));
    let member: Value = serde_json::from_str(&ask_as(&app, &people[0], "GET", &path, "").await.2).unwrap();
    assert!(member["similar"]["by_differences"]["1"] == 1 && member["checks"]["possible_copying_error"].is_number());
    assert_eq!((&visitor["counts"], &visitor["vouchers"]), (&member["counts"], &member["vouchers"]));
    let me = |body: String| serde_json::from_str::<Value>(&body).unwrap();
    let (out, inside) = (me(ask(&app, "GET", "/auth/me", "").await.2), me(ask_as(&app, &people[0], "GET", "/auth/me", "").await.2));
    assert_eq!((&out["signed_in"], &out["can_sign_in"], &out["files"]), (&json!(false), &json!(true), &json!(false)));
    assert_eq!((&inside["signed_in"], &inside["files"]), (&json!(true), &json!(true)));
    let (_, headers, _) = ask(&app, "GET", "/files/datamine-studies.csv", "").await;
    assert_eq!(headers["location"], "/signin?to=/files/datamine-studies.csv");
}

#[tokio::test]
async fn search_engines_may_list_the_pages_but_never_a_saved_search() {
    let (app, people) = signed_in_at("browse-listed", "browse", alone());
    let id = short(&sequences().shared);
    let hidden = |headers: &axum::http::HeaderMap| headers.get("x-robots-tag").is_some_and(|v| v.to_str().unwrap().contains("noindex"));
    for page in ["/", "/places", "/studies", "/studies/SRP1", "/neon", "/results", "/results/above-and-below-ground", "/downloads", "/methods", "/methods/search", "/methods/reading-a-search"] {
        let (status, headers, _) = ask(&app, "GET", page, "").await;
        assert!(status == 200 && !hidden(&headers), "{page}");
    }
    for page in ["/search", "/search/abc", "/signin", "/signin?to=/search/abc", "/embed/search", &format!("/sequences/{id}"), "/api/v1/studies", "/files/datamine-studies.csv", "/data/studies.json"] {
        assert!(hidden(&ask(&app, "GET", page, "").await.1) && hidden(&ask_as(&app, &people[0], "GET", page, "").await.1), "{page}");
    }
    assert!(hidden(&ask(&site("open-listed", "open"), "GET", "/search/abc", "").await.1), "nor when everything is open");
    let robots = ask(&app, "GET", "/robots.txt", "").await.2;
    let rules = robots.split_once("User-agent: *\n").unwrap().1;
    assert!(rules.contains("Disallow: /sequences/\n") && rules.contains("Disallow: /files/\n") && !rules.contains("Disallow: /\n") && !rules.contains("/search"), "an engine must be able to read that a search is not to be listed: {rules}");
}

#[tokio::test]
async fn visitors_have_a_limit_for_each_address() {
    let (app, people) = signed_in_at("browse-limits", "browse", alone());
    let from = |address: &'static str, own: bool, cookie: String| {
        let app = app.clone();
        async move {
            let mut request = Request::builder().uri("/api/v1/releases").header("x-forwarded-for", address).header("cookie", cookie);
            if own { request = request.header("sec-fetch-site", "same-origin"); }
            app.oneshot(request.body(Body::empty()).unwrap()).await.unwrap().status().as_u16()
        }
    };
    for (address, own, most) in [("1.1.1.1", false, 60), ("2.2.2.2", true, 900)] {
        for _ in 0..most {
            assert_eq!(from(address, own, String::new()).await, 200);
        }
        assert_eq!(from(address, own, String::new()).await, 429);
        assert_eq!(from(address, own, people[0].clone()).await, 200, "someone who signed in is not held back by the others");
    }
}

/// Puts `far`, read 40 times in sample 1 and nowhere else, in an edition the way site/edition/one_sample.py does.
fn with_one_sample(folder: &Path) {
    let s = sequences();
    let (made, numbers) = segment::build(&[(dna::parse(s.far.as_bytes()).unwrap(), 0)], true).unwrap();
    std::fs::write(folder.join("samples.ITS2.2.seg"), made).unwrap();
    let script = include_str!("../../edition/one_sample.py");
    let db = rusqlite::Connection::open(folder.join("one_sample.sqlite")).unwrap();
    db.execute_batch(script.split("SCHEMA = \"\"\"").nth(1).unwrap().split("\"\"\"").next().unwrap()).unwrap();
    db.execute_batch(script.split("INDEX = \"").nth(1).unwrap().split('"').next().unwrap()).unwrap();
    let number = segment::number(2, numbers[0] as usize) as u32;
    db.execute("insert into one_sequence values (?, 2, ?, 0)", rusqlite::params![identify(&s.far).to_vec(), number]).unwrap();
    db.execute("insert into single values (2, ?, 1, 40, 0, 0)", [number]).unwrap();
    db.execute("insert into one_likely_error values (2, ?, 40, ?, 9000)", rusqlite::params![number, identify(&s.shared)[..16].to_vec()]).unwrap();
    drop(db);
    let mut manifest: Value = serde_json::from_slice(&std::fs::read(folder.join("manifest.json")).unwrap()).unwrap();
    for f in ["samples.ITS2.2.seg", "one_sample.sqlite", "datamine.sqlite"] {
        manifest["files"][f] = json!({"sha256": hex(&Sha256::digest(std::fs::read(folder.join(f)).unwrap()))});
    }
    manifest["counts"]["single"] = 1.into();
    manifest["counts"]["summary"] = 2.into();
    std::fs::write(folder.join("manifest.json"), manifest.to_string()).unwrap();
}

#[tokio::test]
async fn a_sequence_read_often_in_one_sample_is_found_and_says_so() {
    let s = sequences();
    let build = include_str!("../../edition/build.py");
    let flags = build.split("LIKELY_ERRORS = \"\"\"").nth(1).unwrap().split("\"\"\"").next().unwrap();
    for name in ["one-sample", "updated-specimens-one-sample"] {
        let folder = edition(name);
        rusqlite::Connection::open(folder.join("datamine.sqlite")).unwrap().execute_batch(flags).unwrap();
        let without = site_at(&folder, "open");
        assert_eq!(json_of(&without, &format!("/api/v1/sequences/{}", short(&s.far))).await.0, 404);
        with_one_sample(&folder);
        Edition::open(&folder).unwrap().check(None).unwrap();
        let app = site_at(&folder, "open");

        let (_, _, found) = ask_json(&app, "/api/v1/search", &json!({"sequences": s.far})).await;
        let pieces = found["results"][0]["pieces"].as_array().unwrap();
        let matches: Vec<&Value> = pieces.iter().flat_map(|p| p["matches"].as_array().unwrap()).collect();
        let of = |b: &str| matches.iter().find(|m| m["id"] == hex(&identify(b))).unwrap_or_else(|| panic!("{found}"));
        assert_eq!((&of(&s.far)["differences"], &of(&s.far)["samples"], &of(&s.far)["one_sample"], &of(&s.far)["likely_error"]), (&json!(0), &json!(1), &json!(true), &json!(true)));
        assert_eq!((&of(&s.shared)["samples"], &of(&s.shared)["one_sample"]), (&json!(3), &json!(false)));

        let (status, page) = json_of(&app, &format!("/api/v1/sequences/{}", short(&s.far))).await;
        assert_eq!((status, &page["counts"]["samples"], &page["counts"]["studies"], &page["counts"]["reads"], &page["samples"][0]["id"]), (200, &json!(1), &json!(1), &json!(40), &json!("SAMN1")));
        assert_eq!(page["checks"]["likely_error"]["neighbour_reads"], 9000);
        assert_eq!(json_of(&app, &format!("/api/v1/sequences/{}", short(&s.shared))).await.1["counts"]["samples"], 3, "the others stay as they were");

        let edition = Edition::open(&folder).unwrap();
        let listed = |only: &[(&str, &str)]| {
            let wish = Narrow { only: only.iter().map(|(a, b)| (a.to_string(), b.to_string())).collect(), ..Default::default() };
            edition.every(&wish, 100, &|| Ok(())).unwrap().0.len()
        };
        assert_eq!((listed(&[]), listed(&[("state", "Ohio")]), listed(&[("study", "SRP1")]), listed(&[("study", "SRP2")])), (3, 2, 3, 1), "lists by place and by study hold it too");
    }
}

/// Splits the search files of an edition the way site/edition/shelves.py does.
fn with_shelves(folder: &Path) {
    let mut manifest: Value = serde_json::from_slice(&std::fs::read(folder.join("manifest.json")).unwrap()).unwrap();
    let edition = rusqlite::Connection::open(folder.join("datamine.sqlite")).unwrap();
    let shelves = if folder.join("samples.ITS2.seg.groups").exists() { vec!["main", "likely_errors", "other"] } else { vec!["main", "likely_errors"] };
    for (name, region, part) in [("samples.ITS1", 1, 0), ("samples.ITS2", 2, 0), ("samples.ITS2.1", 2, 1)] {
        let whole = segment::Segment::open(std::fs::read(folder.join(format!("{name}.seg"))).unwrap()).unwrap();
        let mut shelf_of = vec![0u8; whole.len];
        let mut asked = edition.prepare("select number from likely_error where region = ?").unwrap();
        for number in asked.query_map([region], |r| r.get::<_, usize>(0)).unwrap().map(Result::unwrap).filter(|n| n / segment::MAX_SEQUENCES == part) {
            shelf_of[number % segment::MAX_SEQUENCES] = 1;
        }
        if let Ok(groups) = std::fs::read(folder.join(format!("{name}.seg.groups"))) {
            shelf_of.iter_mut().zip(groups).filter(|x| *x.0 == 0 && x.1 > 1).for_each(|x| *x.0 = 2);
        }
        for (shelf, (bytes, places)) in shelves.iter().zip(its_search::shelves::split(&whole, &shelf_of, shelves.len()).unwrap()) {
            for (kind, bytes) in [("seg", bytes), ("places", places.to_bytes())] {
                manifest["files"][format!("{name}.{shelf}.{kind}")] = json!({"sha256": hex(&Sha256::digest(&bytes))});
                std::fs::write(folder.join(format!("{name}.{shelf}.{kind}")), bytes).unwrap();
            }
        }
        std::fs::remove_file(folder.join(format!("{name}.seg"))).unwrap();
        manifest["files"].as_object_mut().unwrap().remove(&format!("{name}.seg"));
    }
    manifest["shelves"] = json!(shelves);
    manifest["files"]["datamine.sqlite"] = json!({"sha256": hex(&Sha256::digest(std::fs::read(folder.join("datamine.sqlite")).unwrap()))});
    std::fs::write(folder.join("manifest.json"), manifest.to_string()).unwrap();
}

#[tokio::test(flavor = "multi_thread")]
async fn likely_errors_left_on_the_disk_are_searched_only_when_asked() {
    let s = sequences();
    let of = |name: &str| {
        let folder = edition(name);
        let db = rusqlite::Connection::open(folder.join("datamine.sqlite")).unwrap();
        db.execute_batch("create table if not exists likely_error (region int, number int, copies int, neighbour blob, neighbour_copies int, primary key (region, number)) without rowid").unwrap();
        db.execute("insert into likely_error select region, number, 2, ?, 400 from sequence where id = ? and collection = 1", [identify(&s.shared)[..16].to_vec(), identify(&s.neighbour).to_vec()]).unwrap();
        folder
    };
    let (whole, split) = (of("not-on-shelves"), of("on-shelves"));
    with_shelves(&split);
    Edition::open(&split).unwrap().check(None).unwrap();
    let app = |edition: Edition| site::router(edition, account("shelves"), Access::from_env(|k| (k == "DATAMINE_ACCESS").then(|| "open".to_owned())).0, Path::new(WEB)).unwrap();
    let (whole, all, split) = (app(Edition::open(&whole).unwrap()), app(Edition::open_with(&split, "none").unwrap()), app(Edition::open(&split).unwrap()));

    let answer = async |app: &axum::Router, path: &str, mut body: Value, errors: Option<&str>| {
        if let Some(errors) = errors { body["likely_errors"] = errors.into(); }
        let (status, _, mut answer) = ask_json(app, path, &body).await;
        assert_eq!(status, 200, "{path} {answer}");
        answer.as_object_mut().unwrap().remove("edition");
        answer
    };
    let error = hex(&identify(&s.neighbour));
    for (path, body) in [("/api/v1/search", json!({"sequences": s.shared})), ("/api/v1/search", json!({"sequences": s.shared, "state": "Indiana"})), ("/api/v1/search", json!({"sequences": s.neighbour})),
        ("/api/v1/distances", json!({"sequence": s.shared, "region": "ITS2"})), ("/api/v1/distances", json!({"sequence": s.neighbour, "region": "ITS2"})), ("/api/v1/tree-sequences", json!({"sequence": s.shared}))] {
        for errors in ["show", "hide"] {
            let expected = answer(&whole, path, body.clone(), Some(errors)).await;
            for app in [&all, &split] {
                let mut found = answer(app, path, body.clone(), Some(errors)).await;
                if path.ends_with("tree-sequences") && errors == "hide" {
                    assert_eq!(found["left_out"]["likely_errors"], Value::Null, "how many there are isn't known when they weren't looked for");
                    (found["near"], found["left_out"]) = (expected["near"].clone(), expected["left_out"].clone());
                }
                assert_eq!(found, expected, "{path} {body} {errors}");
            }
        }
        let usual = if path.ends_with("tree-sequences") { ("hide", "hide") } else { ("show", "hide") };
        assert_eq!(answer(&all, path, body.clone(), None).await, answer(&all, path, body.clone(), Some(usual.0)).await, "with everything in memory, all is searched");
        assert_eq!(answer(&split, path, body.clone(), None).await, answer(&split, path, body.clone(), Some(usual.1)).await);
    }
    let ids = |found: &Value| found["results"][0]["pieces"].as_array().unwrap().iter().flat_map(|p| p["matches"].as_array().unwrap()).map(|m| m["id"].as_str().unwrap().to_owned()).collect::<Vec<_>>();
    let usual = answer(&split, "/api/v1/search", json!({"sequences": s.shared}), None).await;
    assert!(!ids(&usual).contains(&error) && usual["results"][0]["likely_errors"] == "hide");
    let pasted = answer(&split, "/api/v1/search", json!({"sequences": s.neighbour}), None).await;
    assert!(ids(&pasted).contains(&error) && ids(&pasted).contains(&hex(&identify(&s.shared))), "what was pasted is found, and says that it is a likely error: {pasted}");
    let page = json_of(&split, &format!("/api/v1/sequences/{error}")).await;
    assert_eq!((page.0, &page.1["counts"]), (200, &json_of(&whole, &format!("/api/v1/sequences/{error}")).await.1["counts"]), "its own page stays");
    let near = async |app: &axum::Router| json_of(app, &format!("/api/v1/sequences/{}", hex(&identify(&s.shared)))).await.1["similar"].clone();
    assert_eq!((&near(&split).await["likely_errors"], &near(&all).await["likely_errors"]), (&json!("hide"), &json!("show")));
}

#[tokio::test(flavor = "multi_thread")]
async fn what_is_likely_not_a_fungus_is_searched_only_when_asked() {
    let s = sequences();
    let folder = edition("grouped-the-other-way");
    let db = rusqlite::Connection::open(folder.join("datamine.sqlite")).unwrap();
    db.execute_batch("create table if not exists likely_error (region int, number int, copies int, neighbour blob, neighbour_copies int, primary key (region, number)) without rowid").unwrap();
    drop(db);
    with_shelves(&folder);
    Edition::open(&folder).unwrap().check(None).unwrap();
    let app = |on_disk: &str| site::router(Edition::open_with(&folder, on_disk).unwrap(), account("others"), Access::from_env(|k| (k == "DATAMINE_ACCESS").then(|| "open".to_owned())).0, Path::new(WEB)).unwrap();
    let (all, split) = (app("none"), app("likely_errors,other,loci"));
    let (fungus, plant) = (hex(&identify(&s.shared)), hex(&identify(&s.neighbour)));
    let found = async |app: &axum::Router, bases: &str, more: Value| {
        let mut body = json!({"sequences": bases});
        body.as_object_mut().unwrap().extend(more.as_object().unwrap().clone());
        let (status, _, answer) = ask_json(app, "/api/v1/search", &body).await;
        assert_eq!(status, 200, "{answer}");
        let one = &answer["results"][0];
        let ids: Vec<String> = one["pieces"].as_array().unwrap().iter().flat_map(|p| p["matches"].as_array().unwrap()).map(|m| m["id"].as_str().unwrap().to_owned()).collect();
        (one["non_fungi"].as_str().unwrap().to_owned(), ids.contains(&fungus), ids.contains(&plant))
    };
    let (show, hide) = (("show".to_owned(), true, true), ("hide".to_owned(), true, false));
    for more in [json!({}), json!({"state": "Indiana"})] {
        let with = |v: &str| { let mut m = more.clone(); m["non_fungi"] = v.into(); m };
        assert_eq!(found(&all, &s.shared, more.clone()).await, show, "with everything in memory, all is searched");
        assert_eq!(found(&split, &s.shared, more.clone()).await, hide);
        for app in [&all, &split] {
            assert_eq!(found(app, &s.shared, with("show")).await, show);
            assert_eq!(found(app, &s.shared, with("hide")).await, hide);
        }
    }
    assert_eq!(found(&split, &s.neighbour, json!({})).await, ("hide".to_owned(), true, true), "what was pasted is found, whatever it is");
    assert_eq!(ask_json(&split, "/api/v1/search", &json!({"sequences": s.shared, "non_fungi": "maybe"})).await.0, 400);

    // The chart and the tree look where the search did.
    let bars = async |more: &str| { let a = ask_json(&split, "/api/v1/distances", &json!({"sequence": s.shared, "region": "ITS2", "non_fungi": more})).await.2; a["counts"].as_array().unwrap().iter().filter_map(Value::as_u64).sum::<u64>() };
    assert_eq!(bars("show").await, bars("hide").await + 1);
    let tree = async |more: Value| { let mut b = json!({"sequence": s.shared}); b.as_object_mut().unwrap().extend(more.as_object().unwrap().clone()); ask_json(&split, "/api/v1/tree-sequences", &b).await.2.to_string().contains(&plant[..12]) };
    assert_eq!((tree(json!({})).await, tree(json!({"non_fungi": "show"})).await), (false, true));

    // A plant's own page counts its relatives among plants, and a fungus's doesn't.
    let near = async |id: &str| json_of(&split, &format!("/api/v1/sequences/{id}")).await.1["similar"]["non_fungi"].clone();
    assert_eq!((near(&plant).await, near(&fungus).await), (json!("show"), json!("hide")));
}

#[test]
fn an_edition_whose_shelves_do_not_fit_is_refused() {
    let folder = edition("bad-shelves");
    rusqlite::Connection::open(folder.join("datamine.sqlite")).unwrap().execute_batch("create table if not exists likely_error (region int, number int, copies int, neighbour blob, neighbour_copies int, primary key (region, number)) without rowid").unwrap();
    with_shelves(&folder);
    std::fs::copy(folder.join("samples.ITS2.1.main.places"), folder.join("samples.ITS2.1.likely_errors.places")).unwrap();
    assert!(Edition::open(&folder).is_err_and(|e| e.to_string().contains("samples.ITS2.1")));
}

// ------------------------------------------------------------ uploads

/// A stand-in for Amazon's storage and machines: files by their path, and the machines that were started.
#[derive(Default)]
struct Amazon {
    files: std::collections::BTreeMap<String, Vec<u8>>,
    started: Vec<String>,
    /// What was put there, in this order.
    sent: Vec<String>,
    /// Starting a machine fails.
    full: bool,
    /// A copy to this path fails.
    no_copy: Option<String>,
    /// What MycoMap.org, at the same address, gives as its list of names.
    names: Option<String>,
}

async fn amazon() -> (String, Arc<Mutex<Amazon>>) {
    let state = Arc::new(Mutex::new(Amazon::default()));
    let held = state.clone();
    let app = Router::new().fallback(move |request: axum::extract::Request| {
        let state = held.clone();
        async move {
            let (method, uri) = (request.method().clone(), request.uri().clone());
            let key = request.headers().get("x-datamine-key").map(|k| k.to_str().unwrap().to_owned());
            let copied = request.headers().get("x-amz-copy-source").map(|k| k.to_str().unwrap().to_owned());
            let body = axum::body::to_bytes(request.into_body(), usize::MAX).await.unwrap();
            let mut a = state.lock().unwrap();
            let query = uri.query().unwrap_or_default().to_owned();
            if uri.path() == "/api/taxonomy/names" {
                assert_eq!(key.as_deref(), Some("names key"));
                return a.names.clone().map_or((axum::http::StatusCode::BAD_GATEWAY, String::new()), |n| (axum::http::StatusCode::OK, n));
            }
            assert!(query.contains("X-Amz-Signature="), "{uri}");
            if query.contains("Action=RunInstances") {
                if a.full {
                    return (axum::http::StatusCode::INTERNAL_SERVER_ERROR, String::new());
                }
                a.started.push(query);
                return (axum::http::StatusCode::OK, "<RunInstancesResponse/>".into());
            }
            if query.contains("list-type=2") {
                let prefix = query.split('&').find_map(|q| q.strip_prefix("prefix=")).unwrap().replace("%2F", "/");
                let list: String = a.files.iter().filter(|f| f.0.starts_with(&prefix)).map(|(k, v)| format!("<Contents><Key>{}</Key><Size>{}</Size></Contents>", k.replace(' ', "+"), v.len())).collect();
                return (axum::http::StatusCode::OK, format!("<ListBucketResult xmlns=\"http://s3.amazonaws.com/doc/2006-03-01/\">{list}</ListBucketResult>"));
            }
            let path = uri.path().trim_start_matches('/').replace("%20", " ");
            match method.as_str() {
                "PUT" if copied.is_some() => {
                    assert!(query.contains("x-amz-copy-source"), "signed too");
                    let from = a.files.get(copied.unwrap().strip_prefix("/b/").unwrap()).cloned();
                    // Amazon has already said 200 when a copy fails.
                    if a.no_copy.as_ref() == Some(&path) || from.is_none() {
                        return (axum::http::StatusCode::OK, "<Error><Code>InternalError</Code></Error>".into());
                    }
                    a.files.insert(path, from.unwrap());
                    (axum::http::StatusCode::OK, "<CopyObjectResult/>".into())
                }
                "PUT" => { a.sent.push(path.clone()); a.files.insert(path, body.to_vec()); (axum::http::StatusCode::OK, String::new()) }
                "DELETE" => { a.files.remove(&path); (axum::http::StatusCode::NO_CONTENT, String::new()) }
                _ => a.files.get(&path).map_or((axum::http::StatusCode::NOT_FOUND, String::new()), |f| (axum::http::StatusCode::OK, String::from_utf8(f.clone()).unwrap())),
            }
        }
    });
    let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
    let address = format!("http://{}", listener.local_addr().unwrap());
    tokio::spawn(async move { axum::serve(listener, app).await.unwrap() });
    (address, state)
}

fn uploads(name: &str, address: &str, people: &str) -> Services {
    let folder = std::env::temp_dir().join(format!("datamine-uploads-{}-{name}", std::process::id()));
    let _ = std::fs::remove_dir_all(&folder);
    let (uploads, alert) = Uploads::from_env(|k| Some(match k {
        "DATAMINE_UPLOADS_BUCKET" => "b".into(),
        "DATAMINE_UPLOADS_KEY" | "DATAMINE_UPLOADS_SECRET" => "k".into(),
        "DATAMINE_UPLOADS_TEMPLATE" => "pools".into(),
        "DATAMINE_UPLOADS_STORAGE" | "DATAMINE_UPLOADS_MACHINES" => address.to_owned(),
        "DATAMINE_UPLOADS_ADMINS" => "3".into(),
        "DATAMINE_UPLOADS_FOR" => people.to_owned(),
        "DATAMINE_UPLOADS_SERVER" => "mycomap".into(),
        "DATAMINE_MYCOBLAST_SITE" => address.to_owned(),
        "DATAMINE_MYCOBLAST_KEY" => "names key".into(),
        "DATAMINE_ACCOUNT" => folder.to_str().unwrap().to_owned(),
        "DATAMINE_NAMING" => folder.join("naming/current").to_str().unwrap().to_owned(),
        _ => return None,
    }));
    assert_eq!(alert, None);
    Services { uploads, ..alone() }
}

/// Status, address it sends on to, and the answer.
/// `who` is a cookie, or the header of a key.
async fn upload(app: &Router, who: &str, method: &str, path: &str, body: Value) -> (u16, String, Value) {
    let request = Request::builder().method(method).uri(format!("/api/v1/uploads{path}")).header(if who.starts_with("Bearer ") { "authorization" } else { "cookie" }, who).header("content-type", "application/json");
    let response = app.clone().oneshot(request.body(if body.is_null() { Body::empty() } else { Body::from(body.to_string()) }).unwrap()).await.unwrap();
    let to = response.headers().get("location").map_or(String::new(), |l| l.to_str().unwrap().to_owned());
    let status = response.status().as_u16();
    (status, to, serde_json::from_slice(&response.into_body().collect().await.unwrap().to_bytes()).unwrap_or_default())
}

fn a_pool() -> Value {
    json!({"title": "Oaks", "sheet": "SampleID\tPrimerPool\nP1.01-A01-Oak 3\tx\nP1.02-B01-Empty\tx\n", "files": [{"name": "P1.01-A01-Oak 3.fastq", "bytes": 5}, {"name": "P1.02-B01-Empty.fastq.gz", "bytes": 3}]})
}

/// Puts the state of the machine where it would.
fn machine_says(a: &Mutex<Amazon>, id: &str, what: Value) {
    let mut a = a.lock().unwrap();
    let job: Value = serde_json::from_slice(&a.files[&format!("uploads/{id}/job.json")]).unwrap();
    let mut status = json!({"run": job["run"], "at": now()});
    status.as_object_mut().unwrap().extend(what.as_object().unwrap().clone());
    a.files.insert(format!("uploads/{id}/status.json"), status.to_string().into_bytes());
}

#[tokio::test(flavor = "multi_thread")]
async fn a_pool_is_named_with_the_newest_list_of_names_or_the_last_good_one() {
    let (address, a) = amazon().await;
    let (app, [ada, ..]) = signed_in_to("taxonomy", uploads("taxonomy", &address, "everyone"));
    let list = |of: &str, n: usize| json!({"taxonomy_of": of, "names": vec![["Phellinus gilvus", "Fuscoporia gilva"]; n], "genera": {}}).to_string();
    // What MycoMap.org gives when a pool starts, and the date of the list that goes with the pool.
    for (gives, of) in [(None, None), (Some(list("first", 20)), Some("first")), (Some(list("second", 19)), Some("second")), (None, Some("second")), (Some(list("lost", 9)), Some("second")), (Some("<html>".into()), Some("second")),
        (Some(json!({"taxonomy_of": "x", "names": [["a"]], "genera": {}}).to_string()), Some("second"))] {
        a.lock().unwrap().names = gives;
        let (status, _, made) = upload(&app, &ada, "POST", "", a_pool()).await;
        assert_eq!(status, 200, "{made}");
        let id = made["id"].as_str().unwrap().to_owned();
        for (name, bytes) in [("P1.01-A01-Oak 3.fastq", 5), ("P1.02-B01-Empty.fastq.gz", 3)] {
            a.lock().unwrap().files.insert(format!("uploads/{id}/fastq/{name}"), vec![0; bytes]);
        }
        let (status, _, said) = upload(&app, &ada, "POST", &format!("/{id}/start"), Value::Null).await;
        assert_eq!(status, 200, "{said}");
        let sent = a.lock().unwrap().files.get(&format!("uploads/{id}/taxonomy.json")).map(|f| serde_json::from_slice::<Value>(f).unwrap()["taxonomy_of"].clone());
        assert_eq!(sent, of.map(|x| json!(x)));
        a.lock().unwrap().files.clear();
    }
}

#[tokio::test(flavor = "multi_thread")]
async fn a_pool_goes_from_files_to_a_report() {
    let (address, a) = amazon().await;
    let (app, [ada, bob, admin]) = signed_in_to("upload", uploads("whole", &address, "everyone"));
    let (status, _, made) = upload(&app, &ada, "POST", "", a_pool()).await;
    assert_eq!((status, &made["state"], &made["public"], made["to_send"].as_array().unwrap().len()), (200, &json!("uploading"), &json!(false), 2), "{made}");
    let id = made["id"].as_str().unwrap().to_owned();
    // Not before the files are there, in full.
    let agent = |url: String, body: &'static str| tokio::task::spawn_blocking(move || ureq::put(&url).send(body).unwrap());
    let to = |made: &Value, n: usize| made["to_send"][n]["put"].as_str().unwrap().to_owned();
    assert!(to(&made, 0).contains("X-Amz-SignedHeaders=content-length%3Bhost"));
    agent(to(&made, 0), "@r\nA\n").await.unwrap();
    agent(to(&made, 1), "gz").await.unwrap();
    let (status, _, why) = upload(&app, &ada, "POST", &format!("/{id}/start"), Value::Null).await;
    assert_eq!((status, &why["error"]["code"]), (409, &json!("files_missing")), "{why}");
    let left = upload(&app, &ada, "POST", &format!("/{id}/files"), Value::Null).await.2;
    assert_eq!((left["to_send"].as_array().unwrap().len(), &left["to_send"][0]["name"]), (1, &json!("P1.02-B01-Empty.fastq.gz")));
    agent(to(&left, 0), "gz!").await.unwrap();
    // Two starts at once give one machine.
    let start = format!("/{id}/start");
    let (one, two) = tokio::join!(upload(&app, &ada, "POST", &start, Value::Null), upload(&app, &ada, "POST", &start, Value::Null));
    let mut both = [one.0, two.0];
    both.sort();
    assert_eq!((both, a.lock().unwrap().started.len()), ([200, 409], 1), "{} {}", one.2, two.2);
    assert!(a.lock().unwrap().started[0].contains("LaunchTemplate.LaunchTemplateName=pools"));
    assert_eq!(upload(&app, &ada, "GET", &format!("/{id}/report"), Value::Null).await.0, 409);
    machine_says(&a, &id, json!({"state": "running", "step": "Cutting the reads"}));
    let look = upload(&app, &ada, "GET", &format!("/{id}"), Value::Null).await.2;
    assert_eq!((&look["state"], &look["step"]), (&json!("running"), &json!("Cutting the reads")));
    assert_eq!((&look["report_version"], &look["named_with"]), (&Value::Null, &Value::Null), "nothing to fetch yet");
    machine_says(&a, &id, json!({"state": "done", "at": now(), "summary": {"reads": 9, "named_with": "rule 1"}}));
    let look = upload(&app, &ada, "GET", &format!("/{id}"), Value::Null).await.2;
    assert_eq!((&look["state"], &look["summary"]["reads"]), (&json!("done"), &json!(9)));
    // New names in a finished report change its version, and the name of the rule.
    let first = look["report_version"].clone();
    machine_says(&a, &id, json!({"state": "done", "at": now() + 60, "summary": {"reads": 9, "named_with": "rule 2"}}));
    let again = upload(&app, &ada, "GET", &format!("/{id}"), Value::Null).await.2;
    assert!(first.is_number() && again["report_version"].as_u64() > first.as_u64(), "{first} {again}");
    assert_eq!((&look["named_with"], &again["named_with"]), (&json!("rule 1"), &json!("rule 2")));
    let (status, to, _) = upload(&app, &ada, "GET", &format!("/{id}/files/dropped.tsv.gz"), Value::Null).await;
    assert!(status == 302 && to.starts_with(&format!("{address}/uploads/{id}/report/dropped.tsv.gz?")), "{status} {to}");
    assert_eq!(upload(&app, &ada, "GET", &format!("/{id}/files/sheet.tsv"), Value::Null).await.0, 404);

    // Someone else is told nothing, not even that it exists.
    for (method, rest) in [("GET", ""), ("DELETE", ""), ("GET", "/report"), ("POST", "/files"), ("POST", "/start"), ("POST", "/rerun")] {
        assert_eq!(upload(&app, &bob, method, &format!("/{id}{rest}"), Value::Null).await.0, 404, "{method} {rest}");
    }
    assert_eq!(upload(&app, &bob, "GET", "", Value::Null).await.2["uploads"], json!([]));
    // Its owner can't release it, and an administrator can. Released is not public yet.
    assert_eq!(upload(&app, &ada, "POST", &format!("/{id}/release"), Value::Null).await.0, 403);
    let (status, _, released) = upload(&app, &admin, "POST", &format!("/{id}/release"), Value::Null).await;
    assert!(status == 200 && released["release_asked"].is_string() && released["public"] == false, "{released}");
    assert_eq!(upload(&app, &ada, "DELETE", &format!("/{id}"), Value::Null).await.0, 409);
}

/// The folder of the references that name pools, as uploads/renew.py leaves it, with this set in use.
fn a_set(folder: &Path, name: &str, files: &[(&str, &str)]) {
    let (sets, link) = (folder.join("naming"), folder.join("naming/current"));
    std::fs::create_dir_all(sets.join(name)).unwrap();
    std::fs::write(sets.join(name).join("about.json"), json!({"references": name}).to_string()).unwrap();
    for (file, text) in files {
        std::fs::write(sets.join(name).join(file), text).unwrap();
    }
    let _ = std::fs::remove_file(&link);
    std::os::unix::fs::symlink(name, link).unwrap();
}

/// The same uploads for the site and for what it does by itself, which would otherwise start a minute later.
fn keeping_names(name: &str, address: &str) -> (Services, Uploads, std::path::PathBuf) {
    let services = uploads(name, address, "everyone");
    let folder = std::env::temp_dir().join(format!("datamine-uploads-{}-{name}", std::process::id()));
    (services, uploads_again(name, address), folder)
}

/// A second server on the same folder.
fn uploads_again(name: &str, address: &str) -> Uploads {
    let folder = std::env::temp_dir().join(format!("datamine-uploads-{}-{name}", std::process::id()));
    Uploads::from_env(|k| Some(match k {
        "DATAMINE_UPLOADS_BUCKET" => "b".into(),
        "DATAMINE_UPLOADS_KEY" | "DATAMINE_UPLOADS_SECRET" => "k".into(),
        "DATAMINE_UPLOADS_TEMPLATE" => "pools".into(),
        "DATAMINE_UPLOADS_STORAGE" | "DATAMINE_UPLOADS_MACHINES" => address.to_owned(),
        "DATAMINE_ACCOUNT" => folder.to_str().unwrap().to_owned(),
        "DATAMINE_NAMING" => folder.join("naming/current").to_str().unwrap().to_owned(),
        _ => return None,
    })).0
}

#[tokio::test(flavor = "multi_thread")]
async fn new_references_are_sent_to_the_storage_once_and_old_ones_go() {
    let (address, a) = amazon().await;
    let (_services, own, folder) = keeping_names("references", &address);
    let own = Arc::new(own);
    let keep = |at: i64| { let own = own.clone(); async move { tokio::task::spawn_blocking(move || own.keep_names(at)).await.unwrap() } };
    assert!(own.has_references());
    assert_eq!(keep(1).await.len(), 1, "there is no set yet, and a person should know");
    a_set(&folder, "2026-01-01", &[("P.seg", "plants"), ("M.seg", "one")]);
    assert_eq!(keep(2).await, Vec::<String>::new());
    {
        let a = a.lock().unwrap();
        assert_eq!((a.sent.len(), a.sent.last().unwrap().as_str()), (4, "references/now.json"), "the list comes last: {:?}", a.sent);
        let now: Value = serde_json::from_slice(&a.files["references/now.json"]).unwrap();
        assert_eq!((&now["references"], now["files"].as_object().unwrap().len()), (&json!("2026-01-01"), 3));
        assert_eq!(a.files[&format!("references/files/{}", now["files"]["P.seg"].as_str().unwrap())], b"plants");
    }
    keep(3).await;
    assert_eq!(a.lock().unwrap().sent.len(), 4, "nothing is new");
    // Later sets send only what changed, and the files of the fifteenth last set go.
    for n in 2..=15 {
        a_set(&folder, &format!("2026-01-{n:02}"), &[("P.seg", "plants"), ("M.seg", &format!("specimens of {n}"))]);
        assert_eq!(keep(n * 100).await, Vec::<String>::new());
    }
    let a = a.lock().unwrap();
    assert_eq!(a.sent.len(), 4 + 14 * 3);
    let has = |text: &str| a.files.iter().any(|(k, v)| k.starts_with("references/files/") && v == text.as_bytes());
    assert!(!has("one") && has("specimens of 2") && has("specimens of 15") && has("plants"));
    assert!(a.started.is_empty(), "there is no report to look at");
}

#[tokio::test(flavor = "multi_thread")]
async fn a_problem_with_the_references_is_told() {
    let (address, a) = amazon().await;
    let (_services, own, folder) = keeping_names("problem", &address);
    a_set(&folder, "2026-01-01", &[]);
    std::fs::write(folder.join("naming/problem.txt"), "They were not renewed: too few names").unwrap();
    let told = tokio::task::spawn_blocking(move || own.keep_names(1)).await.unwrap();
    assert_eq!(told, ["They were not renewed: too few names"]);
    assert!(a.lock().unwrap().files.contains_key("references/now.json"), "the set in use is sent all the same");
}

#[tokio::test(flavor = "multi_thread")]
async fn a_finished_report_gets_new_names_only_when_someone_asks() {
    const NAMED: [&str; 5] = ["report.json", "report.html", "dm_numbers.tsv", "wells.tsv", "reads.tsv"];
    let (address, a) = amazon().await;
    let (services, own, folder) = keeping_names("names", &address);
    let own = Arc::new(own);
    let keep = |at: i64| { let own = own.clone(); async move { tokio::task::spawn_blocking(move || own.keep_names(at)).await.unwrap() } };
    let (app, [ada, bob, _]) = signed_in_to("upload-names", services);
    a_set(&folder, "2026-01-01", &[("M.seg", "one")]);
    let id = sent(&app, &a, &ada, a_pool()).await;
    upload(&app, &ada, "POST", &format!("/{id}/start"), Value::Null).await;
    machine_says(&a, &id, json!({"state": "done", "summary": {"reads": 9, "named_with": "rule 1"}}));
    for name in NAMED {
        a.lock().unwrap().files.insert(format!("uploads/{id}/report/{name}"), format!("old {name}").into());
    }
    let first = upload(&app, &ada, "GET", &format!("/{id}"), Value::Null).await.2;
    let version = first["report_version"].as_i64().unwrap();
    assert!(first["new_names"].is_null());
    let names = format!("/{id}/names");
    assert_eq!(upload(&app, &ada, "POST", &names, Value::Null).await.2["error"]["code"], "no_new_names");

    // The look: one machine, which runs its own program and is told which report is which, also of one that was put there since anyone looked.
    let t = now();
    let version = version + 5;
    machine_says(&a, &id, json!({"state": "done", "at": version, "summary": {"reads": 9, "named_with": "rule 1"}}));
    assert_eq!((keep(t).await, a.lock().unwrap().started.len()), (vec![], 2));
    keep(t + 60).await;
    let look = {
        let a = a.lock().unwrap();
        assert_eq!(a.started.len(), 2, "one look at a time");
        let script = a.started[1].split('&').find_map(|q| q.strip_prefix("UserData=")).unwrap().replace("%2B", "+").replace("%2F", "/").replace("%3D", "=");
        let script = String::from_utf8(base64::Engine::decode(&base64::engine::general_purpose::STANDARD, script).unwrap()).unwrap();
        assert!(script.contains("worker/names.sh"), "{script}");
        let look = a.files.keys().find_map(|k| k.strip_prefix("uploads/names-")?.strip_suffix("/job.json")).unwrap().to_owned();
        format!("names-{look}")
    };
    let job: Value = serde_json::from_slice(&a.lock().unwrap().files[&format!("uploads/{look}/job.json")]).unwrap();
    assert_eq!(job, json!({"run": look, "pools": {id.as_str(): version}}));
    let new = json!({"of": version, "references": "2026-01-01", "named_with": "rule 2", "changed": 3, "reads": 40, "gained": 2, "lost": 1});
    machine_says(&a, &look, json!({"state": "done", "at": t + 120, "summary": {id.as_str(): new}}));
    for name in NAMED {
        a.lock().unwrap().files.insert(format!("uploads/{id}/report/next/{name}"), format!("new {name}").into());
    }
    assert_eq!(keep(t + 180).await, Vec::<String>::new());
    let offered = upload(&app, &ada, "GET", &format!("/{id}"), Value::Null).await.2;
    assert_eq!((&offered["new_names"]["changed"], &offered["new_names"]["gained"], &offered["report_version"], &offered["named_with"]), (&json!(3), &json!(2), &json!(version), &json!("rule 1")), "{offered}");
    let (status, to, _) = upload(&app, &ada, "GET", &format!("/{id}/files/changed.tsv"), Value::Null).await;
    assert!(status == 302 && to.contains(&format!("/uploads/{id}/report/next/changed.tsv?")), "{status} {to}");
    for (method, path) in [("POST", names.clone()), ("GET", format!("/{id}/files/changed.tsv"))] {
        assert_eq!(upload(&app, &bob, method, &path, Value::Null).await.0, 404, "someone else is told nothing");
    }
    let file = |path: &str| String::from_utf8(a.lock().unwrap().files[&format!("uploads/{id}/{path}")].clone()).unwrap();
    assert_eq!(file("report/wells.tsv"), "old wells.tsv", "nothing changes before that");

    // It stops half way. The next try finishes, and what is kept is the report as it was, not one that is half new.
    a.lock().unwrap().no_copy = Some(format!("uploads/{id}/report/reads.tsv"));
    assert_eq!(upload(&app, &ada, "POST", &names, Value::Null).await.0, 502);
    a.lock().unwrap().no_copy = None;
    assert_eq!(upload(&app, &ada, "GET", &format!("/{id}"), Value::Null).await.2["report_version"], version);
    let (one, two) = tokio::join!(upload(&app, &ada, "POST", &names, Value::Null), upload(&app, &ada, "POST", &names, Value::Null));
    let mut both = [one.0, two.0];
    both.sort();
    assert_eq!(both, [200, 409], "{} {}", one.2, two.2);
    let done = upload(&app, &ada, "GET", &format!("/{id}"), Value::Null).await.2;
    assert!(done["report_version"].as_i64() > Some(version) && done["new_names"].is_null(), "{done}");
    assert_eq!((&done["state"], &done["named_with"], &done["summary"]["reads"]), (&json!("done"), &json!("rule 2"), &json!(9)));
    for name in NAMED {
        assert_eq!((file(&format!("report/{name}")), file(&format!("report/before/{version}/{name}"))), (format!("new {name}"), format!("old {name}")));
    }
    assert_eq!(upload(&app, &ada, "GET", &format!("/{id}/files/changed.tsv"), Value::Null).await.0, 404);

    // The next look comes a month later. When it fails, a person is told, and it is tried a week after.
    const DAY: i64 = 24 * 60 * 60;
    keep(t + 29 * DAY).await;
    assert_eq!(a.lock().unwrap().started.len(), 2);
    keep(t + 31 * DAY).await;
    assert_eq!(a.lock().unwrap().started.len(), 3);
    let told = keep(t + 32 * DAY).await;
    assert!(told.len() == 1 && told[0].contains("did not work"), "a machine that said nothing: {told:?}");
    assert_eq!((keep(t + 33 * DAY).await.len(), a.lock().unwrap().started.len()), (0, 3));
    keep(t + 39 * DAY).await;
    assert_eq!(a.lock().unwrap().started.len(), 4);
}

#[tokio::test(flavor = "multi_thread")]
async fn a_look_offers_nothing_for_a_report_that_changed_meanwhile() {
    let (address, a) = amazon().await;
    let (services, own, folder) = keeping_names("late", &address);
    let own = Arc::new(own);
    let keep = |at: i64| { let own = own.clone(); async move { tokio::task::spawn_blocking(move || own.keep_names(at)).await.unwrap() } };
    let (app, [ada, ..]) = signed_in_to("upload-late", services);
    a_set(&folder, "2026-01-01", &[("M.seg", "one")]);
    let id = sent(&app, &a, &ada, a_pool()).await;
    upload(&app, &ada, "POST", &format!("/{id}/start"), Value::Null).await;
    machine_says(&a, &id, json!({"state": "done", "summary": {"reads": 9}}));
    let version = upload(&app, &ada, "GET", &format!("/{id}"), Value::Null).await.2["report_version"].as_i64().unwrap();
    let t = now();
    a.lock().unwrap().full = true;
    let told = keep(t).await;
    assert!(told.len() == 1 && told[0].contains("did not start"), "{told:?}");
    a.lock().unwrap().full = false;
    assert_eq!((keep(t + 60).await.len(), a.lock().unwrap().started.len()), (0, 1), "not every few minutes");
    keep(t + 8 * 24 * 60 * 60).await;
    let look = a.lock().unwrap().files.keys().filter_map(|k| k.strip_prefix("uploads/names-")?.strip_suffix("/job.json")).max().map(|k| format!("names-{k}")).unwrap();
    machine_says(&a, &id, json!({"state": "done", "at": version + 60, "summary": {"reads": 9}}));
    machine_says(&a, &look, json!({"state": "done", "at": t + 8 * 24 * 60 * 60 + 60, "summary": {id.as_str(): {"of": version, "changed": 3}}}));
    keep(t + 8 * 24 * 60 * 60 + 120).await;
    let look = upload(&app, &ada, "GET", &format!("/{id}"), Value::Null).await.2;
    assert!(look["new_names"].is_null() && look["report_version"] == version + 60, "{look}");
    assert_eq!(upload(&app, &ada, "POST", &format!("/{id}/names"), Value::Null).await.0, 409);
}

#[tokio::test(flavor = "multi_thread")]
async fn a_pool_can_fail_be_run_again_and_be_removed() {
    let (address, a) = amazon().await;
    let (app, [ada, ..]) = signed_in_to("upload-again", uploads("again", &address, "everyone"));
    let id = upload(&app, &ada, "POST", "", a_pool()).await.2["id"].as_str().unwrap().to_owned();
    for (name, body) in [("P1.01-A01-Oak 3.fastq", "@r\nA\n"), ("P1.02-B01-Empty.fastq.gz", "gz!")] {
        a.lock().unwrap().files.insert(format!("uploads/{id}/fastq/{name}"), body.into());
    }
    let (start, rerun, itself) = (format!("/{id}/start"), format!("/{id}/rerun"), format!("/{id}"));
    a.lock().unwrap().full = true;
    assert_eq!(upload(&app, &ada, "POST", &start, Value::Null).await.0, 502);
    a.lock().unwrap().full = false;
    // It can be started after that, and what an earlier start wrote is not taken for this one's.
    assert_eq!(upload(&app, &ada, "POST", &start, Value::Null).await.0, 200);
    machine_says(&a, &id, json!({"state": "failed", "message": "No reads"}));
    let look = upload(&app, &ada, "GET", &itself, Value::Null).await.2;
    assert_eq!((&look["state"], &look["message"]), (&json!("failed"), &json!("No reads")));
    tokio::time::sleep(Duration::from_millis(1100)).await;
    let (status, _, again) = upload(&app, &ada, "POST", &rerun, Value::Null).await;
    assert_eq!((status, &again["state"]), (200, &json!("waiting")), "{again}");
    assert_eq!(upload(&app, &ada, "DELETE", &itself, Value::Null).await.0, 409);
    // A machine that went silent.
    machine_says(&a, &id, json!({"state": "running", "at": now() - 6000}));
    assert_eq!(upload(&app, &ada, "GET", &itself, Value::Null).await.2["state"], "failed");
    assert_eq!(upload(&app, &ada, "DELETE", &itself, Value::Null).await.0, 200);
    assert!(a.lock().unwrap().files.is_empty());
    assert_eq!(upload(&app, &ada, "GET", &itself, Value::Null).await.0, 404);
}

#[tokio::test(flavor = "multi_thread")]
async fn uploads_say_what_is_wrong_before_anything_is_sent() {
    let (address, a) = amazon().await;
    let (app, [ada, _, admin]) = signed_in_to("upload-wrong", uploads("wrong", &address, "2"));
    assert_eq!(upload(&app, &ada, "POST", "", a_pool()).await.0, 403);
    assert_eq!(upload(&app, "", "GET", "", Value::Null).await.0, 401);
    for (at, value, code) in [("/title", json!(""), 400), ("/files", json!([]), 400), ("/files/0/name", json!("../x.fastq"), 400), ("/files/0/name", json!("x.txt"), 400), ("/files/0/bytes", json!(3u64 << 30), 400),
        ("/files/0/name", json!("other.fastq"), 422), ("/files/1/name", json!("p1.01-a01-oak 3.fastq"), 400), ("/sheet", json!("Name\nx\n"), 422)] {
        let mut ask = a_pool();
        *ask.pointer_mut(at).unwrap() = value.clone();
        let (status, _, why) = upload(&app, &admin, "POST", "", ask).await;
        assert_eq!(status, code, "{at} {value}: {why}");
    }
    assert!(a.lock().unwrap().files.is_empty());
    // Only the page that sends files may reach the storage.
    for (path, may) in [("/uploads", true), ("/downloads", false)] {
        let (status, headers, _) = ask_as(&app, &admin, "GET", path, "").await;
        assert_eq!((status, headers["content-security-policy"].to_str().unwrap().contains(&format!("connect-src 'self' {address};"))), (200, may), "{path}");
    }
    assert_ne!(ask(&app, "GET", "/uploads", "").await.0, 200);
    // Off, and the key of another server.
    let (off, [ada, ..]) = signed_in_to("upload-off", alone());
    assert_eq!(upload(&off, &ada, "GET", "", Value::Null).await.0, 503);
    let keys = Keys::from_env(|_| Some(format!("fungai:{}", hex(&Sha256::digest("k".repeat(40)))))).0;
    let (reader, _) = signed_in_to("upload-reader", Services { keys, ..uploads("reader", &address, "everyone") });
    let response = reader.oneshot(Request::builder().uri("/api/v1/uploads").header("authorization", format!("Bearer {}", "k".repeat(40))).body(Body::empty()).unwrap()).await.unwrap();
    assert_eq!(response.status(), 403);
}

/// The site with the keys of MycoMap.org and of another server, and their headers.
fn with_servers(name: &str, address: &str) -> (Router, [String; 3], [String; 2]) {
    let keys = ["m", "f"].map(|k| k.repeat(40));
    let known = format!("mycomap:{},fungai:{}", hex(&Sha256::digest(&keys[0])), hex(&Sha256::digest(&keys[1])));
    let (app, people) = signed_in_to(&format!("upload-{name}"), Services { keys: Keys::from_env(|_| Some(known.clone())).0, ..uploads(name, address, "") });
    (app, people, keys.map(|k| format!("Bearer {k}")))
}

fn a_run(run: &str, version: &str) -> Value {
    let mut ask = a_pool();
    ask["reference"] = json!({"run": run, "version": version});
    ask["title"] = json!(format!("Run {run}"));
    ask
}

/// Makes a pool with its files there.
async fn sent(app: &Router, a: &Mutex<Amazon>, who: &str, ask: Value) -> String {
    let (status, _, made) = upload(app, who, "POST", "", ask).await;
    assert_eq!(status, 200, "{made}");
    let id = made["id"].as_str().unwrap().to_owned();
    for (name, body) in [("P1.01-A01-Oak 3.fastq", "@r\nA\n"), ("P1.02-B01-Empty.fastq.gz", "gz!")] {
        a.lock().unwrap().files.insert(format!("uploads/{id}/fastq/{name}"), body.into());
    }
    id
}

#[tokio::test(flavor = "multi_thread")]
async fn mycomap_sends_runs_with_its_own_key() {
    let (address, a) = amazon().await;
    let (app, [_, bob, admin], [mycomap, other]) = with_servers("server", &address);
    assert_eq!(upload(&app, &other, "POST", "", a_run("7", "1")).await.0, 403);
    assert_eq!(upload(&app, &other, "GET", "", Value::Null).await.0, 403);
    assert_eq!(upload(&app, &mycomap, "POST", "", a_pool()).await.0, 400, "a server names its run");
    // The same reference gives the same pool, also when both come at once.
    let (one, two) = tokio::join!(upload(&app, &mycomap, "POST", "", a_run("7", "1")), upload(&app, &mycomap, "POST", "", a_run("7", "1")));
    assert_eq!((one.0, two.0, &one.2["id"]), (200, 200, &two.2["id"]));
    assert_ne!(one.2["existing"], two.2["existing"]);
    assert_eq!(a.lock().unwrap().files.len(), 1, "one sheet");
    let id = sent(&app, &a, &mycomap, a_run("7", "1")).await;
    assert_eq!(one.2["id"], id.as_str());
    let mut changed = a_run("7", "1");
    changed["files"][0]["bytes"] = json!(6);
    assert_eq!(upload(&app, &mycomap, "POST", "", changed).await.2["error"]["code"], "reference_used");
    let (status, _, started) = upload(&app, &mycomap, "POST", &format!("/{id}/start"), Value::Null).await;
    assert_eq!((status, &started["cost"]["checks"], &started["cost"]["dollars"]), (200, &json!(1), &Value::Null), "{started}");
    let job: Value = serde_json::from_slice(&a.lock().unwrap().files[&format!("uploads/{id}/job.json")]).unwrap();
    assert_eq!((&job["joins"], &job["replaces"]), (&json!(true), &Value::Null), "MycoMap.org's pools count before they are released");
    let again = upload(&app, &mycomap, "POST", "", a_run("7", "1")).await.2;
    assert_eq!((&again["state"], &again["to_send"], &again["existing"]), (&json!("waiting"), &json!([]), &json!(true)));
    machine_says(&a, &id, json!({"state": "done", "at": now() + 600, "summary": {"reads": 9}}));
    let done = upload(&app, &mycomap, "GET", &format!("/{id}"), Value::Null).await.2;
    assert_eq!((&done["summary"]["reads"], &done["cost"]["dollars"], &done["sent_by"], &done["reference"]), (&json!(9), &json!(0.15), &json!("MycoMap.org"), &json!({"run": "7", "version": "1"})), "{done}");
    assert_eq!(upload(&app, &mycomap, "GET", &format!("/{id}/report"), Value::Null).await.0, 302);

    // It opens only its own. Administrators see both, marked.
    let theirs = sent(&app, &a, &admin, a_pool()).await;
    for rest in ["", "/report"] {
        assert_eq!(upload(&app, &mycomap, "GET", &format!("/{theirs}{rest}"), Value::Null).await.0, 404);
    }
    assert_eq!(upload(&app, &mycomap, "GET", "", Value::Null).await.2["total"], 1);
    assert_eq!(upload(&app, &admin, "GET", "?sent_by=mycomap.org", Value::Null).await.2["uploads"][0]["id"], id.as_str());
    assert_eq!(upload(&app, &admin, "GET", "?sent_by=members", Value::Null).await.2["uploads"][0]["id"], theirs.as_str());
    assert_eq!(upload(&app, &bob, "GET", &format!("/{id}"), Value::Null).await.0, 403);

    // A new version replaces the old pool once it is done, not before.
    let mut newer = a_run("7", "2");
    newer["replaces"] = json!(theirs);
    assert_eq!(upload(&app, &mycomap, "POST", "", newer.clone()).await.0, 404);
    newer["replaces"] = json!(id);
    let second = sent(&app, &a, &mycomap, newer).await;
    upload(&app, &mycomap, "POST", &format!("/{second}/start"), Value::Null).await;
    assert_eq!(upload(&app, &mycomap, "GET", &format!("/{id}"), Value::Null).await.2["replaced_by"], Value::Null);
    machine_says(&a, &second, json!({"state": "done", "summary": {"reads": 8}}));

    // An administrator's release, passed on by MycoMap.org. Nobody has looked at the new version yet, and the old one can't be released any more.
    let (release, who) = (format!("/{second}/release"), json!({"administrator": "3", "name": "Cyd"}));
    let old = upload(&app, &mycomap, "POST", &format!("/{id}/release"), who.clone()).await;
    assert_eq!((old.0, &old.2["error"]["code"]), (409, &json!("replaced")), "{}", old.2);
    assert_eq!(upload(&app, &mycomap, "GET", &format!("/{id}"), Value::Null).await.2["replaced_by"], second.as_str());
    let mut third = a_run("7", "3");
    third["replaces"] = json!(id);
    assert_eq!(upload(&app, &mycomap, "POST", "", third).await.0, 409);
    for (wrong, code) in [(Value::Null, 400), (json!({"administrator": "3"}), 400), (json!({"administrator": "2", "name": "Bob"}), 403)] {
        assert_eq!(upload(&app, &mycomap, "POST", &release, wrong).await.0, code);
    }
    assert_eq!(upload(&app, &mycomap, "GET", &format!("/{second}"), Value::Null).await.2["release_asked"], Value::Null);
    let (status, _, released) = upload(&app, &mycomap, "POST", &release, who).await;
    assert!(status == 200 && released["release_asked"].is_string() && released["released_by"] == "Cyd" && released["public"] == false, "{released}");
    assert_eq!(upload(&app, &mycomap, "GET", "?released=yes", Value::Null).await.2["total"], 1);
}

#[tokio::test(flavor = "multi_thread")]
async fn starts_are_counted_for_each_sender_and_removing_gives_none_back() {
    let (address, a) = amazon().await;
    let (app, [.., admin], [mycomap, _]) = with_servers("limits", &address);
    for (who, most) in [(&admin, 10), (&mycomap, 30)] {
        for i in 0..=most {
            let id = sent(&app, &a, who, a_run(&i.to_string(), "1")).await;
            let (status, _, said) = upload(&app, who, "POST", &format!("/{id}/start"), Value::Null).await;
            assert_eq!(status, if i < most { 200 } else { 429 }, "{i} {said}");
            if i == 0 {
                machine_says(&a, &id, json!({"state": "failed"}));
                assert_eq!(upload(&app, who, "DELETE", &format!("/{id}"), Value::Null).await.0, 200);
            }
        }
    }
}

#[tokio::test(flavor = "multi_thread")]
async fn the_list_has_the_counts_and_can_be_searched() {
    let (address, a) = amazon().await;
    // A server that ran before had pools without the newer columns. One was done, and its machine was started 10 minutes before it said so.
    let services = uploads("list", &address, "");
    drop(services);
    let folder = std::env::temp_dir().join(format!("datamine-uploads-{}-list", std::process::id()));
    std::fs::remove_dir_all(&folder).unwrap();
    std::fs::create_dir_all(&folder).unwrap();
    let old = rusqlite::Connection::open(folder.join("uploads.sqlite")).unwrap();
    old.execute_batch("create table pool (id text primary key, owner text not null, title text not null, state text not null, made integer not null, started integer, run text not null default '', released integer, released_by text);
        create table file (pool text not null references pool on delete cascade, name text not null, bytes integer not null, primary key (pool, name)) without rowid;
        insert into pool values ('old', '3', 'Birches 100%', 'done', 1767225600, 1767225600, 'old-1', null, null);").unwrap();
    drop(old);
    a.lock().unwrap().files.insert("uploads/old/status.json".into(), br#"{"run": "old-1", "at": 1767226200, "state": "done", "summary": {"reads": 5}}"#.to_vec());
    let open = Uploads::from_env(|k| Some(match k {
        "DATAMINE_UPLOADS_BUCKET" => "b".into(),
        "DATAMINE_UPLOADS_KEY" | "DATAMINE_UPLOADS_SECRET" | "DATAMINE_UPLOADS_TEMPLATE" => "k".into(),
        "DATAMINE_UPLOADS_STORAGE" | "DATAMINE_UPLOADS_MACHINES" => address.clone(),
        "DATAMINE_UPLOADS_ADMINS" => "3".into(),
        "DATAMINE_ACCOUNT" => folder.to_str().unwrap().to_owned(),
        _ => return None,
    })).0;
    let (app, [.., admin]) = signed_in_to("upload-list", Services { uploads: open, ..alone() });
    let (running, failed) = (sent(&app, &a, &admin, a_pool()).await, sent(&app, &a, &admin, a_run("Elm", "1")).await);
    for id in [&running, &failed] {
        assert_eq!(upload(&app, &admin, "POST", &format!("/{id}/start"), Value::Null).await.0, 200);
    }
    machine_says(&a, &running, json!({"state": "running", "step": "Cutting the reads"}));
    machine_says(&a, &failed, json!({"state": "failed", "message": "No reads"}));
    let get = |q: &'static str| { let (app, admin) = (app.clone(), admin.clone()); async move { let r = upload(&app, &admin, "GET", q, Value::Null).await; assert_eq!(r.0, 200, "{q} {}", r.2); r.2 } };
    let all = get("").await;
    assert_eq!((&all["total"], all["uploads"].as_array().unwrap().len()), (&json!(3), 3));
    let last = &all["uploads"][2];
    assert_eq!((&last["id"], &last["summary"]["reads"], &last["cost"]["minutes"], &last["cost"]["dollars"]), (&json!("old"), &json!(5), &json!(10.0), &json!(0.15)), "{last}");
    // What is kept is told without the storage.
    a.lock().unwrap().files.remove("uploads/old/status.json");
    for (q, titles) in [("?state=done", vec!["old"]), ("?state=checking", vec![running.as_str()]), ("?state=failed", vec![failed.as_str()]), ("?state=uploading", vec![]), ("?q=BIRCH", vec!["old"]), ("?q=100%25", vec!["old"]), ("?q=_", vec![]),
        ("?q=elm&released=no", vec![failed.as_str()]), ("?run=Elm", vec![failed.as_str()]), ("?released=yes", vec![]), ("?to=2026-01-01", vec!["old"]), ("?from=2026-01-01&to=2026-01-01", vec!["old"]), ("?to=2025-12-31", vec![]), ("?limit=1&offset=2", vec!["old"])] {
        let found = get(q).await;
        assert_eq!(found["uploads"].as_array().unwrap().iter().map(|u| u["id"].as_str().unwrap()).collect::<Vec<_>>(), titles, "{q}");
    }
    assert_eq!(get("?state=done").await["uploads"][0]["summary"]["reads"], 5);
    assert_eq!(get("?limit=1").await["total"], 3);
    for q in ["?state=gone", "?released=maybe", "?from=yesterday", "?limit=0", "?limit=101", "?titel=x", "?sent_by=me"] {
        assert_eq!(upload(&app, &admin, "GET", q, Value::Null).await.0, 400, "{q}");
    }
}

/// The specimens of an edition with both halves of ITS, as site/edition/update_specimens.py leaves them: MM number, observation, marks, flags, ITS1 and ITS2.
type Half<'a> = Option<(&'a str, u8)>;
fn with_halves(folder: &Path, records: &[(&str, &str, u8, &str, Half, Half)]) {
    let db = rusqlite::Connection::open(folder.join("datamine.sqlite")).unwrap();
    db.execute_batch("delete from sequence where collection = 0; delete from record; delete from link; delete from marks").unwrap();
    for (n, (id, observation, marks, flags, ..)) in records.iter().enumerate() {
        let mut facts = json!({"id": id, "source": "mycomap", "name": "Psathyrella candolleana", "genus": "Psathyrella", "observation": observation, "url": format!("https://www.inaturalist.org/observations/{}", observation.trim_start_matches("inat:")), "marks": marks});
        if !flags.is_empty() {
            facts["flags"] = (*flags).into();
        }
        db.execute("insert into record values (?, ?, ?)", rusqlite::params![n, id, facts.to_string()]).unwrap();
    }
    for region in [1, 2] {
        let list: Vec<(usize, &str, u8)> = records.iter().enumerate().filter_map(|(n, r)| if region == 1 { r.4 } else { r.5 }.map(|(b, open)| (n, b, open))).collect();
        let (made, numbers) = segment::build(&list.iter().map(|x| (dna::parse(x.1.as_bytes()).unwrap(), x.2)).collect::<Vec<_>>(), true).unwrap();
        std::fs::write(folder.join(format!("vouchers.ITS{region}.seg")), made).unwrap();
        for ((record, bases, open), number) in list.iter().zip(&numbers) {
            db.execute("insert or ignore into sequence values (?, ?, 0, ?, ?)", rusqlite::params![identify(bases).to_vec(), region, number, open]).unwrap();
            db.execute("insert into link values (?, ?, ?)", rusqlite::params![region, number, record]).unwrap();
            db.execute("insert into marks values (?1, ?2, ?3) on conflict do update set marks = marks | ?3", rusqlite::params![region, number, records[*record].2]).unwrap();
        }
    }
    let count = |t: &str| db.query_row(&format!("select count(*) from {t}"), [], |r| r.get::<_, i64>(0)).unwrap();
    let counts = [("sequence", count("sequence")), ("record", count("record"))];
    drop(db);
    list_again(folder, &["vouchers.ITS1.seg", "vouchers.ITS2.seg", "datamine.sqlite"], &counts);
}

fn list_again(folder: &Path, files: &[&str], counts: &[(&str, i64)]) {
    let mut manifest: Value = serde_json::from_slice(&std::fs::read(folder.join("manifest.json")).unwrap()).unwrap();
    for f in files {
        manifest["files"][f] = json!({"sha256": hex(&Sha256::digest(std::fs::read(folder.join(f)).unwrap()))});
    }
    for (name, n) in counts {
        manifest["counts"][name] = (*n).into();
    }
    std::fs::write(folder.join("manifest.json"), manifest.to_string()).unwrap();
}

/// What MycoMap set aside, the way site/edition/set_aside.py writes it: whole ITS2 sequences.
fn with_set_aside(folder: &Path, records: &[(&str, &str, Value)]) {
    let script = include_str!("../../edition/set_aside.py");
    let db = rusqlite::Connection::open(folder.join("aside.sqlite")).unwrap();
    db.execute_batch(script.split("SCHEMA = \"\"\"").nth(1).unwrap().split("\"\"\"").next().unwrap()).unwrap();
    let (made, numbers) = segment::build(&records.iter().map(|r| (dna::parse(r.1.as_bytes()).unwrap(), 0)).collect::<Vec<_>>(), true).unwrap();
    std::fs::write(folder.join("aside.ITS2.seg"), made).unwrap();
    std::fs::write(folder.join("aside.ITS1.seg"), segment::build(&[], true).unwrap().0).unwrap();
    for (n, (id, bases, facts)) in records.iter().enumerate() {
        let mut facts = facts.clone();
        facts["id"] = (*id).into();
        db.execute("insert into record values (?, ?, ?)", rusqlite::params![n, id, facts.to_string()]).unwrap();
        db.execute("insert or ignore into sequence values (?, 2, ?, 0)", rusqlite::params![identify(bases).to_vec(), numbers[n]]).unwrap();
        db.execute("insert into link values (2, ?, ?)", rusqlite::params![numbers[n], n]).unwrap();
    }
    drop(db);
    list_again(folder, &["aside.sqlite", "aside.ITS1.seg", "aside.ITS2.seg"], &[]);
}

const GOOD: u8 = 9; // validated and named

#[tokio::test]
async fn an_its1_lists_the_its2_read_with_it_and_how_strong_that_is_both_ways() {
    let (a, b, d, e) = (bases(31, 150), bases(32, 150), bases(33, 150), bases(34, 150));
    let (a1, b1, c1, e1) = (bases(41, 180), bases(42, 180), bases(43, 180), bases(44, 180));
    let (a2, mixed, cut) = (change(&a1, 50), format!("{}R{}", &b1[..90], &b1[91..]), bases(45, 180));
    fn whole(s: &str) -> Half<'_> { Some((s, 0)) }
    let folder = edition("halves");
    with_halves(&folder, &[
        ("MM11", "inat:1", GOOD, "", whole(&a), whole(&a1)), ("MM12", "inat:1", GOOD, "low", whole(&a), whole(&a1)), ("MM13", "inat:2", GOOD, "", whole(&a), whole(&a1)),
        ("MM14", "inat:3", GOOD, "", whole(&a), whole(&a2)),
        ("MM15", "inat:4", GOOD, "", whole(&b), whole(&b1)), ("MM16", "inat:5", GOOD, "", whole(&b), whole(&b1)), ("MM17", "inat:6", GOOD, "", whole(&a), whole(&b1)),
        ("MM18", "inat:7", 0, "", whole(&a), whole(&c1)), ("MM19", "inat:8", GOOD, "wrong", whole(&a), whole(&c1)), ("MM20", "inat:9", GOOD, "contaminant,low", whole(&a), whole(&c1)),
        ("MM21", "inat:10", GOOD, "", whole(&d), Some((&cut, 2))), ("MM22", "inat:11", 0, "", whole(&e), whole(&e1)), ("MM23", "inat:12", GOOD, "", whole(&b), whole(&mixed)),
    ]);
    Edition::open(&folder).unwrap().check(None).unwrap();
    let app = site_at(&folder, "open");
    let page = async |bases: &str| json_of(&app, &format!("/api/v1/sequences/{}", short(bases))).await.1;
    let of = |linked: &Value, bases: &str| linked["partners"].as_array().unwrap().iter().find(|p| p["id"] == hex(&identify(bases))).cloned().unwrap_or(Value::Null);

    let linked = page(&a).await["linked"].clone();
    assert_eq!((&linked["region"], &linked["total"], &linked["why_none"], &linked["set_aside"]), (&json!("ITS2"), &json!(3), &Value::Null, &Value::Null));
    assert_eq!(linked["sources"]["mycomap"], json!({"specimens": 4, "specimens_with_this": 4, "left_out": 3}), "not validated, non-target and wrong ones count for nothing");
    let first = &linked["partners"][0];
    assert_eq!((&first["id"], &first["weak"], &first["names"]), (&json!(hex(&identify(&a1))), &json!(false), &json!([["Psathyrella candolleana", 2]])), "the strongest is first");
    let counts = |p: &Value| { let m = &p["sources"]["mycomap"]; [&m["specimens"], &m["of_this"], &m["of_partner"], &m["record_count"]].map(|n| n.as_i64().unwrap()) };
    assert_eq!(counts(first), [2, 4, 2, 3], "two sequences of one specimen are one find");
    let records: Vec<_> = first["sources"]["mycomap"]["records"].as_array().unwrap().iter().map(|r| (r["id"].as_str().unwrap(), r["flags"].as_str())).collect();
    assert_eq!(records, [("MM11", None), ("MM12", Some("low")), ("MM13", None)], "a flag that isn't about whose DNA it is stays with the sequence");
    let (near, joined) = (of(&linked, &a2), of(&linked, &b1));
    assert_eq!((counts(&near), &near["weak"], &near["possible_join"], &near["all_differences"]), ([1, 4, 1, 1], &json!(true), &Value::Null, &json!(1)), "a rare link is shown as weak, and nothing else is known of its other half");
    assert_eq!((counts(&joined), &joined["weak"], &joined["possible_join"], &joined["all_differences"]), ([1, 4, 3, 1], &json!(true), &json!(true), &Value::Null), "neither half is like any other partner of the other");
    assert_eq!(of(&linked, &c1), Value::Null);

    let back = page(&a1).await["linked"].clone();
    assert_eq!((&back["region"], &back["total"], counts(&back["partners"][0])), (&json!("ITS1"), &json!(1), [2, 2, 4, 3]), "the same link seen from its ITS2, and b, which a shares an ITS2 with, is not chained to it");
    let other = page(&b).await["linked"].clone();
    assert_eq!((&other["total"], &other["total_unmixed"], &of(&other, &mixed)["mixed"]), (&json!(2), &json!(1), &json!(true)), "a consensus with mixed letters is not one real copy");

    for (bases, why, left) in [(&d, "no_full_length", 0), (&e, "left_out", 1), (&cut, "partial", 0), (&sequences().shared, "no_specimen", 0)] {
        let linked = page(bases).await["linked"].clone();
        assert_eq!((&linked["why_none"], &linked["total"], &linked["sources"]["mycomap"]["left_out"]), (&json!(why), &json!(0), &json!(left)));
    }
}

#[tokio::test]
async fn what_mycomap_set_aside_counts_for_nothing_and_is_searched_unless_it_was_read_once() {
    let (s, x, z, own) = (sequences(), bases(51, 180), bases(52, 180), bases(53, 180));
    let folder = edition("set-aside");
    with_halves(&folder, &[("MM13", "inat:2", GOOD, "", None, Some((&own, 0)))]);
    let without = site_at(&folder, "open");
    let of = |b: &str| format!("/api/v1/sequences/{}", short(b));
    let before = json_of(&without, &of(&own)).await.1;
    assert_eq!((&before["set_aside"], json_of(&without, &of(&x)).await.0), (&Value::Null, 404));

    let filed = |relation: &str, reasons: Value| json!({"relation": relation, "reasons": reasons, "observation": "inat:5", "observation_url": "https://www.inaturalist.org/observations/5", "run": "Run162", "reads": 7});
    let (once, twice, uncounted) = (bases(54, 180), bases(55, 180), bases(56, 180));
    let (mut single, mut unsaid) = (filed("filed under", json!(["few reads"])), filed("filed under", json!([])));
    single["reads"] = 1.into();
    unsaid["reads"].take();
    with_set_aside(&folder, &[("MM901", &own, filed("was filed under", json!(["wrong specimen"]))), ("MM902", &x, filed("found with", json!(["non-target"]))), ("MM13", &z, filed("filed under", json!([]))),
        ("MM903", &s.shared, filed("filed under", json!(["few reads"]))), ("MM904", &once, single.clone()), ("MM905", &twice, single.clone()), ("MM906", &twice, single), ("MM907", &uncounted, unsaid)]);
    Edition::open(&folder).unwrap().check(None).unwrap();
    let app = site_at(&folder, "open");

    let page = json_of(&app, &of(&own)).await.1;
    assert_eq!((&page["set_aside"]["total"], &page["set_aside"]["records"][0]["id"], &page["set_aside"]["records"][0]["same_dna_on"][0]["observation"]), (&json!(1), &json!("MM901"), &json!("inat:2")), "where the DNA may have come from");
    assert_eq!(page["only_set_aside"], false);
    let rest = |v: &Value| { let mut v = v.clone(); v["set_aside"].take(); v };
    assert_eq!(rest(&page), rest(&before), "nothing else on the page changes");
    let public = json_of(&app, &of(&s.shared)).await.1;
    assert_eq!((&public["counts"]["samples"], &public["vouchers"], &public["set_aside"]["total"]), (&json!(3), &json!([]), &json!(1)));

    let (status, page) = json_of(&app, &of(&x)).await;
    assert_eq!((status, &page["only_set_aside"], &page["bases"], &page["vouchers"], &page["counts"]["samples"], &page["linked"]["total"]), (200, &json!(true), &json!(x), &json!([]), &json!(0), &json!(0)));
    assert_eq!((&page["set_aside"]["records"][0]["relation"], &page["set_aside"]["records"][0]["same_dna_on"]), (&json!("found with"), &Value::Null));
    assert_eq!(json_of(&app, &of(&z)).await.0, 404, "one that is a specimen's sequence again is not set aside any more");
    assert_eq!(json_of(&app, "/api/v1/vouchers/MM902/matches").await.0, 404);

    let search = async |more: Value| {
        let mut ask = json!({"sequences": x});
        ask.as_object_mut().unwrap().extend(more.as_object().unwrap().clone());
        ask_json(&app, "/api/v1/search", &ask).await
    };
    let pieces = |v: &Value| v["results"][0]["pieces"].as_array().unwrap().iter().find(|p| p["region"] == "ITS2").unwrap().clone();
    let (_, _, usual) = search(json!({})).await;
    let (piece, hit) = (pieces(&usual), pieces(&usual)["matches"][0].clone());
    assert_eq!((&piece["total"], &hit["id"], &hit["samples"], &hit["vouchers"]), (&json!(1), &json!(hex(&identify(&x))), &json!(0), &json!([])), "a search finds what was read more than once, as no sample's and no specimen's");
    assert_eq!((&hit["set_aside"]["total"], &hit["set_aside"]["records"][0]["id"], &hit["set_aside"]["records"][0]["observation_url"]), (&json!(1), &json!("MM902"), &json!("https://www.inaturalist.org/observations/5")), "with the way to its specimen");
    assert!(piece["set_aside"].is_null() && piece["within"][0]["samples"] == 0);
    let (_, _, there) = search(json!({"state": "Ohio", "set_aside": "show"})).await;
    assert_eq!((&pieces(&there)["total"], &pieces(&there)["set_aside"]["matches"][0]["records"][0]["id"]), (&json!(0), &json!("MM902")), "it has no place, so a search in one place lists it only when asked");
    // The same bases on a specimen are one match, and one that was read once or came back is none.
    for (bases, id, total) in [(&own, "MM901", 1), (&s.shared, "MM903", 1), (&once, "MM904", 0), (&z, "MM13", 0)] {
        let (_, _, found) = search(json!({"sequences": bases, "set_aside": "show"})).await;
        let same: Vec<Value> = pieces(&found)["matches"].as_array().unwrap().iter().filter(|m| m["differences"] == 0).cloned().collect();
        assert_eq!(same.len(), total, "{id}");
        assert!(same.iter().all(|m| m["set_aside"]["records"][0]["id"] == id), "{id}");
        assert_eq!(pieces(&found)["set_aside"].to_string().contains(id), id == "MM904", "{id}: single reads are in the list apart, and what is among the matches isn't there twice");
    }
    let (_, _, found) = search(json!({"sequences": twice})).await;
    assert_eq!(pieces(&found)["matches"][0]["set_aside"]["total"], 2, "two single reads with the same bases are not a single one");
    let (_, _, found) = search(json!({"sequences": uncounted})).await;
    assert_eq!(pieces(&found)["total"], 1, "nor is one that doesn't say how often it was read");
    assert_eq!(search(json!({"set_aside": "yes"})).await.0, 400);
}

/// GenBank, the way site/edition/from_genbank.py writes it: accession, kind, the MycoMap specimen that it is of, ITS1 and ITS2.
fn with_genbank(folder: &Path, stem: &str, records: &[(&str, &str, &str, Half, Half)]) {
    let script = include_str!("../../edition/from_genbank.py");
    let db = rusqlite::Connection::open(folder.join(format!("{stem}.sqlite"))).unwrap();
    db.execute_batch(script.split("SCHEMA = \"\"\"").nth(1).unwrap().split("\"\"\"").next().unwrap()).unwrap();
    db.execute_batch("create temp table said (record int, environmental bool, joined bool, name text, find text, named bool, typed bool)").unwrap();
    let written = |id: &str| if id == "AA3" { "Psathyrella oldname" } else { "Psathyrella of someone" };
    for (n, (id, kind, specimen, ..)) in records.iter().enumerate() {
        let mut facts = json!({"id": id, "name": written(id), "url": format!("https://www.ncbi.nlm.nih.gov/nuccore/{id}"), "kind": kind.split(' ').next(), "country": "Italy"});
        if !specimen.is_empty() {
            facts["specimen"] = (*specimen).into();
            facts["mycomap"] = format!("MM1{}", specimen.trim_start_matches("inat:")).into();
        }
        db.execute("insert into record values (?, ?, ?)", rusqlite::params![n, id, facts.to_string()]).unwrap();
        // A type is written "specimen type", and two records of one voucher as "specimen" with its number after a space.
        let (kind, of) = kind.split_once(' ').unwrap_or((kind, id));
        let find = if specimen.is_empty() { of } else { specimen };
        db.execute("insert into said values (?, ?, ?, ?, ?, ?, ?)", rusqlite::params![n, kind == "environmental", !specimen.is_empty(), written(id).to_lowercase(), find, kind == "specimen", of == "type"]).unwrap();
    }
    for region in [1, 2] {
        let list: Vec<(usize, &str, u8)> = records.iter().enumerate().filter_map(|(n, r)| if region == 1 { r.3 } else { r.4 }.map(|(b, open)| (n, b, open))).collect();
        let (made, numbers) = segment::build(&list.iter().map(|x| (dna::parse(x.1.as_bytes()).unwrap(), x.2)).collect::<Vec<_>>(), true).unwrap();
        std::fs::write(folder.join(format!("{stem}.ITS{region}.seg")), made).unwrap();
        for ((record, bases, open), number) in list.iter().zip(&numbers) {
            db.execute("insert or ignore into sequence values (?, ?, ?, ?)", rusqlite::params![identify(bases).to_vec(), region, number, open]).unwrap();
            db.execute("insert into link values (?, ?, ?)", rusqlite::params![region, number, record]).unwrap();
        }
    }
    db.execute_batch("create temp view listing as select s.region, s.number, open_ends, record, environmental, joined, find, named, typed from link join sequence s using (region, number) join said using (record);
        create temp view together as select a.number as one, b.number as two, record, a.environmental, a.joined, a.find, a.named, a.typed from listing a join listing b using (record) where a.region = 1 and b.region = 2 and a.open_ends = 0 and b.open_ends = 0;
        insert into pair select one, two, sum(not environmental), sum(environmental), sum(joined),
            count(distinct find) filter (where not environmental), count(distinct find) filter (where named), count(distinct find) filter (where typed) from together group by 1, 2;
        insert into held select region, number, sum(not environmental), sum(environmental), sum(not environmental and open_ends = 0 and record in (select record from together)),
            sum(environmental and open_ends = 0 and record in (select record from together)), count(distinct find) filter (where not environmental and open_ends = 0 and record in (select record from together)),
            count(distinct find) filter (where named and open_ends = 0 and record in (select record from together)), count(distinct find) filter (where typed and open_ends = 0 and record in (select record from together)) from listing group by 1, 2;
        insert into name select row_number() over (order by name) - 1, name, count(*), sum(environmental) from said group by name;
        insert into named select n.number, record from said join name n using (name);").unwrap();
    drop(db);
    list_again(folder, &[&format!("{stem}.sqlite"), &format!("{stem}.ITS1.seg"), &format!("{stem}.ITS2.seg")], &[]);
}

#[tokio::test(flavor = "multi_thread")]
async fn genbanks_records_have_the_current_names_of_mycomaps_private_list_too() {
    let (address, a) = amazon().await;
    let (one, two) = (bases(61, 150), bases(62, 150));
    let folder = edition("longer-names");
    with_genbank(&folder, "genbank", &[("AA1", "specimen", "", Some((&one, 0)), None), ("AA3", "culture", "", Some((&two, 0)), None)]);
    std::fs::write(folder.join("pages/synonymy.json"), json!({"as_of": "", "names": {"psathyrella oldname": ["Newgenus oldname"]}}).to_string()).unwrap();
    list_again(&folder, &["pages/synonymy.json"], &[]);
    let services = uploads("longer-names", &address, "everyone");
    let list = |names: Value| json!({"taxonomy_of": "today", "names": names, "genera": {}});
    let names = json!([["Psathyrella 'of Someone'", "Privatus someonei"], ["Psathyrella oldname", "Privatus other"], ["Privatus same", "Privatus Same"]]);
    a.lock().unwrap().names = Some(list(names.clone()).to_string());
    let services = tokio::task::spawn_blocking(move || {
        assert!(services.uploads.names_in_use(false).is_none(), "none is kept yet");
        assert_eq!(services.uploads.names_in_use(true).unwrap()["names"], names);
        services
    }).await.unwrap();
    a.lock().unwrap().names = None;
    // The site starts with the list that it kept.
    let (access, _) = Access::from_env(|k| (k == "DATAMINE_ACCESS").then(|| "open".to_owned()));
    let app = site::router(Edition::open(&folder).unwrap(), services, access, Path::new(WEB)).unwrap();
    let current = async |bases: &str| json_of(&app, &format!("/api/v1/sequences/{}", short(bases))).await.1["genbank"]["listed"][0]["current"].clone();
    assert_eq!(current(&one).await, json!({"names": ["Privatus someonei"], "by": "list"}));
    assert_eq!(current(&two).await, json!({"names": ["Newgenus oldname"], "by": "list"}), "the published list goes first");
    for (name, total) in [("Privatus+someonei", 1), ("Privatus", 1), ("Psathyrella+of+someone", 1), ("Newgenus", 1), ("Privatus+other", 0)] {
        assert_eq!(json_of(&app, &format!("/api/v1/genbank?name={name}")).await.1["total"], total, "{name}");
    }
    // The list itself is private: no file of the site has it.
    assert!(!ask(&app, "GET", "/data/synonymy.json", "").await.2.contains("rivatus"));
    assert_eq!(ask(&app, "GET", "/data/taxonomy.json", "").await.0, 404);
}

#[tokio::test]
async fn genbank_is_a_source_of_its_own_and_its_links_are_counted_apart() {
    let (a, b, d, only) = (bases(61, 150), bases(62, 150), bases(63, 150), bases(64, 150));
    let (a1, b1, c1, d1, in_set) = (bases(71, 180), bases(72, 180), bases(73, 180), bases(74, 180), bases(75, 180));
    let shared = sequences().shared;
    fn whole(s: &str) -> Half<'_> { Some((s, 0)) }
    let folder = edition("genbank");
    with_halves(&folder, &[("MM11", "inat:1", GOOD, "", whole(&a), whole(&a1)), ("MM12", "inat:2", GOOD, "", whole(&d), whole(&d1))]);
    let without = site_at(&folder, "open");
    let of = |b: &str| format!("/api/v1/sequences/{}", short(b));
    let before = [json_of(&without, &of(&a)).await.1, json_of(&without, &of(&shared)).await.1];
    assert!(before.iter().all(|p| p["genbank"].is_null() && p["linked"]["sources"]["genbank"].is_null()));
    with_genbank(&folder, "genbank", &[
        ("AA1", "specimen", "inat:1", whole(&a), whole(&a1)), ("AA2", "specimen", "", whole(&a), whole(&b1)), ("AA3", "culture", "", whole(&a), whole(&b1)), ("AA4", "unsaid", "", whole(&only), whole(&b1)),
        ("AA5", "unsaid", "", whole(&b), None), ("AA6", "specimen", "inat:2", whole(&d), whole(&d1)), ("AA7", "unsaid", "", None, whole(&shared)),
        ("AA8", "environmental", "", whole(&a), whole(&c1)), ("AA9", "environmental", "", Some((&only[..100], 2)), whole(&c1)),
    ]);
    with_genbank(&folder, "genbank-sets", &[("KAAA00000000", "set", "", None, whole(&in_set)), ("KAAB00000000", "set", "", None, whole(&a1))]);
    let names = json!({"as_of": "2026-12-27", "names": {"psathyrella oldname": ["Newgenus oldname"], "coprinus oldname": ["Newgenus oldname"], "psathyrella of someone": ["Psathyrella sp. 'Of Someone'"]}});
    std::fs::write(folder.join("pages/synonymy.json"), names.to_string()).unwrap();
    list_again(&folder, &["pages/synonymy.json"], &[]);
    Edition::open(&folder).unwrap().check(None).unwrap();
    let app = site_at(&folder, "open");
    let page = async |b: &str| json_of(&app, &of(b)).await.1;
    let ids = |list: &Value| list.as_array().unwrap().iter().map(|r| r["id"].as_str().unwrap().to_owned()).collect::<Vec<_>>();

    // What was there stays as it was.
    let now = [page(&a).await, page(&shared).await];
    for (now, before) in now.iter().zip(&before) {
        for part in ["counts", "vouchers", "nearest_vouchers", "nearest_type", "samples", "checks"] {
            assert_eq!(now[part], before[part], "{part}");
        }
        assert_eq!(now["only_genbank"], false);
    }
    assert_eq!((&now[1]["genbank"]["records"], ids(&now[1]["genbank"]["listed"])), (&json!(1), vec!["AA7".into()]));
    let on = &now[0]["genbank"];
    assert_eq!((&on["records"], &on["environmental"], ids(&on["listed"])), (&json!(3), &json!(1), ["AA1", "AA2", "AA3", "AA8"].map(String::from).to_vec()));

    // What MycoMap calls it now stands beside the submitter's name: the specimen's own name first, or else what the list of earlier names says.
    let named = |n: usize| (on["listed"][n]["name"].as_str().unwrap(), on["listed"][n]["current"].clone());
    assert_eq!(named(0), ("Psathyrella of someone", json!({"names": ["Psathyrella candolleana"], "by": "specimen"})));
    assert_eq!(named(2), ("Psathyrella oldname", json!({"names": ["Newgenus oldname"], "by": "list"})));
    let filed = async |name: &str| { let v = json_of(&app, &format!("/api/v1/genbank?name={name}")).await.1; (v["total"].as_i64().unwrap(), v["records"].as_array().unwrap().iter().map(|r| r["id"].as_str().unwrap().to_owned()).collect::<Vec<_>>()) };
    for name in ["newgenus+oldname", "Psathyrella%20oldname", "Coprinus+oldname", "Newgenus"] {
        assert_eq!(filed(name).await, (1, vec!["AA3".to_owned()]), "{name}: an old name and the current one find the same records");
    }
    assert_eq!((filed("Psathyrella").await.0, filed("Psath").await.0), (9, 0), "a genus has all its species, and half a word is no name");
    let (_, rows) = json_of(&app, "/api/v1/genbank?name=newgenus&limit=1").await;
    assert_eq!((&rows["records"][0]["ITS1"], &rows["records"][0]["ITS2"]), (&json!([hex(&identify(&a))]), &json!([hex(&identify(&b1))])));
    let table = ask(&app, "GET", "/api/v1/genbank?name=newgenus&format=tsv", "").await.2;
    assert!(table.lines().nth(1).unwrap().starts_with("AA3\tPsathyrella oldname\tNewgenus oldname\t"), "{table}");
    assert_eq!((json_of(&app, "/api/v1/genbank").await.0, json_of(&without, "/api/v1/genbank?name=Agaricus").await.0), (400, 404));

    // Its links stand beside MycoMap's, never added to them.
    let linked = &now[0]["linked"];
    assert_eq!((&linked["total"], &linked["sources"]), (&json!(3), &json!({"mycomap": {"specimens": 1, "specimens_with_this": 1, "left_out": 0}, "genbank": {"records": 3, "records_with_this": 3, "environmental": 1, "environmental_with_this": 1, "specimens": 2, "types": 0}})));
    let partners: Vec<_> = linked["partners"].as_array().unwrap().iter().map(|p| (p["id"].as_str().unwrap().to_owned(), p["weak"].clone())).collect();
    let (id1, id2, id3) = (hex(&identify(&b1)), hex(&identify(&a1)), hex(&identify(&c1)));
    assert_eq!(partners, [(id1, json!(false)), (id2, json!(true)), (id3, json!(true))], "the specimen of AA1 is that of MM11, so that link is of one specimen");
    let found = |n: usize| { let g = &linked["partners"][n]["sources"]["genbank"]; (["record_count", "of_this", "of_partner", "environmental", "on_mycomap"].map(|k| g[k].as_i64().unwrap()), ids(&g["records"])) };
    assert_eq!(found(0), ([2, 3, 3, 0, 0], vec!["AA2".into(), "AA3".into()]));
    assert_eq!(found(1), ([1, 3, 1, 0, 1], vec!["AA1".into()]));
    assert_eq!(found(2), ([0, 3, 0, 1, 0], vec!["AA8".into()]), "AA9 stops inside its ITS1 and links nothing");
    assert_eq!((&linked["partners"][0]["sources"]["mycomap"]["specimens"], &linked["partners"][0]["names"]), (&json!(0), &json!([])), "a submitter's name names nothing");
    assert_eq!((page(&d).await["linked"]["partners"][0]["weak"].clone(), page(&b).await["linked"]["why_none"].clone()), (json!(false), json!("no_specimen")));

    // What only GenBank has gets a page too, a cut-off one as well.
    let (new, cut, set) = (page(&only).await, page(&only[..100]).await, page(&in_set).await);
    assert_eq!((&new["only_genbank"], &new["counts"]["samples"], &new["vouchers"], &new["bases"], &new["linked"]["total"]), (&json!(true), &json!(0), &json!([]), &json!(only), &json!(1)));
    assert_eq!((&cut["complete"], &cut["genbank"]["environmental"], &cut["genbank"]["listed"][0]["complete"], &cut["linked"]["why_none"]), (&json!(false), &json!(1), &json!(false), &json!("partial")));
    assert_eq!((&set["only_genbank"], &set["genbank"]["records"], &set["genbank"]["sets"]["total"], &set["linked"]["total"]), (&json!(true), &json!(0), &json!(1), &json!(0)));

    // A search has a list of its own for it, and only when asked.
    let search = async |more: Value| {
        let mut ask = json!({"sequences": change(&a1, 50)});
        ask.as_object_mut().unwrap().extend(more.as_object().unwrap().clone());
        ask_json(&app, "/api/v1/search", &ask).await
    };
    let of_its2 = |v: &Value| v["results"][0]["pieces"].as_array().unwrap().iter().find(|p| p["region"] == "ITS2").unwrap().clone();
    let (_, _, usual) = search(json!({})).await;
    assert_eq!((&of_its2(&usual)["genbank"], &of_its2(&usual)["total"]), (&Value::Null, &json!(1)));
    for more in [json!({"genbank": "show"}), json!({"genbank": "show", "state": "Ohio"})] {
        let near = of_its2(&search(more).await.2)["genbank"].clone();
        let m = &near["matches"][0];
        assert_eq!((&near["total"], &m["id"], &m["differences"], &m["record_count"], &m["sets"], &m["in_samples"]), (&json!(1), &json!(hex(&identify(&a1))), &json!(1), &json!(1), &json!(1), &json!(false)));
    }
    assert_eq!(search(json!({"genbank": "yes"})).await.0, 400);
}

#[tokio::test]
async fn genbanks_specimens_and_types_are_counted_once_in_a_link() {
    let (a, b1, c1, d1) = (bases(61, 150), bases(72, 180), bases(73, 180), bases(74, 180));
    fn whole(s: &str) -> Half<'_> { Some((s, 0)) }
    let folder = edition("genbank-specimens");
    with_genbank(&folder, "genbank", &[
        ("BB1", "specimen type", "", whole(&a), whole(&c1)), ("BB2", "culture", "", whole(&a), whole(&c1)),
        ("BB3", "specimen X12", "", whole(&a), whole(&b1)), ("BB4", "specimen X12", "", whole(&a), whole(&b1)), ("BB5", "specimen X12", "", whole(&a), whole(&b1)),
        ("BB6", "culture", "", whole(&a), whole(&d1)), ("BB7", "culture", "", whole(&a), whole(&d1)),
    ]);
    let linked = async |folder: &Path| json_of(&site_at(folder, "open"), &format!("/api/v1/sequences/{}", short(&a))).await.1["linked"].clone();
    let told = |x: &Value| x["partners"].as_array().unwrap().iter().map(|p| {
        let g = &p["sources"]["genbank"];
        (p["id"].as_str().unwrap().to_owned(), p["weak"].as_bool().unwrap(), ["record_count", "specimens", "types", "specimens_of_this", "specimens_of_partner"].map(|k| g[k].as_i64()))
    }).collect::<Vec<_>>();
    let id = |b: &str| hex(&identify(b));
    let now = linked(&folder).await;
    assert_eq!(told(&now), [(id(&c1), false, [2, 1, 1, 2, 1].map(Some)), (id(&d1), false, [2, 0, 0, 2, 0].map(Some)), (id(&b1), true, [3, 1, 0, 2, 1].map(Some))],
        "three records of one voucher are one find, so weaker than two cultures, and of equal links the one with a type comes first");
    assert_eq!((&now["sources"]["genbank"]["records"], &now["sources"]["genbank"]["specimens"], &now["sources"]["genbank"]["types"]), (&json!(7), &json!(2), &json!(1)));

    // The files of 2026-12-28 don't say what the records are of. They stay readable, and each record stands for itself.
    let db = rusqlite::Connection::open(folder.join("genbank.sqlite")).unwrap();
    for (table, column) in [("pair", "finds"), ("pair", "specimens"), ("pair", "types"), ("held", "finds_with_both"), ("held", "specimens_with_both"), ("held", "types_with_both")] {
        db.execute_batch(&format!("alter table {table} drop column {column}")).unwrap();
    }
    drop(db);
    list_again(&folder, &["genbank.sqlite"], &[]);
    let before = linked(&folder).await;
    assert_eq!(told(&before)[0], (id(&b1), false, [Some(3), None, None, None, None]));
    assert_eq!((&before["total"], &before["sources"]["genbank"]["specimens"]), (&json!(3), &Value::Null));
}

/// Gives GenBank's files, made by `with_genbank`, whole sequences of 28S D1 too: the number of the record, and its bases.
fn with_window(folder: &Path, stem: &str, held: &[(usize, &str)]) {
    let mut list: Vec<&str> = held.iter().map(|h| h.1).collect();
    list.sort();
    list.dedup();
    let (made, numbers) = segment::build(&list.iter().map(|b| (dna::parse(b.as_bytes()).unwrap(), 0)).collect::<Vec<_>>(), true).unwrap();
    std::fs::write(folder.join(format!("{stem}.28S_D1.seg")), made).unwrap();
    let db = rusqlite::Connection::open(folder.join(format!("{stem}.sqlite"))).unwrap();
    for (b, number) in list.iter().zip(&numbers) {
        db.execute("insert into sequence values (?, 9, ?, 0)", rusqlite::params![identify(b).to_vec(), number]).unwrap();
        let of: Vec<usize> = held.iter().filter(|h| h.1 == *b).map(|h| h.0).collect();
        for record in &of {
            db.execute("insert into link values (9, ?, ?)", rusqlite::params![number, record]).unwrap();
        }
        db.execute("insert into held select 9, ?1, sum(facts not like '%environmental%'), sum(facts like '%environmental%'), 0, 0, 0, 0, 0 from record join link on record = record.number where region = 9 and link.number = ?1", [number]).unwrap();
    }
    drop(db);
    list_again(folder, &[&format!("{stem}.sqlite"), &format!("{stem}.28S_D1.seg")], &[]);
}

#[tokio::test]
async fn genbanks_28s_is_shown_and_searched_apart_from_its() {
    let (a, a1, d1, near, in_set) = (bases(61, 150), bases(71, 180), bases(81, 190), change(&bases(81, 190), 40), bases(82, 190));
    fn whole(s: &str) -> Half<'_> { Some((s, 0)) }
    let folder = edition("genbank-28s");
    // The public samples have one sequence of 28S D1.
    let (made, numbers) = segment::build(&[(dna::parse(d1.as_bytes()).unwrap(), 0)], true).unwrap();
    std::fs::write(folder.join("samples.28S_D1.seg"), made).unwrap();
    let db = rusqlite::Connection::open(folder.join("datamine.sqlite")).unwrap();
    db.execute("insert into sequence values (?, 9, 1, ?, 0)", rusqlite::params![identify(&d1).to_vec(), numbers[0]]).unwrap();
    db.execute("insert into found values (9, ?, 0, 7)", [numbers[0]]).unwrap();
    db.execute("insert into summary values (9, ?, 1, 1, 7, 0, 0)", [numbers[0]]).unwrap();
    drop(db);
    list_again(&folder, &["samples.28S_D1.seg", "datamine.sqlite"], &[("sequence", 5), ("found", 5)]);
    with_genbank(&folder, "genbank", &[("AA1", "specimen", "", whole(&a), whole(&a1)), ("BB1", "culture", "", None, None), ("BB2", "environmental", "", None, None)]);
    with_genbank(&folder, "genbank-sets", &[("KAAA00000000", "set", "", None, None)]);
    let of = |b: &str| format!("/api/v1/sequences/{}?region=28S_D1", short(b));
    assert!(json_of(&site_at(&folder, "open"), &of(&d1)).await.1["genbank"].is_null(), "GenBank's files can lack 28S");
    with_window(&folder, "genbank", &[(0, &d1), (1, &d1), (2, &near)]);
    with_window(&folder, "genbank-sets", &[(0, &in_set), (0, &d1)]);
    let app = site_at(&folder, "open");

    let ids = |list: &Value| list.as_array().unwrap().iter().map(|r| r["id"].as_str().unwrap().to_owned()).collect::<Vec<_>>();
    let page = async |b: &str| json_of(&app, &of(b)).await.1;
    let (both, only, set) = (page(&d1).await, page(&near).await, page(&in_set).await);
    assert_eq!((ids(&both["genbank"]["listed"]), &both["genbank"]["sets"]["total"], &both["counts"]["samples"], &both["only_genbank"]), (vec!["AA1".into(), "BB1".into()], &json!(1), &json!(1), &json!(false)));
    assert_eq!((&only["region"], &only["genbank"]["environmental"], &only["counts"]["samples"], &only["only_genbank"], &only["linked"]), (&json!("28S_D1"), &json!(1), &json!(0), &json!(true), &Value::Null));
    assert_eq!((&set["only_genbank"], &set["genbank"]["sets"]["total"]), (&json!(true), &json!(1)));
    let table = ask(&app, "GET", "/api/v1/genbank?name=psathyrella&format=tsv", "").await.2;
    assert!(table.lines().next().unwrap().contains("\tITS1\tITS2\t18S_V2\t") && table.lines().nth(1).unwrap().contains(&hex(&identify(&d1))), "{table}");

    // The closest are listed, and what is in the records and in a set is one sequence.
    let found = ask_json(&app, "/api/v1/search", &json!({"sequences": d1, "genbank": "show"})).await.2;
    let piece = found["results"][0]["pieces"].as_array().unwrap().iter().find(|p| p["region"] == "28S_D1").unwrap().clone();
    let g = &piece["genbank"];
    assert_eq!((&g["total"], ids(&g["matches"])), (&json!(2), vec![hex(&identify(&d1)), hex(&identify(&near))]));
    assert_eq!((&g["matches"][0]["in_samples"], &g["matches"][0]["sets"], &g["matches"][1]["differences"], &piece["total"]), (&json!(true), &json!(1), &json!(1), &json!(1)), "GenBank adds nothing to the matches");
}

/// The raw reads of specimens, the way site/edition/specimen_reads.py writes them. A find: region, bases, well, reads, belongs, standing, stray of.
/// A well: run, its MycoMap sequences.
fn with_reads(folder: &Path, wells: &[(i64, &[&str])], finds: &[(usize, &str, i64, i64, &str, &str, &str)], pairs: &[(&str, &str, i64, i64)]) {
    let script = include_str!("../../edition/specimen_reads.py");
    let db = rusqlite::Connection::open(folder.join("reads.sqlite")).unwrap();
    db.execute_batch(script.split("SCHEMA = \"\"\"").nth(1).unwrap().split("\"\"\"").next().unwrap()).unwrap();
    for (n, (run, ids)) in wells.iter().enumerate() {
        db.execute("insert or ignore into run values (?1, 'Run' || ?1, 'saved', 9)", [run]).unwrap();
        db.execute("insert into well values (?, ?, 'inat:0', '1', 'A01', 'specimen', ?)", rusqlite::params![n + 1, run, json!(ids).to_string()]).unwrap();
    }
    let mut numbered = HashMap::new();
    for region in [1, 2] {
        let mut list: Vec<&str> = finds.iter().filter(|f| f.0 == region).map(|f| f.1).collect();
        list.sort();
        list.dedup();
        let (made, numbers) = segment::build(&list.iter().map(|b| (dna::parse(b.as_bytes()).unwrap(), 0)).collect::<Vec<_>>(), true).unwrap();
        std::fs::write(folder.join(format!("reads.ITS{region}.seg")), made).unwrap();
        for (b, n) in list.iter().zip(numbers) {
            db.execute("insert into sequence values (?, ?, ?)", rusqlite::params![identify(b).to_vec(), region, n]).unwrap();
            db.execute("insert into name values (?, ?, 'Cladosporium', 'genus', 'fungus', '9 species are this close')", rusqlite::params![region, n]).unwrap();
            numbered.insert(*b, n);
        }
    }
    for (region, b, well, reads, belongs, standing, stray) in finds {
        db.execute("insert into find values (?, ?, ?, ?, ?, ?, 0.5, 0, ?, 3, 1)", rusqlite::params![region, numbered[b], well, reads, belongs, standing, stray]).unwrap();
    }
    for (a, b, well, reads) in pairs {
        db.execute("insert into pair values (?, ?, ?, ?)", rusqlite::params![numbered[a], numbered[b], well, reads]).unwrap();
    }
    drop(db);
    list_again(folder, &["reads.sqlite", "reads.ITS1.seg", "reads.ITS2.seg"], &[]);
}

#[tokio::test]
async fn what_raw_reads_hold_is_shown_apart_and_follows_the_specimens() {
    let (a, a2, mold, mold1, gone) = (bases(61, 150), bases(62, 180), bases(63, 170), bases(64, 160), bases(65, 170));
    fn whole(s: &str) -> Half<'_> { Some((s, 0)) }
    let folder = edition("raw-reads");
    with_halves(&folder, &[("MM11", "inat:1", GOOD, "", whole(&a), whole(&a2)), ("MM12", "inat:1", 0, "contaminant", whole(&a), None), ("MM13", "inat:2", GOOD, "", whole(&a), whole(&a2)), ("MM14", "inat:3", GOOD, "wrong", whole(&a), None)]);
    let own = format!("/api/v1/sequences/{}", short(&a2));
    let app = site_at(&folder, "open");
    let before = json_of(&app, &own).await.1;
    assert_eq!((&before["specimen_reads"], &before["only_specimen_reads"]), (&Value::Null, &json!(false)), "an edition without raw reads says nothing of them");
    assert_eq!(json_of(&app, "/api/v1/vouchers/MM11/reads").await.0, 404);

    // Wells 1 and 2 are two specimens in two runs, 3 has only a sequence on the wrong specimen, and 4 one that is not public any more.
    with_reads(&folder, &[(1, &["MM12", "MM11"]), (2, &["MM13"]), (2, &["MM14"]), (2, &["MM99"])], &[
        (2, &a2, 1, 60, "own", "kept", ""), (2, &a2, 2, 4, "own", "error", ""),
        (2, &mold, 1, 20, "other", "kept", ""), (2, &mold, 2, 9, "other", "kept", "inat:8"), (2, &mold, 3, 9, "other", "kept", ""), (2, &mold, 4, 9, "other", "kept", ""), (1, &mold1, 1, 20, "other", "kept", ""),
        (2, &gone, 4, 9, "other", "kept", ""),
    ], &[(&mold1, &mold, 1, 18)]);
    Edition::open(&folder).unwrap().check(None).unwrap();
    let app = site_at(&folder, "open");

    let page = json_of(&app, &own).await.1;
    let reads = &page["specimen_reads"];
    assert_eq!((&reads["own"]["specimens"], &reads["own"]["doubtful_specimens"], &reads["found_with"]["total"]), (&json!(1), &json!(1), &json!(0)), "a likely error is listed and not counted");
    let rest = |v: &Value| { let mut v = v.clone(); v["specimen_reads"].take(); v };
    assert_eq!(rest(&page), rest(&before), "no other count changes");

    let (status, page) = json_of(&app, &format!("/api/v1/sequences/{}", short(&mold))).await;
    assert_eq!((status, &page["only_specimen_reads"], &page["bases"], &page["counts"]["samples"], &page["vouchers"]), (200, &json!(true), &json!(mold), &json!(0), &json!([])));
    let with = &page["specimen_reads"]["found_with"];
    assert_eq!((&with["specimens"], &with["possible_strays"], &with["runs"], &with["runs_without_strays"]), (&json!(2), &json!(1), &json!(2), &json!(1)), "a stray is no second find, and a well without a specimen says nothing");
    assert_eq!((&with["finds"][0]["other_wells_of_run"], &with["finds"][0]["control_wells_of_run"]), (&json!(3), &json!(1)), "how a contaminant shows");
    assert_eq!((&with["hosts"], &with["finds"][0]["id"], &with["finds"][0]["run"]), (&json!([["Psathyrella candolleana", 2]]), &json!("MM11"), &json!("Run1")), "the validated sequence says what the specimen is, not the non-target one");
    assert_eq!(page["specimen_reads"]["tentative"]["name"], "Cladosporium");
    assert_eq!(page["specimen_reads"]["read_together"]["partners"], json!([{"id": hex(&identify(&mold1)), "specimens_own": 0, "specimens_found_with": 1, "specimens_unclear": 0, "reads": 18}]));
    assert_eq!(json_of(&app, &format!("/api/v1/sequences/{}", short(&gone))).await.0, 404, "nothing is left of a well whose sequences are not public");

    let (status, well) = json_of(&app, "/api/v1/vouchers/MM11/reads").await;
    assert_eq!((status, well["wells"].as_array().unwrap().len(), well["wells"][0]["finds"].as_array().unwrap().len()), (200, 1, 3));
    assert_eq!(json_of(&app, "/api/v1/vouchers/MM99/reads").await.0, 404);
    assert_eq!(json_of(&app, "/api/v1/vouchers/MM14/reads").await.0, 404);
}

#[tokio::test]
async fn what_most_likely_came_from_another_well_is_not_listed_with_the_specimen() {
    let (a, b) = (bases(71, 150), bases(72, 180));
    let folder = edition("carryover");
    with_halves(&folder, &[("MM21", "inat:1", GOOD, "", None, Some((&a, 0))), ("MM22", "inat:2", 0, "contaminant", None, Some((&a, 0))), ("MM23", "inat:3", 0, "contaminant", None, Some((&a, 0))), ("MM24", "inat:4", GOOD, "", None, Some((&a, 0)))]);
    let found = json!({"relation": "found with", "reasons": ["non-target"], "observation": "inat:5"});
    with_set_aside(&folder, &[("MM31", &a, found.clone()), ("MM32", &a, found.clone()), ("MM33", &b, found)]);
    let said = |page: &Value| (page["set_aside"]["total"].clone(), page["vouchers"].as_array().unwrap().iter().filter(|v| v["likely_carryover"] == true).map(|v| v["id"].clone()).collect::<Vec<_>>());
    let page = format!("/api/v1/sequences/{}", short(&a));
    assert_eq!(said(&json_of(&site_at(&folder, "open"), &page).await.1), (json!(2), vec![]), "an edition that can't say marks nothing");

    // The daily update keeps the specimens in a file of their own, with the list. MM24 lost its flag since.
    let db = rusqlite::Connection::open(folder.join("specimens.sqlite")).unwrap();
    db.execute_batch(&format!("attach '{}' as old; create table sequence as select * from old.sequence where collection = 0; create table record as select * from old.record;
        create table link as select * from old.link; create table marks as select * from old.marks; create table carryover (id text primary key) without rowid;
        insert into carryover values ('MM22'), ('MM24'), ('MM31'), ('MM33');", folder.join("datamine.sqlite").display())).unwrap();
    drop(db);
    list_again(&folder, &["specimens.sqlite"], &[]);
    let app = site_at(&folder, "open");
    let of = json_of(&app, &page).await.1;
    assert_eq!(said(&of), (json!(1), vec![json!("MM22")]), "a sequence that is not non-target any more is the specimen's own");
    assert_eq!(of["set_aside"]["records"][0]["id"], "MM32");
    assert_eq!(json_of(&app, &format!("/api/v1/sequences/{}", short(&b))).await.0, 404, "nothing else has it");
}

#[tokio::test]
async fn tags_and_the_non_targets_of_a_species_follow_its_sequences() {
    let (a, b, yeast) = (bases(81, 150), bases(82, 180), bases(83, 170));
    fn whole(s: &str) -> Half<'_> { Some((s, 0)) }
    let folder = edition("verified");
    with_halves(&folder, &[("MM41", "inat:1", GOOD, "", None, whole(&a)), ("MM42", "inat:2", GOOD, "", None, whole(&a)), ("MM43", "inat:2", 0, "contaminant", None, whole(&yeast)), ("MM44", "inat:3", GOOD, "", None, whole(&b)), ("MM45", "inat:4", GOOD, "", None, whole(&b)), ("MM46", "inat:3", 0, "", None, whole(&b))]);
    let ask_tags = json!({"ids": ["MM41", "MM42", "MM43", "MM44", "MM99"]});
    assert_eq!(ask_json(&site_at(&folder, "open"), "/api/v1/vouchers/tags", &ask_tags).await.0, 404, "an edition that can't say");
    assert_eq!(Edition::open(&folder).unwrap().specimens_dna(&["MM41".into()], |_| true).unwrap(), Value::Null);

    let db = rusqlite::Connection::open(folder.join("specimens.sqlite")).unwrap();
    db.execute_batch(&format!("attach '{}' as old; create table sequence as select * from old.sequence where collection = 0; create table record as select * from old.record;
        create table link as select * from old.link; create table marks as select * from old.marks;", folder.join("datamine.sqlite").display())).unwrap();
    db.execute_batch(include_str!("../../edition/verified.py").split("SCHEMA = \"\"\"").nth(1).unwrap().split("\"\"\"").next().unwrap()).unwrap();
    db.execute_batch("insert into looked_at values (100000); insert into tag values ('MM41', 'inat:1', null, 'dominant', null, null, null, null, null, 'dominant', x'0a', 2, null, 0), ('MM42', 'inat:2', null, 'verified secondary', 'verified secondary', x'0e', 4, 2.31, 1, 'dominant', x'0a', 2, null, 0),
        ('MM43', 'inat:2', 'Psathyrella candolleana', 'verified non-target', null, null, null, null, null, 'verified non-target', x'0b', 3, null, 0), ('MM44', 'inat:9', null, 'dominant', null, null, null, null, null, 'dominant', x'0c', 1, null, 0), ('MM99', 'inat:1', null, 'dominant', null, null, null, null, null, 'dominant', x'0d', 1, null, 0);").unwrap();
    for (bases, specimen) in [(&a, "inat:1"), (&a, "inat:2"), (&b, "inat:3"), (&b, "inat:4")] {
        db.execute("insert into variant values (2, ?, ?, 'dominant', 9, 1, 0, 1, 0, null, 0)", rusqlite::params![identify(bases).to_vec(), specimen]).unwrap();
    }
    db.execute_batch("insert into specimen_name select 'inat:' || value, 'Psathyrella candolleana' from json_each('[1, 2, 3, 4]')").unwrap();
    db.execute("insert into other_dna values (2, ?, 4, 2, 'Saitozyma', 'tentative')", [identify(&yeast).to_vec()]).unwrap();
    // 1 and 2 share a plate, 3 is in another run, and 4 has something near its own.
    for (specimen, runs, ids, differs) in [("inat:1", r#"[["run 1", [["1", "A1"]]]]"#, r#"["MM98"]"#, 0.5), ("inat:2", r#"[["run 1", [["1", "B1"]]]]"#, r#"["MM43"]"#, 0.5), ("inat:3", r#"[["run 2", [["1", "A1"]]]]"#, "[]", 0.5), ("inat:4", r#"[["run 3", []]]"#, "[]", 0.1)] {
        db.execute("insert into other_find values (2, ?, ?, ?, ?, ?, 0, 1)", rusqlite::params![identify(&yeast).to_vec(), specimen, runs, ids, differs]).unwrap();
    }
    // Another DNA whose saved sequences are gone, and the ITS1 that was read with the yeast's ITS2
    let (gone, half) = ([1u8; 32], [2u8; 32]);
    for (region, id, specimen, runs, ids, read) in [(2, gone, "inat:1", "[]", r#"["MM98"]"#, 0), (2, gone, "inat:3", "[]", r#"["MM98"]"#, 0), (1, half, "inat:1", r#"[["run 1", []]]"#, "[]", 1), (1, half, "inat:3", r#"[["run 2", []]]"#, "[]", 1)] {
        db.execute("insert into other_find values (?, ?, ?, ?, ?, 0.5, 0, ?)", rusqlite::params![region, id.to_vec(), specimen, runs, ids, read]).unwrap();
        db.execute("insert or ignore into other_dna values (?, ?, 2, 1, '', '')", rusqlite::params![region, id.to_vec()]).unwrap();
    }
    db.execute("insert into other_pair values (?, ?, 2), (?, ?, 1)", rusqlite::params![half.to_vec(), identify(&yeast).to_vec(), half.to_vec(), gone.to_vec()]).unwrap();
    drop(db);
    list_again(&folder, &["specimens.sqlite"], &[]);
    let (status, _, said) = ask_json(&site_at(&folder, "open"), "/api/v1/vouchers/tags", &ask_tags).await;
    assert_eq!((status, &said["tags"]), (200, &json!({"MM41": {"tag": "dominant", "non_target_of": null, "distinct": false, "ITS1": null, "ITS2": {"tag": "dominant", "id": "0a", "specimens": 2, "from_dominant": null, "distinct": false}},
        "MM42": {"tag": "verified secondary", "non_target_of": null, "distinct": true, "ITS1": {"tag": "verified secondary", "id": "0e", "specimens": 4, "from_dominant": 2.31, "distinct": true}, "ITS2": {"tag": "dominant", "id": "0a", "specimens": 2, "from_dominant": null, "distinct": false}},
        "MM43": {"tag": "verified non-target", "non_target_of": "Psathyrella candolleana", "distinct": false, "ITS1": null, "ITS2": {"tag": "verified non-target", "id": "0b", "specimens": 3, "from_dominant": null, "distinct": false}}})), "not MM44, now of another specimen, nor MM99, no longer public");
    assert_eq!(ask_json(&site_at(&folder, "open"), "/api/v1/vouchers/tags", &json!({"ids": "MM41"})).await.0, 400);

    let edition = Edition::open(&folder).unwrap();
    let of = |ids: &[&str]| edition.specimens_dna(&ids.iter().map(|i| i.to_string()).collect::<Vec<_>>(), |n| n == "Psathyrella candolleana").unwrap();
    assert_eq!(of(&["MM41", "MM42"])["non_targets"], json!([]), "one well may explain both");
    let three = of(&["MM41", "MM42", "MM43", "MM44"]);
    let found = &three["non_targets"][0];
    assert_eq!((&found["id"], &found["name"], &found["specimens"], &found["runs"], &found["general"], &found["specimens_of_all_species"]), (&json!(hex(&identify(&yeast))), &json!("Saitozyma"), &json!(3), &json!(2), &json!(false), &json!(4)));
    assert_eq!((three["non_targets"].as_array().unwrap().len(), &found["read_with"], &three["non_targets"][1]["read_with"]), (2, &json!([hex(&half)]), &json!([hex(&identify(&yeast))])), "not the one whose sequences are gone");
    assert_eq!(found["found_in"][0], json!({"specimen": "inat:1", "mm_ids": []}), "MM98 is not public any more");
    assert_eq!(found["found_in"][1], json!({"specimen": "inat:2", "mm_ids": ["MM43"]}));
    assert_eq!(three["dominant_variants"], json!([{"id": hex(&identify(&a)), "region": "ITS2", "specimens": 2}, {"id": hex(&identify(&b)), "region": "ITS2", "specimens": 1}]));
    assert_eq!(of(&["MM41", "MM43", "MM46"])["specimens"], json!(1), "a specimen counts only by a validated sequence of its own");
    let near = of(&["MM41", "MM45"]);
    assert_eq!((&near["non_targets"], near["second_copies_or_relatives"].as_array().unwrap().len()), (&json!([]), 1), "it may be the species' own");
    // The same inside the answer for a species page, from the sequences under its name.
    let asked = json!({"name": "Psathyrella candolleana", "sequences": ["MM41", "MM42", "MM43", "MM44"]});
    let (status, _, page) = ask_json(&site_at(&folder, "open"), "/api/v1/species/dna", &asked).await;
    let mut with_samples = three.clone();
    for row in with_samples["dominant_variants"].as_array_mut().unwrap() {
        (row["samples"], row["studies"]) = (0.into(), 0.into());
    }
    assert_eq!((status, &page["specimens_dna"]), (200, &with_samples));
    let (_, _, page) = ask_json(&site_at(&folder, "open"), "/api/v1/species/dna", &json!({"name": "Psathyrella corrugis", "sequences": ["MM41", "MM44"]})).await;
    assert_eq!(page["specimens_dna"]["specimens"], 0, "another species' specimens");
    // A variant known only from the raw reads is in none of the species' sequences, but can be in public samples.
    let db = rusqlite::Connection::open(folder.join("specimens.sqlite")).unwrap();
    for (specimen, from_dominant, distinct) in [("inat:1", 1.504, 1), ("inat:3", 0.8, 0)] {
        db.execute("insert into variant values (2, ?, ?, 'verified secondary', 9, 1, 0, 1, 0, ?, ?)", rusqlite::params![identify(&sequences().shared).to_vec(), specimen, from_dominant, distinct]).unwrap();
    }
    for (dominant, percent) in [(&a, 1.504), (&b, 0.8)] {
        db.execute("insert into beside values (2, ?, ?, ?)", rusqlite::params![identify(&sequences().shared).to_vec(), identify(dominant).to_vec(), percent]).unwrap();
    }
    db.execute("update specimen_name set name = 'Psathyrella corrugis' where specimen = 'inat:2'", []).unwrap();
    drop(db);
    list_again(&folder, &["specimens.sqlite"], &[]);
    let (_, _, page) = ask_json(&site_at(&folder, "open"), "/api/v1/species/dna", &asked).await;
    assert_eq!(page["specimens_dna"]["secondary_variants"], json!([{"id": hex(&identify(&sequences().shared)), "region": "ITS2", "specimens": 2, "distinct_in": 1, "from_dominant": [0.8, 1.5],
        "beside": [{"id": hex(&identify(&b)), "specimens": 1, "difference": 0.8}, {"id": hex(&identify(&a)), "specimens": 1, "difference": 1.5}], "samples": 3, "studies": 2}]), "the closest first, where the specimens are as many");
    let (_, _, other) = ask_json(&site_at(&folder, "open"), "/api/v1/species/dna", &json!({"name": "Psathyrella corrugis", "sequences": ["MM41", "MM42", "MM44"]})).await;
    assert_eq!((&page["specimens_dna"]["specimens"], &other["specimens_dna"]["specimens"]), (&json!(2), &json!(1)), "the record's name counts, not that of the sequence");
    // An edition from before the pairs were kept doesn't say
    rusqlite::Connection::open(folder.join("specimens.sqlite")).unwrap().execute_batch("drop table beside").unwrap();
    list_again(&folder, &["specimens.sqlite"], &[]);
    let (_, _, before) = ask_json(&site_at(&folder, "open"), "/api/v1/species/dna", &asked).await;
    assert_eq!((before["specimens_dna"]["secondary_variants"][0].get("beside"), &before["specimens_dna"]["secondary_variants"][0]["distinct_in"]), (None, &json!(1)));
    // So do the maps, and the other species that share a sequence. MM41 and MM42 have the same.
    assert_eq!((&page["records"], &page["specimens"]), (&json!({"asked": 4, "counted": 2, "left_out": {"flagged": 1, "other_name": 1}, "other_names": [["Psathyrella corrugis", 1]]}), &json!(1)), "MM41, as MM44 has very different DNA");
    assert_eq!((&other["specimens"], &other["sequences"]["list"][0]["other_species"]), (&json!(1), &json!([{"name": "Psathyrella candolleana", "specimens": 1}])));
}

#[tokio::test(flavor = "multi_thread")]
async fn only_mycomap_reads_the_reports_of_runs_and_its_key_opens_nothing_else() {
    let file = std::env::temp_dir().join(format!("datamine-run-reports-{}.sqlite", std::process::id()));
    let _ = std::fs::remove_file(&file);
    let schema = include_str!("../../edition/run_reports.py").split("SCHEMA = \"\"\"").nth(1).unwrap().split("\"\"\"").next().unwrap();
    let db = rusqlite::Connection::open(&file).unwrap();
    db.execute_batch(schema).unwrap();
    for run in 1..=7 {
        let report = json!({"format": 1, "run": {"id": run, "name": format!("Run{run} \"x\"\r\n")}});
        db.execute("insert into report (run, version, made, report, page, finds) values (?, 1, '2026-12-28T00:00:00Z', ?, '<p>page', 'plate,well')", rusqlite::params![run, report.to_string()]).unwrap();
    }
    // Run 2 was made again, and nothing of run 3 is public any more.
    db.execute_batch(r#"update sqlite_sequence set seq = 9; update report set place = 8 where run = 2; update report set place = 9, report = '{"removed": true}', page = null, finds = null where run = 3"#).unwrap();
    let hash = |key: &str| hex(&Sha256::digest(key));
    let keys = Keys::from_env(|k| match k { "DATAMINE_REPORTS_KEY" => Some(hash("reports-key")), "DATAMINE_API_KEYS" => Some(format!("server:{}", hash("a-key"))), _ => None }).0;
    let (app, [ada, ..]) = signed_in_to("run-reports", Services { keys, reports: Reports(Some(file)), ..account("run-reports") });
    let get = async |key: &str, path: &str| script(&app, key, "GET", path, Value::Null).await;
    let (status, first) = get("reports-key", "/api/v1/runs/reports?after=0").await;
    let ids = |page: &Value| page["reports"].as_array().unwrap().iter().map(|r| r["id"].as_i64().unwrap()).collect::<Vec<_>>();
    assert_eq!((status, ids(&first), &first["more"]), (200, vec![1, 4, 5, 6, 7], &json!(true)));
    let (_, last) = get("reports-key", &format!("/api/v1/runs/reports?after={}", first["next"].as_str().unwrap())).await;
    assert_eq!((ids(&last), &last["more"]), (vec![2, 3], &json!(false)));
    assert_eq!(last["reports"][1], json!({"id": 3, "version": 1, "made": "2026-12-28T00:00:00Z", "removed": true}));
    let (_, none) = get("reports-key", &format!("/api/v1/runs/reports?after={}", last["next"].as_str().unwrap())).await;
    assert_eq!((ids(&none), &none["next"]), (vec![], &last["next"]), "the place stays when there is nothing newer");
    assert_eq!(get("reports-key", "/api/v1/runs/reports?after=x").await.0, 400);
    assert_eq!(get("reports-key", "/api/v1/runs/reports?after=10").await.0, 410, "a place of another list");

    for (path, kind, name, text) in [("report", "application/json", "Run1--x----datamine-report.json", "{\"format\""), ("report.html", "text/html; charset=utf-8", "Run1--x----datamine-report.html", "<p>page"), ("finds.csv", "text/csv; charset=utf-8", "Run1--x----datamine-finds.csv", "plate,well")] {
        let ask = Request::get(format!("/api/v1/runs/1/{path}")).header("authorization", "Bearer reports-key").body(Body::empty()).unwrap();
        let answer = app.clone().oneshot(ask).await.unwrap();
        assert_eq!((answer.status().as_u16(), answer.headers()["content-type"].to_str().unwrap()), (200, kind));
        assert_eq!(answer.headers()["content-disposition"].to_str().unwrap(), format!("attachment; filename=\"{name}\""), "saved, not opened");
        assert!(String::from_utf8(answer.into_body().collect().await.unwrap().to_bytes().to_vec()).unwrap().starts_with(text));
    }
    for gone in ["3/report", "3/report.html", "99/report", "x/finds.csv"] {
        assert_eq!(get("reports-key", &format!("/api/v1/runs/{gone}")).await.0, 404, "{gone}");
    }
    assert_eq!(get("reports-key", "/api/v1/samples").await.0, 401, "the key opens nothing else");
    let species = Request::post("/api/v1/species/dna").header("authorization", "Bearer reports-key").body(Body::from(r#"{"name": "Psathyrella candolleana", "sequences": ["MM1"]}"#)).unwrap();
    assert_eq!(app.clone().oneshot(species).await.unwrap().status(), 200, "but the DNA of a species' specimens, for its page there");
    let tags = Request::post("/api/v1/vouchers/tags").header("authorization", "Bearer reports-key").body(Body::from(r#"{"ids": ["MM1"]}"#)).unwrap();
    assert_eq!(app.clone().oneshot(tags).await.unwrap().status(), 404, "and the tags for its sequence pages, which this edition lacks");
    assert_eq!(get("a-key", "/api/v1/samples").await.0, 200);
    for path in ["/api/v1/runs/reports", "/api/v1/runs/1/report", "/api/v1/runs/1/report.html", "/api/v1/runs/1/finds.csv"] {
        assert_eq!(get("a-key", path).await.0, 403, "{path}");
        let by = async |cookie: &str| app.clone().oneshot(Request::get(path).header("cookie", cookie).body(Body::empty()).unwrap()).await.unwrap().status().as_u16();
        assert_eq!((by(&ada).await, by("").await), (403, 401), "{path}");
    }
}
