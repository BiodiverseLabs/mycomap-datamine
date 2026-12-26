//! Signed addresses for Amazon's S3 and EC2 (Signature Version 4, in the address), so that a browser or script can send a file straight to private
//! storage, and this server can read it and start a machine, without Amazon's own library.

use hmac::{Hmac, Mac};
use sha2::{Digest, Sha256};

#[derive(Clone)]
pub struct Signer {
    pub region: String,
    pub access_key: String,
    pub secret_key: String,
}

fn hex(bytes: &[u8]) -> String {
    bytes.iter().map(|b| format!("{b:02x}")).collect()
}

fn mac(key: &[u8], text: &str) -> Vec<u8> {
    let mut m = Hmac::<Sha256>::new_from_slice(key).expect("any length will do");
    m.update(text.as_bytes());
    m.finalize().into_bytes().to_vec()
}

/// Percent-encodes everything but letters, digits and -._~, and a slash when it is a path.
fn encoded(text: &str, path: bool) -> String {
    text.bytes().map(|b| match b {
        b'A'..=b'Z' | b'a'..=b'z' | b'0'..=b'9' | b'-' | b'.' | b'_' | b'~' => (b as char).to_string(),
        b'/' if path => "/".into(),
        _ => format!("%{b:02X}"),
    }).collect()
}

/// 20261226T001500Z for seconds since 1970.
pub fn stamp(now: i64) -> String {
    let (days, rest) = (now.div_euclid(86_400), now.rem_euclid(86_400));
    // Howard Hinnant's civil_from_days
    let z = days + 719_468;
    let era = z.div_euclid(146_097);
    let doe = z.rem_euclid(146_097);
    let yoe = (doe - doe / 1460 + doe / 36_524 - doe / 146_096) / 365;
    let doy = doe - (365 * yoe + yoe / 4 - yoe / 100);
    let mp = (5 * doy + 2) / 153;
    let (day, month) = (doy - (153 * mp + 2) / 5 + 1, if mp < 10 { mp + 3 } else { mp - 9 });
    let year = yoe + era * 400 + i64::from(month <= 2);
    format!("{year:04}{month:02}{day:02}T{:02}{:02}{:02}Z", rest / 3600, rest / 60 % 60, rest % 60)
}

impl Signer {
    /// An address that is good for `seconds`. `headers` must be sent exactly so: S3 refuses a file of another length than the content-length signed here.
    #[allow(clippy::too_many_arguments)]
    pub fn sign(&self, service: &str, method: &str, origin: &str, path: &str, query: &[(&str, String)], headers: &[(&str, String)], seconds: u32, now: i64) -> String {
        let (time, host) = (stamp(now), origin.split_once("://").map_or(origin, |o| o.1));
        let scope = format!("{}/{}/{service}/aws4_request", &time[..8], self.region);
        let mut heads: Vec<(String, String)> = headers.iter().map(|(k, v)| (k.to_lowercase(), v.trim().to_owned())).collect();
        heads.push(("host".into(), host.to_owned()));
        heads.sort();
        let signed = heads.iter().map(|h| h.0.as_str()).collect::<Vec<_>>().join(";");
        let mut all: Vec<(String, String)> = query.iter().map(|(k, v)| (encoded(k, false), encoded(v, false))).collect();
        for (k, v) in [("X-Amz-Algorithm", "AWS4-HMAC-SHA256".to_owned()), ("X-Amz-Credential", format!("{}/{scope}", self.access_key)), ("X-Amz-Date", time.clone()),
            ("X-Amz-Expires", seconds.to_string()), ("X-Amz-SignedHeaders", signed.clone())] {
            all.push((k.into(), encoded(&v, false)));
        }
        all.sort();
        let (path, query) = (encoded(path, true), all.iter().map(|(k, v)| format!("{k}={v}")).collect::<Vec<_>>().join("&"));
        // S3 takes the body unsigned; any other service wants the hash of an empty one.
        let body = if service == "s3" { "UNSIGNED-PAYLOAD".to_owned() } else { hex(&Sha256::digest(b"")) };
        let request = format!("{method}\n{path}\n{query}\n{}\n{signed}\n{body}", heads.iter().map(|(k, v)| format!("{k}:{v}\n")).collect::<String>());
        let text = format!("AWS4-HMAC-SHA256\n{time}\n{scope}\n{}", hex(&Sha256::digest(request.as_bytes())));
        let key = [self.region.as_str(), service, "aws4_request"].iter().fold(mac(format!("AWS4{}", self.secret_key).as_bytes(), &time[..8]), |k, part| mac(&k, part));
        format!("{origin}{path}?{query}&X-Amz-Signature={}", hex(&mac(&key, &text)))
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn signs_as_amazons_own_example_does() {
        // docs.aws.amazon.com/AmazonS3/latest/API/sigv4-query-string-auth.html
        let s = Signer { region: "us-east-1".into(), access_key: "AKIAIOSFODNN7EXAMPLE".into(), secret_key: "wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY".into() };
        let url = s.sign("s3", "GET", "https://examplebucket.s3.amazonaws.com", "/test.txt", &[], &[], 86400, 1_369_353_600);
        assert!(url.ends_with("X-Amz-Signature=aeeed9bbccd4d02ee5c0109b86d86835f995330da4c265957d157751f604d404"), "{url}");
    }

    #[test]
    fn times() {
        assert_eq!((stamp(0).as_str(), stamp(951_782_400).as_str(), stamp(1_798_243_199).as_str()), ("19700101T000000Z", "20000229T000000Z", "20261225T235959Z"));
    }
}
