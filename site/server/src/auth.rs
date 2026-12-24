//! Signing in with a mycomap.org account.
//!
//! DataMine has no accounts of its own. mycomap.org vouches for a person through its sign-in bridge, as it does for Atlas,
//! Vision and Library, and DataMine keeps a session of its own after that:
//!
//!   GET /auth/dev-bridge/start      makes a nonce, keeps it in a short-lived cookie, sends the browser to mycomap.org
//!   (mycomap.org)                   signs {v, sub, aud, nonce, iat, exp, name} with its private key and sends the browser back
//!   GET /auth/dev-bridge/callback   checks the signature with the public key, the audience and the nonce, and sets the session
//!
//! A token is base64url(JSON) "." base64url(Ed25519 signature of that text), good for 60 seconds. Only the public key is here,
//! so this server can check a token but never make one.

use base64::{engine::general_purpose::URL_SAFE_NO_PAD, Engine};
use ed25519_dalek::{pkcs8::DecodePublicKey, Signature, VerifyingKey};
use hmac::{Hmac, Mac};
use serde_json::{json, Value};
use sha2::Sha256;
use std::time::{SystemTime, UNIX_EPOCH};

const SESSION_COOKIE: &str = "__Host-datamine_session";
const NONCE_COOKIE: &str = "__Host-datamine_nonce";
const SESSION_SECONDS: i64 = 14 * 24 * 3600;
const NONCE_SECONDS: i64 = 600;
const SHORTEST_SECRET: usize = 32;

pub struct Bridge {
    /// This site, such as https://datamine.mycomap.org
    pub origin: String,
    /// The site that vouches for people, https://mycomap.org
    pub issuer: String,
    pub key: VerifyingKey,
    pub secret: String,
}

/// Who may read the site.
pub enum Access {
    /// Anyone, everything that needs no account. For a developer's own machine: nobody can sign in here.
    Open,
    /// Anyone may read the pages. Searches, file downloads and the rest of the API are for people signed in (`site::for_visitors`).
    Browse(Option<Bridge>),
    /// People signed in with a MycoMap account. Without a bridge nobody can sign in, and nobody gets in.
    SignedIn(Option<Bridge>),
}

#[derive(Clone, Debug, PartialEq)]
pub struct Person {
    /// The number of their account on mycomap.org.
    pub id: String,
    pub name: Option<String>,
}

/// An answer of the sign-in routes.
#[derive(Debug)]
pub struct Reply {
    pub status: u16,
    pub location: Option<String>,
    pub cookies: Vec<String>,
    pub message: &'static str,
}

impl Reply {
    fn refuse(status: u16, message: &'static str) -> Reply {
        Reply { status, location: None, cookies: Vec::new(), message }
    }
}

pub fn now() -> i64 {
    SystemTime::now().duration_since(UNIX_EPOCH).expect("the clock is past 1970").as_secs() as i64
}

/// Scheme and host of an address without a path. https everywhere; http only on this machine.
fn origin_of(url: &str) -> Option<String> {
    let url = url.trim().trim_end_matches('/').to_ascii_lowercase();
    let (scheme, host) = url.split_once("://")?;
    let name = host.split(':').next()?;
    let plain = !host.is_empty() && host.bytes().all(|c| c.is_ascii_alphanumeric() || b".-:".contains(&c));
    (plain && (scheme == "https" || scheme == "http" && ["localhost", "127.0.0.1"].contains(&name))).then_some(url)
}

