//! Addresses, who may open them, and the pages.

use crate::account::{Account, Caller, Rate};
use crate::api::{self, Answer, Query};
use crate::auth::{now, Access, Reply};
use crate::current::Current;
use crate::edition::{Edition, Failure, Refusal};
use crate::feedback::Feedback;
use crate::jobs;
use crate::keys::{Keys, Pass};
use crate::library::Library;
use crate::members::{Members, Verdict};
use crate::mycoblast::{MycoBlast, Refused};
use crate::numbers::Numbers;
use crate::results::{self, Results};
use crate::searches::Searches;
use crate::species::Species;
use crate::trees::{self, Trees};
use crate::reports::{self, Reports};
use crate::uploads::Uploads;
use axum::body::{Body, Bytes};
use axum::extract::{DefaultBodyLimit, Extension, OriginalUri, Path as InPath, Query as InQuery, Request, State};
use axum::http::{header, HeaderMap, HeaderValue, Method, StatusCode};
use axum::middleware::{self, Next};
use axum::response::{IntoResponse, Response};
use axum::routing::{get, post};
use axum::Router;
use serde_json::json;
use sha2::{Digest, Sha256};
use std::collections::{BTreeMap, HashMap};
use std::path::{Path, PathBuf};
use std::sync::{mpsc, Arc, RwLock, Weak};
use std::time::Duration;
use tokio::sync::Semaphore;
use tower_http::compression::{predicate::{DefaultPredicate, NotForContentType, Predicate}, CompressionLayer};
use tower_http::services::{ServeDir, ServeFile};

pub struct Site {
    /// The edition with the newest specimens (`follow`).
    edition: RwLock<Arc<Edition>>,
    library: Library,
    mycoblast: Arc<MycoBlast>,
    species: Species,
    current: Current,
    trees: Arc<Trees>,
    keys: Keys,
    searches: Searches,
    results: Results,
    account: Account,
    members: Arc<Members>,
    feedback: Feedback,
    uploads: Uploads,
    reports: Reports,
    /// Requests of each person's keys, and of each address without one.
    by_key: Rate,
    by_address: Rate,
    by_visitor: Rate,
    about: Bytes,
    access: Access,
    pages: HashMap<String, String>,
    assets: Assets,
    /// The large files that pages load, packed when the first visitor asks: the edition it is of, a mark of the content, and the file.
    packed: HashMap<&'static str, std::sync::Mutex<Option<(Weak<Edition>, String, Bytes)>>>,
    /// Look-ups that run at once. The rest wait their turn, so a rush slows down instead of falling over.
    turns: Semaphore,
    /// Searches of all sequences that run at once. Each uses every core for seconds, so they have a line of their own: pages open while many wait for a search.
    searching: Semaphore,
    /// What follows a search (the distance chart, the sequences of a tree) or takes many of them (a list, a background job), so that these don't hold up the searches people are waiting for.
    after: Semaphore,
    /// The searches whose results are being kept as a new version, or why that failed the last time. One is worked on at a time: it takes the server many times as long as a search.
    keeping: std::sync::Mutex<HashMap<String, Keeping>>,
    keeper: Semaphore,
    /// How many of those can be for people who are not signed in, while they may only browse.
    visitors: Semaphore,
}

type Shared = Arc<Site>;

enum Keeping {
    Busy,
    Failed(String),
}
/// Most searches that wait for their results to be kept.
const MOST_WAITING: usize = 100;

impl Site {
    /// Take it once for each answer: the specimens can change between two calls.
    fn edition(&self) -> Arc<Edition> {
        self.edition.read().expect("no thread stops while holding it").clone()
    }
}

/// The search results alone, for mycomap.org to show inside MycoBLAST. It opens without a sign-in, so that it can tell mycomap.org
/// that one is needed. It holds no data: that comes from the API, which keeps asking for a sign-in.
const EMBED: &str = "/embed/search";
/// Requests in a minute with the keys of one person, and from one address without a key once the site is open.
const WITH_KEY: usize = 120;
const WITHOUT_KEY: usize = 60;
/// Requests in a minute that this site's own pages may make for people at one address who are not signed in. A page makes up to about 8, and a class shares one address.
const VISITORS: usize = 900;
/// Where people get and manage their API keys.
const KEYS_AT: &str = "https://mycomap.org/profile?tab=api-keys";
/// The files of an edition's pages/ that are large and that whole pages load.
const PACKED: [&str; 7] = ["names.json", "pilot.json", "leads.json", "places.json", "studies.json", "place-genera.json", "groups.json"];
const WAIT: Duration = Duration::from_secs(30);
/// How long a search waits for its turn. Cloudflare gives up on an answer after 100 seconds.
const SEARCH_WAIT: Duration = Duration::from_secs(75);
/// 100 sequences of 5,000 bases, with their names.
const LARGEST_REQUEST: usize = 1 << 20;
/// When the names of eDNA pools are looked after: once the start is over, and then so often.
const AFTER_START: Duration = Duration::from_secs(60);
const NAMES_EVERY: Duration = Duration::from_secs(30 * 60);
/// How often MycoMap.org is asked for the names it uses, for those of GenBank's records.
const SYNONYMS_EVERY: Duration = Duration::from_secs(6 * 3600);
const POLICY: &str = "default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; font-src 'self'; connect-src 'self'; frame-src https://mycomap.org; form-action 'self' https://mycomap.org; base-uri 'none'; frame-ancestors 'none'";

/// What Facebook and others show under the picture of a shared link (web/assets/share.jpg). The tags are in web/layout.html.
/// A visitor who has not signed in is sent to the sign-in page, so in the preview that page's tags are the ones they read.
const SHARE_TEXT: &str = "See where a fungal DNA sequence has been found, in public sequencing studies and on MycoMap specimens.";
/// The programs that fetch a link to show its picture. They may ask in the preview too, and get only the sign-in page.
const LINK_PREVIEWS: &str = "User-agent: facebookexternalhit\nUser-agent: Facebot\nUser-agent: Twitterbot\nUser-agent: LinkedInBot\nUser-agent: Slackbot-LinkExpanding\nUser-agent: Discordbot\nAllow: /\n\n";

/// The styles, scripts, fonts and pictures. Pages ask for them under an address that changes with their content,
/// /assets/<version>/home.css, so a new page never runs with styles or scripts that a browser or Cloudflare kept from an old one.
/// They are read once at the start, because a deploy replaces the folder while the old program still runs.
///
/// The styles and scripts that a page names are joined into /assets/<version>/page-<name>.css and .js. After an install no browser has any
/// of them, and every file more is one more that can hold the page up.
struct Assets {
    version: String,
    files: BTreeMap<String, Bytes>,
}

impl Assets {
    fn read(web: &Path) -> Result<Assets, Failure> {
        let mut files = BTreeMap::new();
        for file in std::fs::read_dir(web.join("assets"))? {
            let file = file?;
            files.insert(file.file_name().to_string_lossy().into_owned(), Bytes::from(std::fs::read(file.path())?));
        }
        for file in std::fs::read_dir(web.join("pages"))? {
            let path = file?.path();
            let (text, name) = (std::fs::read_to_string(&path)?, path.file_stem().unwrap_or_default().to_string_lossy().into_owned());
            let (head, _) = head_of(&text, &path)?;
            // base.css comes first, as every page uses it, and the feedback panel's where the shared layout is. A line of its own and a semicolon keep the end of one script out of the next.
            let shared = if said(head, "layout") == "bare" { "base.css" } else { "base.css feedback.css" };
            for (kind, first, between) in [("css", shared, "\n"), ("js", "", "\n;\n")] {
                let parts = first.split_whitespace().chain(said(head, kind).split_whitespace())
                    .map(|f| files.get(f).map(|b| &b[..]).ok_or_else(|| format!("{} names {f}, which is not in web/assets", path.display()))).collect::<Result<Vec<_>, _>>()?;
                if !parts.is_empty() {
                    let joined = parts.join(between.as_bytes());
                    files.insert(format!("page-{name}.{kind}"), joined.into());
                }
            }
        }
        let mut all = Sha256::new();
        for (name, content) in &files {
            all.update(name);
            all.update((content.len() as u64).to_be_bytes());
            all.update(content);
        }
        Ok(Assets { version: all.finalize()[..6].iter().map(|b| format!("{b:02x}")).collect(), files })
    }

    fn answer(&self, path: &str) -> Response {
        let (version, name) = path.split_once('/').map_or((None, path), |(v, n)| (Some(v), n));
        let Some(content) = self.files.get(name) else {
            return error(StatusCode::NOT_FOUND, "not_found", "There is no such file.");
        };
        let kind = match name.rsplit('.').next() {
            Some("css") => "text/css; charset=utf-8",
            Some("js") => "text/javascript; charset=utf-8",
            Some("png") => "image/png",
            Some("jpg") => "image/jpeg",
            Some("woff2") => "font/woff2",
            _ => "text/plain; charset=utf-8",
        };
        // Only the current version may be kept: an old address answers with today's file, which must not be stored under it.
        let keep = if version == Some(self.version.as_str()) { "public, max-age=31536000, immutable" } else { "no-store" };
        ([(header::CONTENT_TYPE, kind), (header::CACHE_CONTROL, keep)], content.clone()).into_response()
    }
}

