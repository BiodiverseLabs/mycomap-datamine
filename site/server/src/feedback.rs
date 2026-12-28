//! What people write in the Feedback panel, which is on every page and needs no account.
//!
//! A message is saved first and emailed afterwards, so none is lost while email is not set up or doesn't work: those that wait are tried
//! again until they are sent. Nothing is kept about the sender but what they typed. Their network address is used to limit how many
//! messages come from one place, and only in memory.

use crate::account::Rate;
use crate::edition::Failure;
use crate::trees::Refused;
use lettre::{message::{header::ContentType, Mailbox}, transport::smtp::{authentication::Credentials, extension::ClientId}, Message, SmtpTransport, Transport};
use rusqlite::{params, Connection, OptionalExtension};
use serde_json::{json, Value};
use std::path::Path;
use std::sync::{mpsc, Mutex};
use std::time::Duration;

const LONGEST_MESSAGE: usize = 4000;
const LONGEST_EMAIL: usize = 254;
const LONGEST_PAGE: usize = 500;
/// Most messages from one network in an hour, and from everyone in a day.
const MOST_AN_HOUR: usize = 10;
const MOST_A_DAY: i64 = 300;
/// Most emails in a day. The mailbox they are sent from may have other work and a limit of its own; the rest go the next day.
const MOST_EMAILS: i64 = 50;
const DAY: i64 = 24 * 60 * 60;
/// How long to wait before an email that failed is tried again.
const AGAIN: Duration = Duration::from_secs(10 * 60);
const TOLD_AGAIN: i64 = 3 * DAY;
const TO: &str = "info@mycomap.org";
const SERVER: &str = "smtps://smtp.gmail.com:465";

struct Mail {
    server: SmtpTransport,
    from: Mailbox,
    to: Mailbox,
    /// Where the site is, for a link to the page that a message is about.
    origin: String,
}

pub struct Feedback {
    db: Option<Mutex<Connection>>,
    mail: Option<Mail>,
    by_network: Rate,
    waker: Mutex<Option<mpsc::Sender<()>>>,
}

impl Default for Feedback {
    fn default() -> Feedback {
        Feedback { db: None, mail: None, by_network: Rate::per(MOST_AN_HOUR, Duration::from_secs(3600)), waker: Mutex::default() }
    }
}

struct Waiting {
    id: i64,
    made: String,
    kind: String,
    message: String,
    email: Option<String>,
    page: Option<String>,
    edition: String,
}

fn broken(e: rusqlite::Error) -> Refused {
    eprintln!("feedback: {e}");
    Refused(500, "failed", "Something went wrong on our side.".into())
}

impl Mail {
    /// None without a password. Gmail shows an app password in groups of four letters, and takes it without the spaces.
    fn from_env(get: impl Fn(&str) -> Option<String>) -> Result<Option<Mail>, String> {
        let set = |name: &str| get(name).map(|v| v.trim().to_owned()).filter(|v| !v.is_empty());
        let (user, password) = match (set("DATAMINE_MAIL_USER"), set("DATAMINE_MAIL_PASSWORD")) {
            (None, None) => return Ok(None),
            (Some(user), Some(password)) => (user, password.replace(' ', "")),
            _ => return Err("DATAMINE_MAIL_USER and DATAMINE_MAIL_PASSWORD are needed together".into()),
        };
        let address = |name: &str, text: &str| text.parse::<Mailbox>().map_err(|e| format!("{name} is not an email address: {e}"));
        let from = address("DATAMINE_MAIL_FROM", &set("DATAMINE_MAIL_FROM").unwrap_or_else(|| user.clone()))?;
        let to = address("DATAMINE_FEEDBACK_TO", &set("DATAMINE_FEEDBACK_TO").unwrap_or_else(|| TO.into()))?;
        let server = set("DATAMINE_MAIL_SERVER").unwrap_or_else(|| SERVER.into());
        // The password never crosses a network unencrypted.
        if !server.starts_with("smtps://") && !server.starts_with("smtp://127.0.0.1:") {
            return Err("DATAMINE_MAIL_SERVER starts with smtps://".into());
        }
        let server = SmtpTransport::from_url(&server).map_err(|e| format!("DATAMINE_MAIL_SERVER: {e}"))?
            .credentials(Credentials::new(user, password)).hello_name(ClientId::Domain("datamine.mycomap.org".into())).timeout(Some(Duration::from_secs(30))).build();
        let origin = set("DATAMINE_PUBLIC_ORIGIN").unwrap_or_else(|| "https://datamine.mycomap.org".into());
        Ok(Some(Mail { server, from: Mailbox::new(Some("MycoMap DataMine".into()), from.email), to, origin: origin.trim_end_matches('/').to_owned() }))
    }