impl Access {
    /// Reads DATAMINE_ACCESS (signin, the default, browse or open), DATAMINE_PUBLIC_ORIGIN, DATAMINE_SIGNIN_ISSUER,
    /// DATAMINE_SESSION_SECRET and DATAMINE_BRIDGE_PUBLIC_KEY. Anything missing keeps people out and is said at the start.
    pub fn from_env(get: impl Fn(&str) -> Option<String>) -> (Access, Vec<String>) {
        let mut alerts = Vec::new();
        let mut browse = false;
        match get("DATAMINE_ACCESS").as_deref().unwrap_or("signin") {
            "open" => return (Access::Open, alerts),
            "browse" => browse = true,
            "signin" => {}
            other => alerts.push(format!("DATAMINE_ACCESS is {other:?}, not signin, browse or open: signin is used")),
        }
        let origin = get("DATAMINE_PUBLIC_ORIGIN").and_then(|u| origin_of(&u));
        let issuer = origin_of(get("DATAMINE_SIGNIN_ISSUER").as_deref().unwrap_or("https://mycomap.org"));
        let secret = get("DATAMINE_SESSION_SECRET").filter(|s| s.len() >= SHORTEST_SECRET);
        let key = get("DATAMINE_BRIDGE_PUBLIC_KEY").and_then(|pem| VerifyingKey::from_public_key_pem(pem.trim().replace("\\n", "\n").as_str()).ok());
        for (missing, what) in [
            (origin.is_none(), "DATAMINE_PUBLIC_ORIGIN is not an https origin such as https://datamine.mycomap.org"),
            (issuer.is_none(), "DATAMINE_SIGNIN_ISSUER is not an https origin"),
            (secret.is_none(), "DATAMINE_SESSION_SECRET is missing or shorter than 32 characters"),
            (key.is_none(), "DATAMINE_BRIDGE_PUBLIC_KEY is not an Ed25519 public key in PEM form"),
        ] {
            if missing {
                alerts.push(format!("{what}: nobody can sign in"));
            }
        }
        let bridge = match (origin, issuer, secret, key) {
            (Some(origin), Some(issuer), Some(secret), Some(key)) => Some(Bridge { origin, issuer, key, secret }),
            _ => None,
        };
        (if browse { Access::Browse(bridge) } else { Access::SignedIn(bridge) }, alerts)
    }

    fn bridge(&self) -> Option<&Bridge> {
        match self {
            Access::SignedIn(bridge) | Access::Browse(bridge) => bridge.as_ref(),
            Access::Open => None,
        }
    }

    /// The site that vouches for people, which may also show the search results inside its own pages.
    pub fn issuer(&self) -> &str {
        self.bridge().map_or("https://mycomap.org", |b| &b.issuer)
    }

    pub fn person(&self, cookies: &str, now: i64) -> Option<Person> {
        let session = self.bridge()?.unseal(cookie(cookies, SESSION_COOKIE)?, "session", now)?;
        Some(Person { id: session["sub"].as_str()?.to_owned(), name: session["name"].as_str().map(str::to_owned) })
    }

    pub fn can_sign_in(&self) -> bool {
        self.bridge().is_some()
    }

    /// Whether this person may open everything that is not kept to somebody's account.
    pub fn lets_in(&self, cookies: &str, now: i64) -> bool {
        matches!(self, Access::Open) || self.person(cookies, now).is_some()
    }

    pub fn start(&self, return_to: &str, now: i64) -> Reply {
        let Some(bridge) = self.bridge() else { return Reply::refuse(503, "Signing in is not set up on this server.") };
        let mut random = [0u8; 24];
        getrandom::fill(&mut random).expect("the system gives random bytes");
        let nonce = URL_SAFE_NO_PAD.encode(random);
        let kept = bridge.seal(json!({"k": "nonce", "n": nonce, "r": safe_path(return_to), "exp": now + NONCE_SECONDS}));
        let aud = bridge.origin.replace(':', "%3A").replace('/', "%2F");
        Reply {
            status: 302,
            location: Some(format!("{}/auth/dev-bridge/authorize?nonce={nonce}&aud={aud}", bridge.issuer)),
            cookies: vec![set_cookie(NONCE_COOKIE, &kept, NONCE_SECONDS)],
            message: "",
        }
    }