/// The lines about a page, and the page itself.
fn head_of<'a>(text: &'a str, path: &Path) -> Result<(&'a str, &'a str), Failure> {
    Ok(text.split_once("\n---\n").ok_or_else(|| format!("{} has no --- line", path.display()))?)
}

/// What a line about a page says, such as "js: map.js places.js".
fn said<'a>(head: &'a str, name: &str) -> &'a str {
    head.lines().find_map(|l| l.strip_prefix(name)?.strip_prefix(':')).unwrap_or("").trim()
}

/// Puts each page into the shared layout, or into bare.html, without the site's header and footer, if it says "layout: bare".
/// A page starts with "title:", "section:", "css:" and "js:" lines, then "---". Its `{{total:…}}` are the edition's (numbers.rs).
fn read_pages(web: &Path, assets: &Assets, edition: &str, numbers: &Numbers, shown_by: &str) -> Result<HashMap<String, String>, Failure> {
    let layout = std::fs::read_to_string(web.join("layout.html"))?;
    let bare = std::fs::read_to_string(web.join("bare.html"))?.replace("{{shown_by}}", shown_by);
    let mut pages = HashMap::new();
    for file in std::fs::read_dir(web.join("pages"))? {
        let path = file?.path();
        let text = std::fs::read_to_string(&path)?;
        let (head, main) = head_of(&text, &path)?;
        let (of, name) = (|line: &str| said(head, line), path.file_stem().unwrap_or_default().to_string_lossy());
        let css = format!("<link rel=\"stylesheet\" href=\"/assets/page-{name}.css\">\n");
        let js = if of("js").is_empty() { String::new() } else { format!("<script src=\"/assets/page-{name}.js\" defer></script>\n") };
        let html = if of("layout") == "bare" { &bare } else { &layout }.replace("{{title}}", of("title")).replace("{{css}}", &css).replace("{{js}}", &js).replace("{{main}}", main)
            .replace(&format!("data-section=\"{}\"", of("section")), "aria-current=\"page\"")
            .replace("\"/assets/", &format!("\"/assets/{}/", assets.version))
            .replace("{{version}}", &assets.version).replace("{{share-text}}", SHARE_TEXT)
            .replace("{{edition}}", edition);
        let html = numbers.fill(&html).map_err(|e| format!("{}: {e}", path.display()))?;
        pages.insert(name.into_owned(), html);
    }
    Ok(pages)
}

/// What the site needs from outside its edition.
pub struct Services {
    pub library: Library,
    pub mycoblast: MycoBlast,
    pub species: Species,
    pub current: Current,
    pub trees: Trees,
    pub keys: Keys,
    pub searches: Searches,
    pub results: Results,
    pub news: Option<News>,
    pub account: Account,
    pub members: Members,
    pub feedback: Feedback,
    pub uploads: Uploads,
    pub reports: Reports,
}

/// Where site/edition/follow_changes.py puts the specimens that changed since the edition was made, and how often to look.
pub struct News {
    pub folder: PathBuf,
    pub every: Duration,
}

/// Puts the newest specimens in front of the edition's, without a restart. `seen` is the folder that was looked at last.
fn follow(site: &Site, folder: &Path, seen: &mut PathBuf) {
    let Ok(newest) = folder.join("current").canonicalize() else { return };
    if newest == *seen {
        return;
    }
    let edition = site.edition();
    match edition.with_news(&newest) {
        Ok(edition) => *site.edition.write().expect("no thread stops while holding it") = Arc::new(edition),
        // After a new edition is switched on, the one made for the edition before is still there for a minute.
        Err(e) => eprintln!("the newest specimens in {} are not used: {e}", newest.display()),
    }
    *seen = newest;
}