    fn send(&self, m: &Waiting) -> Result<(), Failure> {
        let kind = match m.kind.as_str() { "idea" => "Idea", "problem" => "Problem", _ => "Question" };
        let page = m.page.as_ref().map_or("not included".into(), |p| format!("{}{p}", self.origin));
        let sender = m.email.as_ref().map_or("no address was left".into(), |e| format!("{e} (as typed, not checked)"));
        let text = format!("{}\n\n--\nKind: {kind}\nFrom: {sender}\nPage: {page}\nSent: {} UTC\nEdition: {}\n", m.message, m.made, m.edition);
        // The number in the subject keeps a mail program from joining all messages into one conversation.
        let mut email = Message::builder().from(self.from.clone()).to(self.to.clone()).subject(format!("DataMine feedback {}: {kind}", m.id))
            .message_id(Some(format!("<feedback-{}@datamine.mycomap.org>", m.id))).header(ContentType::TEXT_PLAIN);
        if let Some(address) = m.email.as_ref().and_then(|e| e.parse().ok()) {
            email = email.reply_to(Mailbox::new(None, address));
        }
        self.server.send(&email.body(text)?)?;
        Ok(())
    }
}

impl Feedback {
    /// Reads `DATAMINE_FEEDBACK`, the file messages are kept in, and the settings of the mailbox that sends them on. Without a file there is
    /// no feedback; without a mailbox messages are only kept.
    pub fn from_env(get: impl Fn(&str) -> Option<String>) -> (Feedback, Vec<String>) {
        let (mut feedback, mut alerts) = (Feedback::default(), Vec::new());
        if let Some(file) = get("DATAMINE_FEEDBACK").filter(|f| !f.is_empty()) {
            match Self::store(Path::new(&file)) {
                Ok(db) => feedback.db = Some(Mutex::new(db)),
                Err(e) => alerts.push(format!("DATAMINE_FEEDBACK: {file} can't be opened, so nobody can send feedback: {e}")),
            }
        }
        match Mail::from_env(get) {
            Ok(mail) => feedback.mail = mail,
            Err(why) => alerts.push(format!("{why}. Feedback is kept and not emailed.")),
        }
        (feedback, alerts)
    }

    fn store(file: &Path) -> Result<Connection, Failure> {
        let db = Connection::open(file)?;
        // `spam`: a program filled in the field that people don't see. `emailed` is empty while a message waits.
        db.execute_batch("pragma journal_mode = wal;
            create table if not exists message (id integer primary key autoincrement, made integer not null, kind text not null, message text not null, email text, page text, edition text not null,
                spam integer not null, emailed integer, tries integer not null default 0);
            create index if not exists message_made on message (made);")?;
        Ok(db)
    }

    pub fn emails(&self) -> bool {
        self.db.is_some() && self.mail.is_some()
    }

    pub fn wake_with(&self, sender: mpsc::Sender<()>) {
        *self.waker.lock().unwrap_or_else(|e| e.into_inner()) = Some(sender);
    }

    fn db(&self) -> Result<std::sync::MutexGuard<'_, Connection>, Refused> {
        let db = self.db.as_ref().ok_or_else(|| Refused(503, "not_set_up", "Feedback is not switched on here yet.".into()))?;
        Ok(db.lock().unwrap_or_else(|e| e.into_inner()))
    }