    /// The nonce cookie is cleared whatever happens, so a nonce works once. A refusal is never a redirect.
    /// Someone who is signed in already and comes back a second time (an old page of mycomap.org, the back button) goes on to the home page:
    /// their token is not read, and their session stays as it was.
    pub fn callback(&self, cookies: &str, token: &str, now: i64) -> Reply {
        let Some(bridge) = self.bridge() else { return Reply::refuse(503, "Signing in is not set up on this server.") };
        let clear = set_cookie(NONCE_COOKIE, "", 0);
        let refuse = |message| Reply { status: 400, location: None, cookies: vec![clear.clone()], message };
        let Some(started) = cookie(cookies, NONCE_COOKIE).and_then(|c| bridge.unseal(c, "nonce", now)) else {
            if self.person(cookies, now).is_some() {
                return Reply { status: 302, location: Some("/".into()), cookies: vec![clear], message: "" };
            }
            return refuse("This sign-in expired or was started in another browser. Please sign in again.");
        };
        let claims = match bridge.verify(token, started["n"].as_str().unwrap_or(""), now) {
            Ok(claims) => claims,
            Err(reason) => {
                eprintln!("sign-in: refused a token: {reason}");
                return refuse(if reason == "expired" { "This sign-in took too long. Please sign in again." } else { "Sign-in failed. Please sign in again." });
            }
        };
        let session = bridge.seal(json!({"k": "session", "sub": claims["sub"], "name": clean_name(&claims["name"]), "exp": now + SESSION_SECONDS}));
        Reply {
            status: 302,
            location: Some(safe_path(started["r"].as_str().unwrap_or("/"))),
            cookies: vec![clear, set_cookie(SESSION_COOKIE, &session, SESSION_SECONDS)],
            message: "",
        }
    }

    /// Only for a page of this site: another site could otherwise sign a visitor out.
    pub fn sign_out(&self, origin: Option<&str>) -> Reply {
        match self.bridge() {
            Some(bridge) if origin == Some(bridge.origin.as_str()) => Reply { status: 303, location: Some("/signin".into()), cookies: vec![set_cookie(SESSION_COOKIE, "", 0)], message: "" },
            _ => Reply::refuse(403, "Sign out from this site's own pages."),
        }
    }
}

impl Bridge {
    fn mac(&self, text: &str) -> Hmac<Sha256> {
        let mut mac = Hmac::<Sha256>::new_from_slice(self.secret.as_bytes()).expect("a key of any length");
        mac.update(text.as_bytes());
        mac
    }

    /// base64url(JSON) "." base64url(HMAC-SHA256 with this site's secret)
    fn seal(&self, value: Value) -> String {
        let body = URL_SAFE_NO_PAD.encode(value.to_string());
        let mac = URL_SAFE_NO_PAD.encode(self.mac(&body).finalize().into_bytes());
        format!("{body}.{mac}")
    }

    fn unseal(&self, sealed: &str, kind: &str, now: i64) -> Option<Value> {
        let (body, mac) = sealed.split_once('.')?;
        self.mac(body).verify_slice(&URL_SAFE_NO_PAD.decode(mac).ok()?).ok()?; // in constant time
        let value: Value = serde_json::from_slice(&URL_SAFE_NO_PAD.decode(body).ok()?).ok()?;
        (value["k"] == kind && value["exp"].as_i64()? > now).then_some(value)
    }

    fn verify(&self, token: &str, nonce: &str, now: i64) -> Result<Value, &'static str> {
        let (body, signature) = token.split_once('.').ok_or("malformed")?;
        let signature = URL_SAFE_NO_PAD.decode(signature).ok().and_then(|s| Signature::from_slice(&s).ok()).ok_or("signature")?;
        self.key.verify_strict(body.as_bytes(), &signature).map_err(|_| "signature")?;
        let claims: Value = URL_SAFE_NO_PAD.decode(body).ok().and_then(|b| serde_json::from_slice(&b).ok()).ok_or("malformed")?;
        let exp = claims["exp"].as_i64().ok_or("malformed")?;
        if claims["v"] != 1 || claims["sub"].as_str().is_none_or(str::is_empty) {
            return Err("malformed");
        }
        if exp < now || claims["iat"].as_i64().is_some_and(|t| t > now + 30) {
            return Err("expired");
        }
        if claims["aud"] != self.origin.as_str() {
            return Err("audience");
        }
        if nonce.is_empty() || claims["nonce"] != nonce {
            return Err("nonce");
        }
        Ok(claims)
    }
}

/// The first cookie of that name.
fn cookie<'a>(header: &'a str, name: &str) -> Option<&'a str> {
    header.split(';').filter_map(|c| c.trim().split_once('=')).find(|c| c.0 == name).map(|c| c.1)
}