pub fn router(edition: Edition, services: Services, access: Access, web: &Path) -> Result<Router, Failure> {
    let Services { library, mycoblast, species, current, trees, keys, searches, results, news, account, members, feedback, uploads, reports } = services;
    let assets = Assets::read(web)?;
    let pages = read_pages(web, &assets, edition.name(), &Numbers::of(&edition), access.issuer())?;
    for name in ["home", "search", "sequence", "places", "studies", "study", "neon", "results", "above-and-below-ground", "downloads", "uploads", "methods", "chimeras", "how-search-works", "reading-a-search", "signin", "embed", "missing"] {
        if !pages.contains_key(name) {
            return Err(format!("web/pages has no {name}.html").into());
        }
    }
    let about = Bytes::from(std::fs::read(web.join("openapi.json"))?);
    let data = ServeDir::new(edition.folder.join("pages"));
    let files = ServeDir::new(edition.folder.join("downloads"));
    let threads = std::thread::available_parallelism().map_or(2, |n| n.get());
    let site = Arc::new(Site { edition: RwLock::new(Arc::new(edition)), library, mycoblast: Arc::new(mycoblast), species, current, trees: Arc::new(trees), keys, searches, results, account, members: Arc::new(members), feedback, uploads, reports, by_key: Rate::new(WITH_KEY), by_address: Rate::new(WITHOUT_KEY), by_visitor: Rate::new(VISITORS), visitors: Semaphore::new((threads / 2).max(1)), about, access, pages, assets, packed: PACKED.map(|name| (name, Default::default())).into(), turns: Semaphore::new(threads), searching: Semaphore::new((threads / 2).max(1)), after: Semaphore::new((threads / 2).max(1)), keeping: Default::default(), keeper: Semaphore::new(1) });
    if let Some(News { folder, every }) = news {
        let (site, mut seen) = (site.clone(), PathBuf::new());
        follow(&site, &folder, &mut seen);
        std::thread::spawn(move || loop {
            std::thread::sleep(every);
            follow(&site, &folder, &mut seen);
        });
    }
    // Comparing the most widespread sequences with every specimen takes several seconds, and so does reading every genus's: it is done before anyone asks.
    let early = site.clone();
    std::thread::spawn(move || {
        early.edition().without_specimen();
        early.edition().by_genus();
    });
    if site.account.is_on() {
        let (sender, woken) = mpsc::channel();
        site.account.wake_with(sender);
        let (site, runtime) = (Arc::downgrade(&site), tokio::runtime::Handle::current());
        std::thread::spawn(move || work_on_jobs(&site, &woken, &runtime));
    }
    if site.members.is_on() {
        let site = Arc::downgrade(&site);
        std::thread::spawn(move || {
            for tries in 0.. {
                let Some(wait) = site.upgrade().and_then(|s| {
                    let why = s.members.carry_over(&s.account).err()?;
                    eprintln!("the API keys that were made here are not on mycomap.org yet: {why}. They go on working here until they are");
                    Some(s.members.wait(tries))
                }) else { return };
                std::thread::sleep(wait);
            }
        });
    }
    if site.feedback.emails() {
        let (sender, woken) = mpsc::channel();
        site.feedback.wake_with(sender);
        let site = Arc::downgrade(&site);
        std::thread::spawn(move || loop {
            let Some(wait) = site.upgrade().map(|s| s.feedback.send_waiting(now)) else { return };
            if woken.recv_timeout(wait) == Err(mpsc::RecvTimeoutError::Disconnected) {
                return;
            }
        });
    }
    if site.uploads.is_on() {
        if let Some(list) = site.uploads.names_in_use(false) {
            site.edition().use_names(&list);
        }
        let site = Arc::downgrade(&site);
        std::thread::spawn(move || {
            std::thread::sleep(AFTER_START);
            while let Some(site) = site.upgrade() {
                if let Some(list) = site.uploads.names_in_use(true) {
                    site.edition().use_names(&list);
                }
                drop(site);
                std::thread::sleep(SYNONYMS_EVERY);
            }
        });
    }
    if site.uploads.has_references() {
        let site = Arc::downgrade(&site);
        std::thread::spawn(move || {
            std::thread::sleep(AFTER_START);
            while let Some(site) = site.upgrade() {
                for problem in site.uploads.keep_names(now()) {
                    eprintln!("[ALERT] uploads: {problem}");
                    site.feedback.tell(&problem, "/uploads", &site.edition().name(), now());
                }
                drop(site);
                std::thread::sleep(NAMES_EVERY);
            }
        });
    }
    let v1 = Router::new()
        .route("/search", post(|State(s): State<Shared>, body: Bytes| {
            let line = if api::is_for_one(&body) { Line::Search } else { Line::After };
            answer_in(line, s, move |s| api::search(&s.edition(), &body))
        }))
        .route("/distances", post(|State(s): State<Shared>, body: Bytes| answer_in(Line::After, s, move |s| api::distances(&s.edition(), &body))))
        .route("/merged", post(|State(s): State<Shared>, body: Bytes| answer_in(Line::After, s, move |s| api::merged(&s.edition(), &body))))
        .route("/place", post(|State(s): State<Shared>, body: Bytes| answer(s, move |s| api::place(&s.edition(), &body))))
        .route("/sequences/together", post(|State(s): State<Shared>, body: Bytes| answer(s, move |s| api::together(&s.edition(), &body))))
        .route("/sequences/finds", post(|State(s): State<Shared>, body: Bytes| answer(s, move |s| api::finds(&s.edition(), &body))))
        .route("/tree-sequences", post(|State(s): State<Shared>, body: Bytes| answer_in(Line::After, s, move |s| api::tree_sequences(&s.edition(), &body))))
        .route("/tree", get(|State(s): State<Shared>| async move { axum::Json(s.trees.ready()) }).post(build_tree))
        .route("/tree/{key}", get(look_at_tree))
        .route("/searches", post(save_search))
        .route("/searches/{id}", get(saved_search))
        .route("/searches/{id}/versions", get(|State(s): State<Shared>, InPath(id): InPath<String>| saved(s, move |s| s.versions(&id))).post(keep_version))
        .route("/searches/{id}/versions/{number}/{place}", get(kept_result))
        .route("/saved-results", post(save_result))
        .route("/saved-results/{id}", get(saved_result))
        .route("/mycoblast", post(run_mycoblast))
        .route("/feedback", post(send_feedback))
        .route("/sequences/{id}", get(|State(s): State<Shared>, InPath(id): InPath<String>, InQuery(q): InQuery<Query>, Extension(who): Extension<Caller>| answer(s, move |s| api::sequence(&s.edition(), &s.library, &id, &q, who != Caller::Nobody || matches!(s.access, Access::Open)))))
        .route("/sequences/{id}/samples/columns", get(|State(s): State<Shared>, InPath(id): InPath<String>, InQuery(q): InQuery<Query>| answer(s, move |s| api::sample_columns(&s.edition(), &id, &q))))
        .route("/sequences/{id}/samples/rows", post(|State(s): State<Shared>, InPath(id): InPath<String>, InQuery(q): InQuery<Query>, body: Bytes| answer(s, move |s| api::sample_rows(&s.edition(), &id, &q, &body))))
        .route("/sequences/{id}/samples/saying", get(|State(s): State<Shared>, InPath(id): InPath<String>, InQuery(q): InQuery<Query>| answer(s, move |s| api::samples_saying(&s.edition(), &id, &q))))
        .route("/checked", get(|State(s): State<Shared>, InQuery(q): InQuery<Query>| answer(s, move |s| api::checked(&s.edition(), &q))))
        .route("/sequences/{id}/samples", get(|State(s): State<Shared>, InPath(id): InPath<String>, InQuery(q): InQuery<Query>| answer(s, move |s| api::sequence_samples(&s.edition(), &id, &q))))
        .route("/species/{name}", get(about_species))
        .route("/species/dna", post(|State(s): State<Shared>, body: Bytes| answer_in(Line::After, s, move |s| api::species_dna(&s.edition(), &body))))
        .route("/current", post(|State(s): State<Shared>, body: Bytes| saved(s, move |s| s.current.about(&body))))
        .route("/vouchers/tags", post(|State(s): State<Shared>, body: Bytes| answer(s, move |s| api::tags(&s.edition(), &body))))
        .route("/vouchers/{id}/reads", get(|State(s): State<Shared>, InPath(id): InPath<String>| answer(s, move |s| s.edition().reads_of(&id).map(Answer::Json))))
        .route("/vouchers/{id}/matches", get(|State(s): State<Shared>, InPath(id): InPath<String>| answer(s, move |s| s.edition().voucher(&id).map(Answer::Json))))
        .route("/samples", get(|State(s): State<Shared>, InQuery(q): InQuery<Query>| answer(s, move |s| api::samples(&s.edition(), &q))))
        .route("/samples/totals", get(|State(s): State<Shared>, InQuery(q): InQuery<Query>| answer(s, move |s| api::sample_totals(&s.edition(), &q))))
        .route("/names/{name}", get(|State(s): State<Shared>, InPath(name): InPath<String>, InQuery(q): InQuery<Query>| answer(s, move |s| api::name(&s.edition(), &name, &q))))
        .route("/genbank", get(|State(s): State<Shared>, InQuery(q): InQuery<Query>| answer(s, move |s| api::genbank(&s.edition(), &q))))
        .route("/widespread", get(widespread))
        .route("/genera", get(genera))
        .route("/methods", get(|State(s): State<Shared>, InQuery(q): InQuery<Query>| answer(s, move |s| s.methods(&q))))
        .route("/studies", get(|State(s): State<Shared>, InQuery(q): InQuery<Query>| answer(s, move |s| api::studies(&s.edition(), &q))))
        .route("/studies/{id}", get(|State(s): State<Shared>, InPath(id): InPath<String>| answer(s, move |s| api::study(&s.edition(), &s.library, &id))))
        .route("/studies/{id}/sequences", get(|State(s): State<Shared>, InPath(id): InPath<String>, InQuery(q): InQuery<Query>| answer(s, move |s| api::study_sequences(&s.edition(), &id, &q))))
        .route("/studies/{id}/names", get(|State(s): State<Shared>, InPath(id): InPath<String>, InQuery(q): InQuery<Query>| answer(s, move |s| api::study_names(&s.edition(), &id, &q))))
        .route("/neon", get(|State(s): State<Shared>, InQuery(q): InQuery<Query>| answer(s, move |s| api::neon(&s.edition(), &q))))
        .route("/releases", get(|State(s): State<Shared>| answer(s, |s| Ok(api::releases(&s.edition())))))
        .route("/credits", get(|State(s): State<Shared>, InQuery(q): InQuery<Query>| answer(s, move |s| api::credits(&s.edition(), &q)))
            .post(|State(s): State<Shared>, InQuery(q): InQuery<Query>, body: Bytes| answer(s, move |s| api::credits_of(&s.edition(), &q, &body))))
        .route("/jobs", get(|State(s): State<Shared>, Extension(who): Extension<Caller>| saved(s, move |s| s.account.jobs(&who))).post(start_job))
        .route("/jobs/{id}", get(|State(s): State<Shared>, Extension(who): Extension<Caller>, InPath(id): InPath<String>| saved(s, move |s| s.account.job(&who, &id)))
            .delete(|State(s): State<Shared>, Extension(who): Extension<Caller>, InPath(id): InPath<String>| saved(s, move |s| s.account.remove_job(&who, &id))))
        .route("/jobs/{id}/results", get(job_results))
        .route("/jobs/{id}/credits", get(job_credits))
        .route("/uploads", get(|State(s): State<Shared>, Extension(who): Extension<Caller>, InQuery(q): InQuery<Query>| saved(s, move |s| s.uploads.list(&who, &q, now())))
            .post(|State(s): State<Shared>, Extension(who): Extension<Caller>, body: Bytes| saved(s, move |s| s.uploads.add(&who, &body, now()))))
        .route("/uploads/{id}", get(|State(s): State<Shared>, Extension(who): Extension<Caller>, InPath(id): InPath<String>| saved(s, move |s| s.uploads.look(&who, &id, now())))
            .delete(|State(s): State<Shared>, Extension(who): Extension<Caller>, InPath(id): InPath<String>| saved(s, move |s| s.uploads.remove(&who, &id, now()))))
        .route("/uploads/{id}/files", post(|State(s): State<Shared>, Extension(who): Extension<Caller>, InPath(id): InPath<String>| saved(s, move |s| s.uploads.missing(&who, &id, now()))))
        .route("/uploads/{id}/start", post(|State(s): State<Shared>, Extension(who): Extension<Caller>, InPath(id): InPath<String>| saved(s, move |s| s.uploads.start(&who, &id, false, now()))))
        .route("/uploads/{id}/rerun", post(|State(s): State<Shared>, Extension(who): Extension<Caller>, InPath(id): InPath<String>| saved(s, move |s| s.uploads.start(&who, &id, true, now()))))
        .route("/uploads/{id}/release", post(|State(s): State<Shared>, Extension(who): Extension<Caller>, InPath(id): InPath<String>, body: Bytes| saved(s, move |s| s.uploads.release(&who, &id, &body, now()))))
        .route("/uploads/{id}/names", post(|State(s): State<Shared>, Extension(who): Extension<Caller>, InPath(id): InPath<String>| saved(s, move |s| s.uploads.take_names(&who, &id, now()))))
        .route("/uploads/{id}/report", get(|state: State<Shared>, who: Extension<Caller>, InPath(id): InPath<String>| upload_file(state, who, InPath((id, "report.json".into())))))
        .route("/uploads/{id}/files/{name}", get(upload_file))
        .route("/runs/reports", get(|State(s): State<Shared>, Extension(who): Extension<Caller>, InQuery(q): InQuery<Query>| saved(s, move |s| s.reports.list(&who, q.get("after").map(String::as_str)))))
        .route("/runs/{id}/report", get(|state: State<Shared>, who: Extension<Caller>, id: InPath<String>| run_report(state, who, id, reports::File::Json)))
        .route("/runs/{id}/report.html", get(|state: State<Shared>, who: Extension<Caller>, id: InPath<String>| run_report(state, who, id, reports::File::Page)))
        .route("/runs/{id}/finds.csv", get(|state: State<Shared>, who: Extension<Caller>, id: InPath<String>| run_report(state, who, id, reports::File::Finds)))
        .route("/openapi.json", get(|State(s): State<Shared>| async move { ([(header::CONTENT_TYPE, "application/json")], s.about.clone()) }))
        .nest_service("/files", files.clone())
        .fallback(|| async { error(StatusCode::NOT_FOUND, "not_found", "There is no such API address. The list is at /downloads.") });
    let page = |name: &'static str| get(move |State(s): State<Shared>| async move { s.page(name, StatusCode::OK) });
    Ok(Router::new()
        .route("/", page("home")).route("/search", page("search")).route("/search/{id}", get(linked_search)).route("/cited/{id}", page("search")).route("/sequences/{id}", page("sequence")).route("/places", page("places"))
        .route("/studies", page("studies")).route("/studies/{id}", page("study")).route("/neon", page("neon")).route("/results", page("results")).route("/results/above-and-below-ground", page("above-and-below-ground")).route("/downloads", page("downloads")).route("/uploads", page("uploads")).route("/methods", page("methods")).route("/methods/chimeras", page("chimeras")).route("/methods/search", page("how-search-works")).route("/methods/reading-a-search", page("reading-a-search")).route("/signin", page("signin")).route(EMBED, page("embed"))
        .route("/robots.txt", get(|State(s): State<Shared>| async move {
            match s.access {
                Access::Open => "User-agent: *\nDisallow: /api/\n".to_owned(),
                // /search/ is not here on purpose: a search engine that may not read an address can still list it, and one that reads it is told not to.
                Access::Browse(_) => format!("{LINK_PREVIEWS}User-agent: *\nDisallow: /sequences/\nDisallow: /files/\nDisallow: /api/\nAllow: /api/v1/studies\n"),
                Access::SignedIn(_) => format!("{LINK_PREVIEWS}User-agent: *\nDisallow: /\n"),
            }
        }))
        .route("/healthz", get(|State(s): State<Shared>| async move { axum::Json(json!({"ok": true, "edition": s.edition().name(), "specimens_read": s.edition().specimens_read()})) }))
        .route("/auth/me", get(me)).route("/auth/logout", post(sign_out))
        .route("/auth/dev-bridge/start", get(|State(s): State<Shared>, InQuery(q): InQuery<Query>| async move {
            reply(s.access.start(q.get("return_to").map_or("/", String::as_str), now()))
        }))
        .route("/auth/dev-bridge/callback", get(|State(s): State<Shared>, headers: HeaderMap, InQuery(q): InQuery<Query>| async move {
            reply(s.access.callback(cookies(&headers), q.get("token").map_or("", String::as_str), now()))
        }))
        .nest("/api/v1", v1)
        .route("/assets/{*path}", get(|State(s): State<Shared>, InPath(path): InPath<String>| async move { s.assets.answer(&path) }))
        .route("/data/names.json", get(|State(s): State<Shared>, headers: HeaderMap| packed(s, headers, "names.json", |e| Ok(e.home()[0].clone().into()))))
        .route("/data/pilot.json", get(|State(s): State<Shared>, headers: HeaderMap| packed(s, headers, "pilot.json", |e| Ok(e.home()[1].clone().into()))))
        .route("/data/leads.json", get(|State(s): State<Shared>, headers: HeaderMap| packed(s, headers, "leads.json", |e| std::fs::read(e.folder.join("pages/leads.json")))))
        .route("/data/places.json", get(|State(s): State<Shared>, headers: HeaderMap| packed(s, headers, "places.json", |e| std::fs::read(e.folder.join("pages/places.json")))))
        .route("/data/studies.json", get(|State(s): State<Shared>, headers: HeaderMap| packed(s, headers, "studies.json", |e| std::fs::read(e.folder.join("pages/studies.json")))))
        .route("/data/place-genera.json", get(|State(s): State<Shared>, headers: HeaderMap| packed(s, headers, "place-genera.json", |e| std::fs::read(e.folder.join("pages/place-genera.json")))))
        .route("/data/groups.json", get(|State(s): State<Shared>, headers: HeaderMap| packed(s, headers, "groups.json", |e| std::fs::read(e.folder.join("pages/groups.json")))))
        .route("/data/library-studies.json", get(library_studies))
        .route("/data/names/{genus}", get(|State(s): State<Shared>, InPath(genus): InPath<String>| answer(s, move |s| s.edition().home_genus(&genus).map(Answer::Json))))
        .nest_service("/data", data)
        .nest_service("/files", files)
        .fallback(|State(s): State<Shared>| async move { s.page("missing", StatusCode::NOT_FOUND) })
        .layer(DefaultBodyLimit::max(LARGEST_REQUEST))
        .layer(CompressionLayer::new().compress_when(DefaultPredicate::new().and(NotForContentType::const_new("application/gzip"))))
        .layer(middleware::from_fn_with_state(site.clone(), gate))
        .with_state(site))
}