    /// Saves one message. `network` is where it came from, for the limit.
    pub fn save(&self, network: &str, body: &[u8], edition: &str, now: i64) -> Result<Value, Refused> {
        let bad = |why: &str| Refused(400, "bad_request", why.into());
        let mut db = self.db()?;
        let ask: Value = serde_json::from_slice(body).map_err(|_| bad("The request is not JSON."))?;
        let kind = ask["kind"].as_str().filter(|k| ["idea", "problem", "question"].contains(k)).ok_or_else(|| bad("The kind is idea, problem or question."))?;
        let message = ask["message"].as_str().map(str::trim).filter(|m| !m.is_empty()).ok_or_else(|| bad("Write a few words first."))?;
        if message.chars().count() > LONGEST_MESSAGE {
            return Err(bad(&format!("A message has at most {LONGEST_MESSAGE} characters.")));
        }
        let email = ask["email"].as_str().map(str::trim).filter(|e| !e.is_empty());
        if email.is_some_and(|e| e.len() > LONGEST_EMAIL || e.contains(|c: char| c.is_whitespace() || c.is_control()) || !e.split_once('@').is_some_and(|(name, host)| !name.is_empty() && host.contains('.'))) {
            return Err(bad("That email address doesn’t look complete."));
        }
        // An odd page is left out: the message matters more.
        let page = ask["page"].as_str().filter(|p| p.starts_with('/') && p.len() <= LONGEST_PAGE && !p.contains(|c: char| c.is_whitespace() || c.is_control()));
        let spam = ask["website"].as_str().is_some_and(|w| !w.is_empty());
        if !self.by_network.allows(network) {
            return Err(Refused(429, "too_many", "That is a lot of messages in an hour. Please try again later.".into()));
        }
        let db = db.transaction().map_err(broken)?;
        // Sent again because the first answer got lost on the way.
        let there: Option<i64> = db.query_row("select id from message where made > ? and kind = ? and message = ? and email is ? and page is ?", params![now - DAY, kind, message, email, page], |r| r.get(0)).optional().map_err(broken)?;
        if there.is_some() {
            return Ok(json!({"saved": true}));
        }
        let today: i64 = db.query_row("select count(*) from message where made > ? and spam = ?", params![now - DAY, spam], |r| r.get(0)).map_err(broken)?;
        if today >= MOST_A_DAY {
            return Err(Refused(429, "too_many", "We got more messages today than we can take. Please try again tomorrow.".into()));
        }
        db.execute("insert into message (made, kind, message, email, page, edition, spam) values (?, ?, ?, ?, ?, ?, ?)", params![now, kind, message, email, page, edition, spam]).map_err(broken)?;
        db.commit().map_err(broken)?;
        if let Some(waker) = self.waker.lock().unwrap_or_else(|e| e.into_inner()).as_ref() {
            let _ = waker.send(());
        }
        Ok(json!({"saved": true}))
    }

    /// Emails something the site itself noticed. The same words are not sent again for some days.
    pub fn tell(&self, text: &str, page: &str, edition: &str, now: i64) {
        let Ok(db) = self.db() else { return };
        let text: String = text.trim().chars().take(LONGEST_MESSAGE).collect();
        let added = db.execute("insert into message (made, kind, message, page, edition, spam) select ?1, 'problem', ?2, ?3, ?4, 0 where not exists (select 1 from message where message = ?2 and made > ?5)",
            params![now, text, page, edition, now - TOLD_AGAIN]);
        drop(db);
        match added {
            Ok(0) => {}
            Ok(_) => if let Some(waker) = self.waker.lock().unwrap_or_else(|e| e.into_inner()).as_ref() { let _ = waker.send(()); },
            Err(e) => eprintln!("feedback: {e}"),
        }
    }

    /// The message to email next: the one that failed least often, then the oldest. None if there is none, or today's emails are used up.
    fn next(&self, now: i64) -> rusqlite::Result<Option<Waiting>> {
        let Ok(db) = self.db() else { return Ok(None) };
        let today: i64 = db.query_row("select count(*) from message where emailed > ?", [now - DAY], |r| r.get(0))?;
        if today >= MOST_EMAILS {
            return Ok(None);
        }
        db.query_row("select id, datetime(made, 'unixepoch'), kind, message, email, page, edition from message where emailed is null and spam = 0 order by tries, id limit 1", [],
            |r| Ok(Waiting { id: r.get(0)?, made: r.get(1)?, kind: r.get(2)?, message: r.get(3)?, email: r.get(4)?, page: r.get(5)?, edition: r.get(6)? })).optional()
    }

    /// Emails the messages that wait. Answers how long to wait before looking again, if no new message comes first.
    pub fn send_waiting(&self, now: impl Fn() -> i64) -> Duration {
        let Some(mail) = &self.mail else { return AGAIN };
        loop {
            // A new message waits for no email: the file is not locked while one is sent.
            let result = match self.next(now()) {
                Ok(None) => return AGAIN,
                Ok(Some(m)) => {
                    let sent = mail.send(&m);
                    let noted = match (&sent, self.db()) {
                        (Ok(()), Ok(db)) => db.execute("update message set emailed = ? where id = ?", [now(), m.id]),
                        (Err(_), Ok(db)) => db.execute("update message set tries = tries + 1 where id = ?", [m.id]),
                        _ => Ok(0),
                    };
                    sent.map_err(|e| format!("message {}: {e}", m.id)).and_then(|()| noted.map(drop).map_err(|e| e.to_string()))
                }
                Err(e) => Err(e.to_string()),
            };
            if let Err(why) = result {
                eprintln!("feedback is not emailed, and is tried again in {} minutes: {why}", AGAIN.as_secs() / 60);
                return AGAIN;
            }
        }
    }
}