/// __Host- makes a browser refuse the cookie unless it is Secure, for this host only and for every path.
fn set_cookie(name: &str, value: &str, seconds: i64) -> String {
    format!("{name}={value}; Max-Age={seconds}; Path=/; Secure; HttpOnly; SameSite=Lax")
}

/// A path on this site, or "/". Browsers read "//" as another host and "\" as a slash, and drop control characters.
pub fn safe_path(path: &str) -> String {
    let fine = path.starts_with('/') && !path.starts_with("//") && path.len() <= 2000 && path.bytes().all(|c| (b'!'..=b'~').contains(&c) && c != b'\\');
    if fine { path.to_owned() } else { "/".into() }
}

fn clean_name(name: &Value) -> Option<String> {
    let name: String = name.as_str()?.chars().filter(|c| !c.is_control()).take(100).collect();
    let name = name.trim();
    (!name.is_empty() && !name.contains('@')).then(|| name.to_owned())
}

#[cfg(test)]
mod tests {
    use super::*;
    use ed25519_dalek::{pkcs8::{spki::der::pem::LineEnding, EncodePublicKey}, Signer, SigningKey};

    const HERE: &str = "https://datamine.mycomap.org";

    fn signer() -> SigningKey {
        SigningKey::from_bytes(&[7; 32])
    }

    fn access() -> Access {
        let pem = signer().verifying_key().to_public_key_pem(LineEnding::LF).unwrap();
        let (access, alerts) = Access::from_env(|k| Some(match k {
            "DATAMINE_PUBLIC_ORIGIN" => HERE.into(),
            "DATAMINE_SESSION_SECRET" => "s".repeat(40),
            "DATAMINE_BRIDGE_PUBLIC_KEY" => pem.replace('\n', "\\n"),
            _ => return None,
        }));
        assert!(alerts.is_empty(), "{alerts:?}");
        access
    }

    fn token(claims: Value, key: &SigningKey) -> String {
        let body = URL_SAFE_NO_PAD.encode(claims.to_string());
        format!("{body}.{}", URL_SAFE_NO_PAD.encode(key.sign(body.as_bytes()).to_bytes()))
    }

    fn kept(reply: &Reply, name: &str) -> String {
        reply.cookies.iter().find(|c| c.starts_with(name) && !c.contains("Max-Age=0")).unwrap().split(';').next().unwrap().to_owned()
    }

    /// Starts a sign-in: the cookie the browser keeps, and the nonce mycomap.org is told.
    fn started(a: &Access) -> (String, String) {
        let reply = a.start("/places?x=1", 1000);
        let location = reply.location.clone().unwrap();
        assert!(location.starts_with("https://mycomap.org/auth/dev-bridge/authorize?nonce="), "{location}");
        assert!(location.ends_with("&aud=https%3A%2F%2Fdatamine.mycomap.org"), "{location}");
        let nonce = location.split(['=', '&']).nth(1).unwrap().to_owned();
        assert!((22..=128).contains(&nonce.len()));
        (kept(&reply, NONCE_COOKIE), nonce)
    }

    fn claims(nonce: &str) -> Value {
        json!({"v": 1, "sub": "42", "aud": HERE, "nonce": nonce, "iat": 1000, "exp": 1060, "name": "Ada Field"})
    }

    #[test]
    fn a_signed_token_starts_a_session_and_returns_to_the_page() {
        let a = access();
        let (cookie, nonce) = started(&a);
        let reply = a.callback(&cookie, &token(claims(&nonce), &signer()), 1010);
        assert_eq!((reply.status, reply.location.as_deref()), (302, Some("/places?x=1")));
        let session = kept(&reply, SESSION_COOKIE);
        assert_eq!(a.person(&session, 1010), Some(Person { id: "42".into(), name: Some("Ada Field".into()) }));
        assert!(a.lets_in(&session, 1010));
        assert!(!a.lets_in(&session, 1010 + SESSION_SECONDS), "a session ends");
        assert!(!a.lets_in("", 1010));
    }