impl Site {
    /// The words of the pages about how the data was made.
    fn methods(&self, q: &Query) -> Result<Answer, Refusal> {
        let page = match (q.len(), q.get("page").map(String::as_str)) {
            (0, _) | (1, Some("methods")) => "methods",
            (1, Some("search")) => "how-search-works",
            (1, Some("reading-a-search")) => "reading-a-search",
            (1, Some("chimeras")) => "chimeras",
            (1, Some("downloads")) => "downloads",
            _ => return Err(Refusal::Bad("page is methods, search, reading-a-search, chimeras or downloads".into())),
        };
        Ok(Answer::Text(api::PLAIN, api::words_of(&self.pages[page])))
    }

    fn page(&self, name: &str, status: StatusCode) -> Response {
        (status, [(header::CONTENT_TYPE, "text/html; charset=utf-8")], self.pages[name].clone()).into_response()
    }
}

fn cookies(headers: &HeaderMap) -> &str {
    headers.get(header::COOKIE).and_then(|v| v.to_str().ok()).unwrap_or("")
}

/// What a person can open before signing in: the sign-in page and what it needs, feedback, as signing in may be what fails, the health check, and
/// a saved result, for anyone who was given its ID (Stephen, 2026-12-24), with the page of a cited one: it has to open for every reader. Saving one is at another address.
/// MycoMap Library reads which studies are behind its papers.
fn is_public(path: &str) -> bool {
    ["/signin", "/api/v1/feedback", "/robots.txt", "/healthz", "/data/library-studies.json", EMBED].contains(&path) || ["/auth/", "/assets/", "/api/v1/saved-results/", "/cited/"].iter().any(|p| path.starts_with(p))
}

/// What opens without signing in while the access is "browse", besides `is_public`: the pages, and what they show without a search of all sequences.
/// Nothing else of the API does. MycoMap.org's answers about its records stay closed too, because it lets this server ask only so often.
fn for_visitors(method: &Method, path: &str) -> bool {
    let read = matches!(*method, Method::GET | Method::HEAD);
    if let Some(rest) = path.strip_prefix("/api/v1/") {
        return match rest.split('/').collect::<Vec<_>>()[..] {
            ["sequences", _, "samples", "rows"] => *method == Method::POST,
            ["sequences", _] | ["sequences", _, "samples"] | ["sequences", _, "samples", "columns" | "saying"] | ["checked"] | ["vouchers", _, "matches" | "reads"]
            | ["studies"] | ["studies", _] | ["studies", _, "sequences" | "names"] | ["neon"] | ["releases"] | ["openapi.json"] => read,
            _ => false,
        };
    }
    read && !["/api", "/search", "/files", "/uploads"].iter().any(|closed| path.strip_prefix(closed).is_some_and(|rest| rest.is_empty() || rest.starts_with('/')))
}

/// A search with a link and its kept results, for people who have not signed in. The first of them to open a link
/// that has no kept results yet may have them kept, and `take_to_keep` sees to it that this is all they can have done.
fn opens_for_readers(site: &Site, method: &Method, path: &str) -> bool {
    let rest = path.strip_prefix("/search/").or_else(|| path.strip_prefix("/api/v1/searches/")).unwrap_or_default();
    let (id, below) = rest.split_once('/').unwrap_or((rest, ""));
    let asks = matches!(*method, Method::GET | Method::HEAD) || *method == Method::POST && path.starts_with("/api/") && below == "versions";
    asks && !id.is_empty() && site.searches.has(id)
}

/// The pages a search engine may list while the access is "browse". A page about one sequence is too much work for a crawler that opens them all.
fn may_be_listed(path: &str) -> bool {
    ["/", "/places", "/studies", "/neon", "/results", "/downloads", "/methods"].contains(&path) || ["/studies/", "/results/", "/methods/"].iter().any(|p| path.starts_with(p))
}

/// Every request passes here: it keeps people out who have not signed in, and gives every answer the same safety headers.
async fn gate(State(site): State<Shared>, OriginalUri(uri): OriginalUri, mut request: Request, next: Next) -> Response {
    let (path, open, browse) = (uri.path().to_owned(), matches!(site.access, Access::Open), matches!(site.access, Access::Browse(_)));
    let api = path.starts_with("/api/v1/");
    let asks = if api { who_asks(&site, request.headers()).await } else { Asks::As(Caller::Nobody) };
    let caller = if let Asks::As(caller) = &asks { Some(caller.clone()) } else { None };
    let known = site.access.lets_in(cookies(request.headers()), now()) || matches!(caller, Some(Caller::Key(_)));
    // The key for the reports opens them alone, and what is open to everyone.
    let may = known || opens_for_readers(&site, request.method(), &path) || caller == Some(Caller::Reports) && (path.starts_with("/api/v1/runs/") || path == "/api/v1/species/dna" || path == "/api/v1/vouchers/tags") || is_public(&path) || browse && for_visitors(request.method(), &path);
    // Visitors share some of the turns, so that people who signed in never wait for all of them.
    let works = ["/api/v1/sequences/", "/api/v1/studies", "/api/v1/neon", "/api/v1/vouchers/", "/api/v1/checked", "/data/names/"].iter().any(|p| path.starts_with(p));
    let visitor = if browse && !known && may && caller.is_some() && works { Some(tokio::time::timeout(WAIT, site.visitors.acquire()).await) } else { None };
    let mut response = if open && api && request.method() == Method::OPTIONS {
        // A browser asks this before a script on another site may send JSON or a key.
        (StatusCode::NO_CONTENT, [(header::ACCESS_CONTROL_ALLOW_METHODS, "GET, POST, DELETE"), (header::ACCESS_CONTROL_ALLOW_HEADERS, "authorization, content-type"), (header::ACCESS_CONTROL_MAX_AGE, "86400")]).into_response()
    } else if matches!(asks, Asks::TooOften) {
        let mut wait = error(StatusCode::TOO_MANY_REQUESTS, "too_many", "That is too many requests in a minute. Try again in a minute. A key allows more than no key.");
        wait.headers_mut().insert(header::RETRY_AFTER, HeaderValue::from_static("60"));
        wait
    } else if let Some(Err(_)) = visitor {
        busy()
    } else if let Asks::BadKey(why) = asks {
        error(StatusCode::UNAUTHORIZED, "bad_key", &format!("{why} Your keys are at {KEYS_AT}."))
    } else if matches!(asks, Asks::CannotTell) {
        let mut later = error(StatusCode::SERVICE_UNAVAILABLE, "keys_unavailable", "MycoMap.org can't be asked about your key right now. Try again in a moment.");
        later.headers_mut().insert(header::RETRY_AFTER, HeaderValue::from_static("10"));
        later
    } else if let Some(caller) = caller.filter(|_| may) {
        request.extensions_mut().insert(caller);
        next.run(request).await
    } else if path.starts_with("/api/") || path.starts_with("/data/") || request.method() != Method::GET {
        error(StatusCode::UNAUTHORIZED, "sign_in", "This needs a MycoMap account. Sign in at /signin first. A script needs a key: see /downloads#keys.")
    } else {
        let to = uri.path_and_query().map_or("/", |p| p.as_str());
        let to: String = to.bytes().map(|c| if c.is_ascii_alphanumeric() || b"/-_.~".contains(&c) { (c as char).to_string() } else { format!("%{c:02X}") }).collect();
        (StatusCode::FOUND, [(header::LOCATION, format!("/signin?to={to}"))]).into_response()
    };
    drop(visitor);
    let headers = response.headers_mut();
    headers.insert(header::X_CONTENT_TYPE_OPTIONS, HeaderValue::from_static("nosniff"));
    headers.insert(header::REFERRER_POLICY, HeaderValue::from_static("strict-origin-when-cross-origin"));
    let policy = if path == EMBED {
        POLICY.replace("frame-ancestors 'none'", &format!("frame-ancestors {}", site.access.issuer())).try_into().ok()
    } else if let Some(storage) = site.uploads.storage().filter(|_| path == "/uploads") {
        // The page sends files straight to private storage.
        POLICY.replace("connect-src 'self'", &format!("connect-src 'self' {storage}")).try_into().ok()
    } else {
        None
    };
    headers.insert(header::CONTENT_SECURITY_POLICY, policy.unwrap_or(HeaderValue::from_static(POLICY)));
    if open && path.starts_with("/api/") {
        headers.insert(header::ACCESS_CONTROL_ALLOW_ORIGIN, HeaderValue::from_static("*"));
        headers.insert(header::ACCESS_CONTROL_EXPOSE_HEADERS, HeaderValue::from_static("link, datamine-edition, retry-after"));
    }
    if api {
        // In headers, so that they come with tables and FASTA too.
        headers.insert(header::LINK, HeaderValue::from_static("<https://creativecommons.org/licenses/by/4.0/>; rel=\"license\""));
        headers.extend(HeaderValue::from_str(site.edition().name()).ok().map(|name| (header::HeaderName::from_static("datamine-edition"), name)));
    }
    if if open { path.starts_with("/search/") || path.starts_with("/cited/") } else { !(browse && may_be_listed(&path)) } {
        headers.insert("x-robots-tag", HeaderValue::from_static("noindex, nofollow"));
    }
    if !headers.contains_key(header::CACHE_CONTROL) {
        // Checked again each time, so a new edition shows at once. "private" keeps Cloudflare from storing what needs a sign-in.
        headers.insert(header::CACHE_CONTROL, HeaderValue::from_static("private, no-cache"));
    }
    response
}