    #[test]
    fn a_token_that_is_not_for_this_site_browser_and_moment_is_refused() {
        let a = access();
        let (cookie, nonce) = started(&a);
        let with = |k: &str, v: Value| { let mut c = claims(&nonce); c[k] = v; token(c, &signer()) };
        let good = token(claims(&nonce), &signer());
        for (case, cookie, token, at) in [
            ("another site", cookie.as_str(), with("aud", "https://atlas.mycomap.org".into()), 1010),
            ("another nonce", &cookie, with("nonce", "n".repeat(32).into()), 1010),
            ("no person", &cookie, with("sub", "".into()), 1010),
            ("another version", &cookie, with("v", 2.into()), 1010),
            ("too late", &cookie, good.clone(), 1061),
            ("another key", &cookie, token(claims(&nonce), &SigningKey::from_bytes(&[8; 32])), 1010),
            ("changed", &cookie, good.replacen('.', "A.", 1), 1010),
            ("another browser", "", good.clone(), 1010),
            ("nothing", &cookie, String::new(), 1010),
        ] {
            let reply = a.callback(cookie, &token, at);
            assert_eq!(reply.status, 400, "{case}");
            assert!(reply.location.is_none() && !reply.cookies.iter().any(|c| c.starts_with(SESSION_COOKIE)), "{case}");
        }
        assert_eq!(a.callback(&cookie, &good, 1010).status, 302);
    }

    #[test]
    fn coming_back_twice_sends_a_signed_in_person_on_and_signs_nobody_in() {
        let a = access();
        let (cookie, nonce) = started(&a);
        let good = token(claims(&nonce), &signer());
        let session = kept(&a.callback(&cookie, &good, 1010), SESSION_COOKIE);
        let someone_else = token({ let mut c = claims(&nonce); c["sub"] = "43".into(); c }, &signer());
        for again in [&good, &someone_else, &String::new()] {
            let reply = a.callback(&session, again, 1020);
            assert_eq!((reply.status, reply.location.as_deref()), (302, Some("/")));
            assert!(!reply.cookies.iter().any(|c| c.starts_with(SESSION_COOKIE)), "the session they have is not touched");
        }
        for nobody in [String::new(), session.replacen('.', "x.", 1), cookie.replace(NONCE_COOKIE, SESSION_COOKIE)] {
            assert_eq!(a.callback(&nobody, &good, 1020).status, 400);
        }
        assert_eq!(a.callback(&session, &good, 1010 + SESSION_SECONDS).status, 400, "a session that ended");
        let bad = token(claims(&nonce), &SigningKey::from_bytes(&[8; 32]));
        assert_eq!(a.callback(&format!("{cookie}; {session}"), &bad, 1020).status, 400, "a sign-in that was started and fails is still refused");
    }

    #[test]
    fn a_nonce_cookie_is_not_a_session_and_a_changed_session_is_nothing() {
        let a = access();
        let (cookie, nonce) = started(&a);
        assert!(!a.lets_in(&cookie.replace(NONCE_COOKIE, SESSION_COOKIE), 1010));
        let session = kept(&a.callback(&cookie, &token(claims(&nonce), &signer()), 1010), SESSION_COOKIE);
        assert!(!a.lets_in(&session.replacen('.', "x.", 1), 1010));
    }

    #[test]
    fn missing_settings_keep_everyone_out() {
        let (a, alerts) = Access::from_env(|_| None);
        assert_eq!(alerts.len(), 3);
        assert!(!a.lets_in("", 0));
        assert_eq!(a.start("/", 0).status, 503);
        let (a, alerts) = Access::from_env(|k| (k == "DATAMINE_ACCESS").then(|| "opne".into()));
        assert!(!a.lets_in("", 0) && alerts.len() == 4, "a misspelled setting does not open the site");
    }

    #[test]
    fn signing_in_never_leads_to_another_site() {
        for bad in ["https://evil.example", "//evil.example", "/\\evil.example", "/\t/evil.example", "", "places"] {
            assert_eq!(safe_path(bad), "/", "{bad:?}");
        }
        assert_eq!(safe_path("/sequences/DMa11a?x=1"), "/sequences/DMa11a?x=1");
    }

    #[test]
    fn only_this_sites_pages_can_sign_a_person_out() {
        let a = access();
        assert_eq!(a.sign_out(Some("https://evil.example")).status, 403);
        assert_eq!(a.sign_out(None).status, 403);
        assert_eq!(a.sign_out(Some(HERE)).status, 303);
    }
}