/// Who sent a request to the API.
enum Asks {
    As(Caller),
    TooOften,
    /// They sent a key that is not good, and why it isn't.
    BadKey(&'static str),
    /// They sent a key that can't be checked right now.
    CannotTell,
}

async fn who_asks(site: &Site, headers: &HeaderMap) -> Asks {
    if let Some(person) = site.access.person(cookies(headers), now()) {
        return Asks::As(Caller::Person(person.id));
    }
    let address = headers.get("x-forwarded-for").and_then(|v| v.to_str().ok()).map(network);
    if let Some(sent) = headers.get(header::AUTHORIZATION) {
        let sent = sent.to_str().unwrap_or("");
        match site.keys.check(sent) {
            Pass::Yes(name) => return Asks::As(Caller::Key(format!("server:{name}"))),
            Pass::Reports => return Asks::As(Caller::Reports),
            Pass::TooMany => return Asks::TooOften,
            Pass::No => {}
        }
        let key = sent.split_once(' ').filter(|x| x.0.eq_ignore_ascii_case("bearer")).map_or("", |x| x.1.trim());
        let verdict = match site.account.whose(key) {
            Some(person) => Verdict::Good(person),
            None => site.members.whose(key, address.as_deref().unwrap_or("")).await,
        };
        return match verdict {
            Verdict::Good(person) if site.by_key.allows(&person) => Asks::As(Caller::Key(person)),
            Verdict::Good(_) | Verdict::TooMany => Asks::TooOften,
            Verdict::Bad(why) => Asks::BadKey(why),
            Verdict::Unsure => Asks::CannotTell,
        };
    }
    // The site's own pages ask several questions each, and nginx has a limit for them.
    let own_page = headers.get("sec-fetch-site").is_some_and(|v| v == "same-origin");
    let limit = match site.access {
        Access::SignedIn(_) => None,
        Access::Open => (!own_page).then_some(&site.by_address),
        Access::Browse(_) => Some(if own_page { &site.by_visitor } else { &site.by_address }),
    };
    if limit.is_some_and(|limit| address.is_some_and(|address| !limit.allows(&address))) { Asks::TooOften } else { Asks::As(Caller::Nobody) }
}

/// An address as limits count it. One household has a whole /64 of IPv6 addresses.
fn network(address: &str) -> String {
    match address.trim().parse::<std::net::Ipv6Addr>() {
        Ok(a) => a.segments()[..4].iter().map(|s| format!("{s:x}")).collect::<Vec<_>>().join(":"),
        Err(_) => address.trim().to_owned(),
    }
}

/// Runs background jobs one after another, until the site is gone.
fn work_on_jobs(site: &Weak<Site>, woken: &mpsc::Receiver<()>, runtime: &tokio::runtime::Handle) {
    loop {
        {
            let Some(site) = site.upgrade() else { return };
            let _ = site.account.tidy(now());
            while let Ok(Some(job)) = site.account.next() {
                let turn = std::cell::RefCell::new(None);
                let rest = || {
                    turn.replace(None);
                    turn.replace(runtime.block_on(site.after.acquire()).ok());
                    if site.account.is_wanted(&job.id) { Ok(()) } else { Err(Refusal::Bad("It was removed.".into())) }
                };
                let result = jobs::run(&site.account, &site.edition(), &job, &rest);
                let _ = site.account.finish(&job.id, result, now());
            }
        }
        if woken.recv_timeout(Duration::from_secs(3600)) == Err(mpsc::RecvTimeoutError::Disconnected) {
            return;
        }
    }
}

async fn start_job(State(site): State<Shared>, Extension(who): Extension<Caller>, body: Bytes) -> Response {
    // The request is read as the job will read it, so that a mistake is told now and not in an hour.
    let checked = body.clone();
    let response = answer(site.clone(), move |s| {
        let task = api::task(&checked)?;
        s.edition().can_narrow(task.narrow())?;
        Ok(Answer::Json(task.kind().into()))
    }).await;
    if response.status() != StatusCode::OK {
        return response;
    }
    saved(site, move |s| {
        let ask: serde_json::Value = serde_json::from_slice(&body).unwrap_or_default();
        s.account.add_job(&who, ask["kind"].as_str().unwrap_or(""), &ask, now())
    }).await
}

/// Sends whoever may read a file of a report on to private storage, at an address that is good for a few minutes.
async fn upload_file(State(site): State<Shared>, Extension(who): Extension<Caller>, InPath((id, name)): InPath<(String, String)>) -> Response {
    match tokio::task::spawn_blocking(move || site.uploads.file(&who, &id, &name, now())).await {
        Ok(Ok(address)) => (StatusCode::FOUND, [(header::LOCATION, address.as_str()), (header::CACHE_CONTROL, "no-store")]).into_response(),
        Ok(Err(why)) => refused(why),
        Err(_) => error(StatusCode::INTERNAL_SERVER_ERROR, "failed", "Something went wrong on our side."),
    }
}

/// A report of a sequencing run. It is always saved, never shown as a page of this site.
async fn run_report(State(site): State<Shared>, Extension(who): Extension<Caller>, InPath(id): InPath<String>, file: reports::File) -> Response {
    match tokio::task::spawn_blocking(move || site.reports.file(&who, &id, file)).await {
        Ok(Ok((kind, name, text))) => ([(header::CONTENT_TYPE, kind), (header::CACHE_CONTROL, "no-store"), (header::CONTENT_DISPOSITION, &format!("attachment; filename=\"{name}\""))], text).into_response(),
        Ok(Err(why)) => refused(why),
        Err(_) => error(StatusCode::INTERNAL_SERVER_ERROR, "failed", "Something went wrong on our side."),
    }
}

async fn job_results(State(site): State<Shared>, Extension(who): Extension<Caller>, InPath(id): InPath<String>, request: Request) -> Response {
    let (file, name) = match tokio::task::spawn_blocking(move || site.account.results(&who, &id)).await {
        Ok(Ok(found)) => found,
        Ok(Err(why)) => return refused(why),
        Err(_) => return error(StatusCode::INTERNAL_SERVER_ERROR, "failed", "Something went wrong on our side."),
    };
    match ServeFile::new_with_mime(file, &"application/gzip".parse().expect("a type")).try_call(request).await {
        Ok(mut response) => {
            response.headers_mut().extend(HeaderValue::from_str(&format!("attachment; filename=\"{name}\"")).ok().map(|v| (header::CONTENT_DISPOSITION, v)));
            response.into_response()
        }
        Err(_) => error(StatusCode::INTERNAL_SERVER_ERROR, "failed", "Something went wrong on our side."),
    }
}

async fn job_credits(State(site): State<Shared>, Extension(who): Extension<Caller>, InPath(id): InPath<String>, InQuery(q): InQuery<Query>) -> Response {
    let job = match site.account.job(&who, &id).and_then(|job| site.account.results(&who, &id).map(|_| job)) {
        Ok(job) => job,
        Err(why) => return refused(why),
    };
    answer(site, move |s| {
        let studies = std::fs::read(s.account.file(&id, "credits")).ok().and_then(|t| serde_json::from_slice::<Vec<serde_json::Value>>(&t).ok());
        api::credited(job["edition"].as_str().unwrap_or(""), &studies.ok_or_else(|| Refusal::Missing("the credits of this job are gone".into()))?, &q)
    }).await
}

/// A large file that pages load, packed once and kept: packing one again for every visitor takes up to half a second of a core.
/// A browser that has it already is told so.
async fn packed(site: Shared, headers: HeaderMap, name: &'static str, read: impl FnOnce(&Edition) -> std::io::Result<Vec<u8>> + Send + 'static) -> Response {
    let made = tokio::task::spawn_blocking(move || -> std::io::Result<(String, Bytes)> {
        let edition = site.edition();
        // Those who ask at the same time wait for the one that packs it.
        let mut place = site.packed[name].lock().expect("no thread stops while holding it");
        match &*place {
            Some((of, mark, file)) if std::ptr::eq(of.as_ptr(), Arc::as_ptr(&edition)) => return Ok((mark.clone(), file.clone())),
            _ => {}
        }
        let bytes = read(&edition)?;
        let mut pack = flate2::write::GzEncoder::new(Vec::new(), flate2::Compression::new(6));
        std::io::Write::write_all(&mut pack, &bytes)?;
        let mark = format!("W/\"{}\"", Sha256::digest(&bytes)[..8].iter().map(|b| format!("{b:02x}")).collect::<String>());
        let file = Bytes::from(pack.finish()?);
        *place = Some((Arc::downgrade(&edition), mark.clone(), file.clone()));
        Ok((mark, file))
    }).await;
    let (mark, file) = match made {
        Ok(Ok(made)) => made,
        Ok(Err(e)) if e.kind() == std::io::ErrorKind::NotFound => return error(StatusCode::NOT_FOUND, "not_found", "There is no such file."),
        _ => return error(StatusCode::INTERNAL_SERVER_ERROR, "failed", "Something went wrong on our side."),
    };
    let has = |name: header::HeaderName, what: &str| headers.get(name).and_then(|v| v.to_str().ok()).is_some_and(|v| v.contains(what));
    let about = [(header::ETAG, mark.clone()), (header::VARY, "accept-encoding".into())];
    if has(header::IF_NONE_MATCH, mark.trim_start_matches("W/")) {
        return (StatusCode::NOT_MODIFIED, about).into_response();
    }
    if has(header::ACCEPT_ENCODING, "gzip") {
        return (about, [(header::CONTENT_TYPE, "application/json"), (header::CONTENT_ENCODING, "gzip")], file).into_response();
    }
    match results::unpack(&file) {
        Ok(text) => (about, [(header::CONTENT_TYPE, "application/json")], text).into_response(),
        Err(_) => error(StatusCode::INTERNAL_SERVER_ERROR, "failed", "Something went wrong on our side."),
    }
}

/// The studies behind the papers that MycoMap Library holds, as site/edition/library.py last wrote them. The file is beside the editions, so a new one shows without a restart.
async fn library_studies(State(site): State<Shared>, request: Request) -> Response {
    let found = match site.library.studies() {
        Some(file) => ServeFile::new(file).try_call(request).await.ok().filter(|r| r.status() != StatusCode::NOT_FOUND),
        None => None,
    };
    found.map_or_else(|| error(StatusCode::NOT_FOUND, "not_found", "There is no such file yet."), IntoResponse::into_response)
}

fn error(status: StatusCode, code: &str, message: &str) -> Response {
    (status, axum::Json(json!({"error": {"code": code, "message": message}}))).into_response()
}

fn busy() -> Response {
    let mut busy = error(StatusCode::SERVICE_UNAVAILABLE, "busy", "Too many searches are running. Try again in a moment.");
    busy.headers_mut().insert(header::RETRY_AFTER, HeaderValue::from_static("10"));
    busy
}

/// Where a request waits for its turn.
enum Line {
    LookUp,
    Search,
    After,
}

/// Looks something up on a thread of its own, when a turn is free.
async fn answer(site: Shared, work: impl FnOnce(&Site) -> Result<Answer, Refusal> + Send + 'static) -> Response {
    answer_in(Line::LookUp, site, work).await
}

async fn answer_in(line: Line, site: Shared, work: impl FnOnce(&Site) -> Result<Answer, Refusal> + Send + 'static) -> Response {
    let s = site.clone();
    let (turns, wait) = match line {
        Line::LookUp => (&s.turns, WAIT),
        Line::Search => (&s.searching, SEARCH_WAIT),
        Line::After => (&s.after, SEARCH_WAIT),
    };
    let Ok(Ok(turn)) = tokio::time::timeout(wait, turns.acquire()).await else {
        return busy();
    };
    let result = tokio::task::spawn_blocking(move || work(&site)).await;
    drop(turn);
    match result {
        Ok(Ok(Answer::Json(value))) => axum::Json(value).into_response(),
        Ok(Ok(Answer::Text(kind, text))) => ([(header::CONTENT_TYPE, kind)], Body::from(text)).into_response(),
        Ok(Err(Refusal::Bad(message))) => error(StatusCode::BAD_REQUEST, "bad_request", &message),
        Ok(Err(Refusal::Missing(message))) => error(StatusCode::NOT_FOUND, "not_found", &message),
        Ok(Err(Refusal::Several(ids))) => (StatusCode::CONFLICT, axum::Json(json!({"error": {"code": "several", "message": "Several sequences start with that ID. Use more of it.", "ids": ids}}))).into_response(),
        Err(_) => error(StatusCode::INTERNAL_SERVER_ERROR, "failed", "Something went wrong on our side."),
    }
}

/// Refused until the list is ready: waiting for it would take the turns that everyone else's searches need.
async fn widespread(State(site): State<Shared>, InQuery(q): InQuery<Query>) -> Response {
    if site.edition().knows_without_specimen() {
        return answer(site, move |s| api::widespread(&s.edition(), &q)).await;
    }
    starting()
}

async fn genera(State(site): State<Shared>, InQuery(q): InQuery<Query>) -> Response {
    if site.edition().knows_genera() {
        return answer(site, move |s| api::genera(&s.edition(), &q)).await;
    }
    starting()
}

fn starting() -> Response {
    let mut wait = error(StatusCode::SERVICE_UNAVAILABLE, "starting", "DataMine has just started and is still working this list out. Try again in a minute.");
    wait.headers_mut().insert(header::RETRY_AFTER, HeaderValue::from_static("30"));
    wait
}

/// Starts a MycoBLAST search, or says how far it is. It never waits for the search, so it needs no turn.
async fn run_mycoblast(State(site): State<Shared>, headers: HeaderMap, body: Bytes) -> Response {
    let person = site.access.person(cookies(&headers), now());
    match site.mycoblast.ask(person.as_ref().map(|p| p.id.as_str()), &body) {
        Ok(value) => axum::Json(value).into_response(),
        Err(Refused(status, code, message)) => error(StatusCode::from_u16(status).expect("a status"), code, &message),
    }
}

fn refused(trees::Refused(status, code, message): trees::Refused) -> Response {
    error(StatusCode::from_u16(status).expect("a status"), code, &message)
}

/// Searches, saves the result with all that its page can ask for later, and answers with its ID. Everything in it comes from this server and
/// MycoMap.org's, and nothing but the sequence and the limit from whoever asks, so that it can be cited. `"cite": true` keeps it for good. `merged`
/// goes with that: the options of /merged, for what the page adds up past the matches that a search lists.
async fn save_result(State(site): State<Shared>, Extension(who): Extension<Caller>, body: Bytes) -> Response {
    let mut fields: serde_json::Value = serde_json::from_slice(&body).unwrap_or_default();
    let (cite, body) = match fields.as_object_mut().and_then(|f| f.remove("cite")) {
        None => (false, body), // what is wrong with it, if anything, is said below
        Some(serde_json::Value::Bool(cite)) => (cite, Bytes::from(fields.to_string())),
        Some(_) => return error(StatusCode::BAD_REQUEST, "bad_request", "cite is true or false"),
    };
    let merging = fields.as_object_mut().filter(|_| cite).and_then(|f| f.remove("merged")).filter(|m| !m.is_null());
    let body = if merging.is_some() { Bytes::from(fields.to_string()) } else { body };
    if let Err(why) = site.results.may_save(who.owner(), cite, now()) {
        return refused(why);
    }
    let made = Arc::new(std::sync::Mutex::new(None));
    let keep = made.clone();
    let response = answer_in(Line::Search, site.clone(), move |s| {
        *keep.lock().expect("no thread stops while holding it") = Some(api::to_save(&s.edition(), &body, merging)?);
        Ok(Answer::Json(json!({})))
    }).await;
    let result = made.lock().expect("no thread stops while holding it").take();
    let Some(mut result) = result else { return response };
    // MycoMap.org is asked, and the file packed, without holding a turn.
    saved(site, move |s| {
        result["names"] = s.current.about_search(&result["search"], &result["merged"]["answer"]["records"]);
        s.results.save(who.owner(), result, cite, now())
    }).await
}

async fn saved_result(State(site): State<Shared>, headers: HeaderMap, InPath(id): InPath<String>) -> Response {
    result_file(&headers, move || site.results.find(&id)).await
}

/// One sequence's result in a version of a search with a link.
async fn kept_result(State(site): State<Shared>, headers: HeaderMap, InPath((id, number, place)): InPath<(String, i64, i64)>) -> Response {
    result_file(&headers, move || site.results.kept(&id, number, place)).await
}

/// Answers with a saved file, packed if the reader takes that.
async fn result_file(headers: &HeaderMap, find: impl FnOnce() -> Result<(String, Vec<u8>), trees::Refused> + Send + 'static) -> Response {
    let unpacks = headers.get(header::ACCEPT_ENCODING).and_then(|v| v.to_str().ok()).is_some_and(|v| v.contains("gzip"));
    let found = tokio::task::spawn_blocking(move || find().and_then(|(sha256, packed)| Ok((sha256, if unpacks { packed } else { results::unpack(&packed)? })))).await;
    match found {
        Ok(Ok((sha256, file))) => {
            // It never changes. "private" keeps Cloudflare from storing it, so that a result that was removed is gone.
            let mut response = ([(header::CONTENT_TYPE, "application/json"), (header::CACHE_CONTROL, "private, max-age=86400"), (header::VARY, "accept-encoding")], [("datamine-sha256", sha256)], file).into_response();
            if unpacks {
                response.headers_mut().insert(header::CONTENT_ENCODING, HeaderValue::from_static("gzip"));
            }
            response
        }
        Ok(Err(why)) => refused(why),
        Err(_) => error(StatusCode::INTERNAL_SERVER_ERROR, "failed", "Something went wrong on our side."),
    }
}

impl Site {
    /// The versions of a search with a link, whether one more is being made, and why the last one could not be.
    fn versions(&self, id: &str) -> Result<serde_json::Value, trees::Refused> {
        // Looked at first: a version that is finished in between is then in the list.
        let (busy, failed) = match self.keeping.lock().expect("no thread stops while holding it").get(id) {
            Some(Keeping::Busy) => (true, None),
            Some(Keeping::Failed(why)) => (false, Some(why.clone())),
            None => (false, None),
        };
        Ok(json!({"versions": self.results.versions(id)?, "keeping": busy, "failed": failed}))
    }

    /// Takes a search for its results to be kept, or answers with what there is to say instead: its number if there is such a version, or that it is being made.
    fn take_to_keep(&self, id: &str, person: Option<String>, body: &[u8]) -> Result<Result<ToKeep, serde_json::Value>, trees::Refused> {
        let bad = |why: Refusal| trees::Refused(400, "bad_request", match why { Refusal::Bad(why) | Refusal::Missing(why) => why, Refusal::Several(_) => "that is not one search".into() });
        let mut ask: serde_json::Value = serde_json::from_slice(body).map_err(|e| trees::Refused(400, "bad_request", format!("the request is not JSON: {e}")))?;
        let reader = person.is_none();
        // For a reader who has not signed in the work counts as that of whoever made the search, and is done as their page asked for.
        let person = match person {
            Some(person) => person,
            None => {
                let (maker, wish) = self.searches.for_a_reader(id)?;
                let same = ["difference", "likely_errors", "non_fungi"].iter().all(|k| ask[*k] == wish[*k]);
                ask["merged"] = if same { wish["merged"].clone() } else { serde_json::Value::Null };
                maker
            }
        };
        let sequences = api::pasted(&self.searches.sequences(id)?).map_err(bad)?;
        let edition = self.edition();
        let (options, about) = api::version_of(&edition, &ask).map_err(bad)?;
        // What someone saw on their page is not what would be kept now.
        if ask["edition"] != edition.name() {
            return Err(trees::Refused(409, "renewed", "DataMine’s data was renewed after this search. Search again to keep its results.".into()));
        }
        let mut keeping = self.keeping.lock().expect("no thread stops while holding it");
        let versions = self.results.versions(id)?;
        if let Some(there) = versions.iter().find(|v| about.as_object().expect("an object").iter().all(|(k, x)| v[k] == *x)) {
            return Ok(Err(json!({"number": there["number"]})));
        }
        if matches!(keeping.get(id), Some(Keeping::Busy)) {
            return Ok(Err(json!({"keeping": true})));
        }
        if reader && !versions.is_empty() {
            return Err(trees::Refused(403, "sign_in_needed", "The results of this link are not kept with these settings. Sign in to search.".into()));
        }
        self.results.may_keep(id, &person, sequences.len(), now())?;
        keeping.retain(|_, k| matches!(k, Keeping::Busy));
        if keeping.len() >= MOST_WAITING {
            return Err(trees::Refused(503, "busy", "Too many results are waiting to be kept. Try again in a few minutes.".into()));
        }
        keeping.insert(id.to_owned(), Keeping::Busy);
        let merged = ask["merged"].as_array().cloned().unwrap_or_default();
        Ok(Ok(ToKeep { id: id.to_owned(), person, sequences, options, about, merged, edition }))
    }
}

/// A search whose results are to be kept. All of them come from one edition, also if the site goes on to the next one meanwhile.
struct ToKeep {
    id: String,
    person: String,
    sequences: Vec<String>,
    options: serde_json::Value,
    about: serde_json::Value,
    /// For each sequence, the options of /merged, for what the page adds up past the matches that a search lists.
    merged: Vec<serde_json::Value>,
    edition: Arc<Edition>,
}

/// Has the results of a search with a link kept, as its next version. The work goes on when whoever asked has left the page: people copy a link and go.
/// Like `save_result` it takes nothing from the browser but how to search. `edition` is the one that the page shows.
async fn keep_version(State(site): State<Shared>, headers: HeaderMap, InPath(id): InPath<String>, body: Bytes) -> Response {
    let person = site.access.person(cookies(&headers), now()).map(|p| p.id);
    let s = site.clone();
    let taken = match tokio::task::spawn_blocking(move || s.take_to_keep(&id, person, &body)).await {
        Ok(Ok(Ok(taken))) => taken,
        Ok(Ok(Err(there))) => return axum::Json(there).into_response(),
        Ok(Err(why)) => return refused(why),
        Err(_) => return error(StatusCode::INTERNAL_SERVER_ERROR, "failed", "Something went wrong on our side."),
    };
    tokio::spawn(async move {
        let id = taken.id.clone();
        // A task of its own, so that a search never stays marked as being kept.
        let failed = match tokio::spawn(make_version(site.clone(), taken)).await {
            Ok(Ok(())) => None,
            Ok(Err(why)) => Some(why.2),
            Err(_) => Some("Something went wrong on our side.".into()),
        };
        let mut keeping = site.keeping.lock().expect("no thread stops while holding it");
        match failed {
            None => keeping.remove(&id),
            Some(why) => keeping.insert(id, Keeping::Failed(why)),
        };
    });
    axum::Json(json!({"keeping": true})).into_response()
}

async fn make_version(site: Shared, job: ToKeep) -> Result<(), trees::Refused> {
    let broke = || trees::Refused(500, "failed", "Something went wrong on our side.".into());
    let _one = site.keeper.acquire().await.expect("it is never closed");
    let (job, mut results, mut failed) = (Arc::new(job), Vec::new(), None);
    for place in 0..job.sequences.len() {
        // It takes its turn for each sequence, so that a long list lets the charts and trees of others through.
        let turn = site.after.acquire().await.expect("it is never closed");
        let j = job.clone();
        let found = tokio::task::spawn_blocking(move || {
            let mut ask = j.options.clone();
            ask["sequence"] = j.sequences[place].as_str().into();
            let merging = j.merged.get(place).filter(|m| m.is_object()).cloned();
            api::to_save(&j.edition, ask.to_string().as_bytes(), merging)
        }).await.map_err(|_| broke())?;
        drop(turn);
        results.push(match found {
            Ok(mut result) => {
                let s = site.clone();
                tokio::task::spawn_blocking(move || {
                    result["names"] = s.current.about_search(&result["search"], &result["merged"]["answer"]["records"]);
                    result["matches"] = results::matches_shown(&result["search"], &result["names"]).into();
                    result
                }).await.map_err(|_| broke())?
            }
            // One of a list that can't be searched keeps its place, with the reason.
            Err(Refusal::Bad(why)) => {
                let result = json!({"format": crate::edition::whole::SHAPE, "edition": job.about["edition"], "difference": job.about["difference"], "sequence": job.sequences[place], "error": why});
                failed = Some(why);
                result
            }
            Err(_) => return Err(broke()),
        });
    }
    if let Some(why) = failed.filter(|_| results.iter().all(|r| !r["error"].is_null())) {
        return Err(trees::Refused(400, "bad_request", why));
    }
    let s = site.clone();
    tokio::task::spawn_blocking(move || s.results.keep(&job.id, &job.person, &job.about, results, now())).await.map_err(|_| broke())??;
    Ok(())
}

/// The page of a search with a link. It tells itself apart for a reader who has not signed in, who can look at the kept results and search nothing.
async fn linked_search(State(site): State<Shared>, headers: HeaderMap) -> Response {
    if site.access.lets_in(cookies(&headers), now()) {
        return site.page("search", StatusCode::OK);
    }
    ([(header::CONTENT_TYPE, "text/html; charset=utf-8")], site.pages["search"].replacen("<body>", "<body data-reader>", 1)).into_response()
}

async fn save_search(State(site): State<Shared>, headers: HeaderMap, body: Bytes) -> Response {
    let person = site.access.person(cookies(&headers), now());
    saved(site, move |s| {
        let mut made = s.searches.save(person.as_ref().map(|p| p.id.as_str()), &body, s.edition().name(), now())?;
        // The same text can have been searched before in this edition, and its link used.
        made["versions"] = s.results.versions(made["id"].as_str().expect("it has an ID"))?.into();
        Ok(made)
    }).await
}

/// Only this site's own pages send feedback: another site can't have its visitors do it.
async fn send_feedback(State(site): State<Shared>, headers: HeaderMap, body: Bytes) -> Response {
    if headers.get("sec-fetch-site").is_some_and(|v| v != "same-origin") {
        return error(StatusCode::FORBIDDEN, "other_site", "Feedback is sent from DataMine's own pages.");
    }
    let from = network(headers.get("x-forwarded-for").and_then(|v| v.to_str().ok()).unwrap_or(""));
    saved(site, move |s| s.feedback.save(&from, &body, s.edition().name(), now())).await
}

async fn saved_search(State(site): State<Shared>, InPath(id): InPath<String>) -> Response {
    saved(site, move |s| {
        let mut found = s.searches.find(&id, s.edition().name())?;
        found["versions"] = s.results.versions(&id)?.into();
        Ok(found)
    }).await
}

async fn saved(site: Shared, work: impl FnOnce(&Site) -> Result<serde_json::Value, trees::Refused> + Send + 'static) -> Response {
    match tokio::task::spawn_blocking(move || work(&site)).await {
        Ok(Ok(value)) => axum::Json(value).into_response(),
        Ok(Err(why)) => refused(why),
        Err(_) => error(StatusCode::INTERNAL_SERVER_ERROR, "failed", "Something went wrong on our side."),
    }
}

/// Picks the sequences for a tree and starts it, or says how far it is. "method" is fast or full; the other options are those of /tree-sequences.
async fn build_tree(State(site): State<Shared>, headers: HeaderMap, body: Bytes) -> Response {
    let person = site.access.person(cookies(&headers), now());
    let person = match site.trees.may_ask(person.as_ref().map(|p| p.id.as_str())) {
        Ok(person) => person,
        Err(why) => return refused(why),
    };
    let mut ask: serde_json::Value = serde_json::from_slice(&body).unwrap_or_default();
    let full = match ask.as_object_mut().and_then(|a| a.remove("method")) {
        None => false,
        Some(m) if m == "fast" => false,
        Some(m) if m == "full" => true,
        Some(_) => return error(StatusCode::BAD_REQUEST, "bad_request", "method is fast or full"),
    };
    let picked = Arc::new(std::sync::Mutex::new(None));
    let keep = picked.clone();
    let response = answer_in(Line::After, site.clone(), move |s| {
        let (bases, mut wish) = api::wish(&ask)?;
        *keep.lock().expect("no thread stops while holding it") = Some(s.edition().for_tree(&bases, &mut wish)?);
        Ok(Answer::Json(json!({})))
    }).await;
    let found = picked.lock().expect("no thread stops while holding it").take();
    match found.map(|about| site.trees.build(&person, about, full)) {
        None => response,
        Some(Ok(value)) => axum::Json(value).into_response(),
        Some(Err(why)) => refused(why),
    }
}

async fn look_at_tree(State(site): State<Shared>, headers: HeaderMap, InPath(key): InPath<String>) -> Response {
    let person = site.access.person(cookies(&headers), now());
    if let Err(why) = site.trees.may_ask(person.as_ref().map(|p| p.id.as_str())) {
        return refused(why);
    }
    match site.trees.look(&key) {
        Some(value) => axum::Json(value).into_response(),
        None => error(StatusCode::NOT_FOUND, "not_found", "That tree is no longer kept. Build it again."),
    }
}

/// Waits on mycomap.org, so it doesn't take one of the turns that searches of our own data need.
async fn about_species(State(site): State<Shared>, InPath(name): InPath<String>) -> Response {
    match tokio::task::spawn_blocking(move || site.species.about(&name)).await {
        Ok(Some(value)) => axum::Json(value).into_response(),
        Ok(None) => error(StatusCode::BAD_REQUEST, "bad_request", "That is not a scientific name."),
        Err(_) => error(StatusCode::INTERNAL_SERVER_ERROR, "failed", "It could not be looked up. Try again in a moment."),
    }
}

async fn me(State(site): State<Shared>, headers: HeaderMap) -> Response {
    let person = site.access.person(cookies(&headers), now());
    axum::Json(json!({"signed_in": person.is_some(), "can_sign_in": site.access.can_sign_in(), "files": person.is_some() || matches!(site.access, Access::Open), "name": person.and_then(|p| p.name)})).into_response()
}

async fn sign_out(State(site): State<Shared>, headers: HeaderMap) -> Response {
    reply(site.access.sign_out(headers.get(header::ORIGIN).and_then(|v| v.to_str().ok())))
}

fn reply(r: Reply) -> Response {
    let mut response = (StatusCode::from_u16(r.status).expect("a status"), [(header::CACHE_CONTROL, "no-store")], r.message).into_response();
    let headers = response.headers_mut();
    if let Some(to) = r.location.and_then(|l| HeaderValue::from_str(&l).ok()) {
        headers.insert(header::LOCATION, to);
    }
    for c in r.cookies {
        headers.append(header::SET_COOKIE, HeaderValue::from_str(&c).expect("a cookie of plain characters"));
    }
    response
}
