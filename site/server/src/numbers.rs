//! The totals that the pages in site/web/pages say in words, written there as `{{total:searched_samples}}`. They come from the files behind the
//! home page's own totals, so they change with the edition. They count ITS alone. What was measured once stays in the page.

use std::collections::HashMap;

use serde_json::Value;

use crate::edition::{Edition, Failure};

/// Shown for a total that the edition does not have.
const UNKNOWN: &str = "–";
/// The width in percent of the longest bar in the chart of likely errors.
const LONGEST: f64 = 60.0;

/// 299,740
fn exact(n: i64) -> String {
    let digits = n.to_string();
    digits.char_indices().fold(String::new(), |s, (i, c)| if i > 0 && (digits.len() - i) % 3 == 0 { s + "," + &c.to_string() } else { s + &c.to_string() })
}

/// Three figures: 2.15 billion, 160 million. Below a million, every figure.
fn brief(n: i64) -> String {
    // 999.5 million has the three figures 1,000 million, which is said as 1 billion.
    for (size, word) in [(1e9, "billion"), (1e6, "million")] {
        let of = n as f64 / size;
        if of >= 0.9995 {
            let text = format!("{of:.*}", if of < 9.995 { 2 } else if of < 99.95 { 1 } else { 0 });
            return format!("{} {word}", if text.contains('.') { text.trim_end_matches('0').trim_end_matches('.') } else { &text });
        }
    }
    exact(n)
}

/// One decimal, as the home page rounds reads: 27.6 billion.
fn reads(n: i64) -> String {
    match n {
        1_000_000_000.. => format!("{:.1} billion", n as f64 / 1e9),
        1_000_000.. => format!("{:.1} million", n as f64 / 1e6),
        _ => exact(n),
    }
}

/// How many sequences of both regions were found in at least so many studies. `bins` holds [fewest studies, most studies, sequences].
fn in_studies(bins: &Value, least: i64) -> Option<i64> {
    let bins = bins.as_object().filter(|b| !b.is_empty())?;
    bins.values().map(|list| list.as_array()?.iter().filter(|b| b[0].as_i64() >= Some(least)).map(|b| b[2].as_i64()).sum::<Option<i64>>()).sum()
}

/// Every total by its name, or None where the edition does not have it.
fn all(catalog: &Value, searched: &Value, specimens: Option<i64>) -> HashMap<&'static str, Option<String>> {
    // The Methods page speaks of ITS1 and ITS2 where it uses these. The files also hold 18S and 28S, whose likely errors nobody has marked.
    let its = |counts: &Value| Value::Object(counts.as_object().into_iter().flatten().filter(|(region, _)| region.starts_with("ITS")).map(|(r, n)| (r.clone(), n.clone())).collect());
    let catalog = &catalog["regions"]["all"];
    let (bins, unflagged) = (&its(&searched["bins"]), &its(&searched["unflagged"]));
    // An edition of ITS alone has no count of its own for it.
    let of_its = |one: &str, whole: &str| searched["its"][one].as_i64().or(searched[whole].as_i64()).map(exact);
    let of_region = |region: &str| bins.get(region).and_then(|b| in_studies(&serde_json::json!({ region: b }), 1));
    let (every, two, three, six) = (in_studies(bins, 1), in_studies(bins, 2), in_studies(bins, 3), in_studies(bins, 6));
    let (two_kept, six_kept) = (in_studies(unflagged, 2), in_studies(unflagged, 6));
    let ratio = |n: Option<i64>, of: Option<i64>| Some(n? as f64 / of.filter(|of| *of > 0)? as f64);
    let share = |n, of| ratio(n, of).map(|x| format!("{:.1}", 100.0 * x));
    let whole = |n, of| ratio(n, of).map(|x| (100.0 * x).round() as usize);
    let width = |n| ratio(n, two).map_or("0".to_owned(), |x| format!("{:.1}", LONGEST * x));
    let (only_one, only_two) = (every.zip(two).map(|(a, b)| a - b), two.zip(three).map(|(a, b)| a - b));
    let hundred = whole(only_one, every).zip(whole(only_two, every)).map(|(one, two)| (one, two, 100_usize.saturating_sub(one + two)));
    let complete = its(&searched["complete"]).as_object().filter(|c| !c.is_empty()).and_then(|c| c.values().map(Value::as_i64).sum::<Option<i64>>());
    HashMap::from([
        ("studies", catalog["studies"].as_i64().map(exact)),
        ("samples", catalog["samples"].as_i64().map(exact)),
        ("reads", catalog["reads"].as_i64().map(reads)),
        ("searched_studies", of_its("studies", "studies")),
        ("searched_samples", of_its("samples", "runs")),
        ("negative_controls", searched["negatives"].as_i64().map(exact)),
        ("specimen_sequences", specimens.map(exact)),
        ("sequences", every.map(brief)),
        ("sequences_ITS1", of_region("ITS1").map(brief)),
        ("sequences_ITS2", of_region("ITS2").map(brief)),
        ("in_two_samples", complete.map(brief)),
        ("in_two_studies", two.map(brief)),
        ("in_six_studies", six.map(brief)),
        ("in_two_studies_unflagged", two_kept.map(brief)),
        ("in_six_studies_unflagged", six_kept.map(brief)),
        ("percent_unflagged", whole(two_kept, two).map(|n| n.to_string())),
        ("width_two", Some(width(two))),
        ("width_six", Some(width(six))),
        ("width_two_unflagged", Some(width(two_kept))),
        ("width_six_unflagged", Some(width(six_kept))),
        ("percent_one_study", share(only_one, every)),
        ("percent_two_studies", share(only_two, every)),
        ("percent_more_studies", share(three, every)),
        ("of_100_one_study", hundred.map(|h| h.0.to_string())),
        ("of_100_two_studies", hundred.map(|h| h.1.to_string())),
        ("of_100_more_studies", hundred.map(|h| h.2.to_string())),
        ("squares", Some(hundred.map_or(String::new(), |(one, two, more)| "<i></i>".repeat(one) + &"<i class=\"w2\"></i>".repeat(two) + &"<i class=\"w3\"></i>".repeat(more)))),
    ])
}

/// The totals of one edition.
pub struct Numbers(HashMap<&'static str, Option<String>>);

impl Numbers {
    pub fn of(edition: &Edition) -> Numbers {
        let [catalog, searched] = ["facts", "pilot"].map(|name| {
            std::fs::read(edition.folder.join(format!("pages/{name}.json"))).ok().and_then(|text| serde_json::from_slice(&text).ok()).unwrap_or(Value::Null)
        });
        Numbers(all(&catalog, &searched, edition.named_specimen_sequences()))
    }

    /// The page with its totals in place. A name that is not a total is a mistake in the page.
    pub fn fill(&self, page: &str) -> Result<String, Failure> {
        let mut parts = page.split("{{total:");
        let mut out = parts.next().unwrap_or("").to_owned();
        for part in parts {
            let (name, rest) = part.split_once("}}").ok_or("a {{total: without its }}")?;
            out += self.0.get(name).ok_or_else(|| format!("there is no total named {name}"))?.as_deref().unwrap_or(UNKNOWN);
            out += rest;
        }
        Ok(out)
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn numbers_are_said_as_the_home_page_says_them() {
        assert_eq!([0, 999, 1000, 299_740].map(exact), ["0", "999", "1,000", "299,740"]);
        assert_eq!([159_987_236, 96_052_929, 2_154_478_940, 1_008_756_875, 1_000_000, 999_600_000, 999_400].map(brief), ["160 million", "96.1 million", "2.15 billion", "1.01 billion", "1 million", "1 billion", "999,400"]);
        assert_eq!([27_599_954_169, 2_040_000, 12_345].map(reads), ["27.6 billion", "2.0 million", "12,345"]);
    }

    #[test]
    fn totals_come_from_the_edition() {
        let catalog = json!({"regions": {"all": {"studies": 2297, "samples": 299740, "reads": 27_599_954_169_i64}}});
        let searched = json!({"runs": 288140, "studies": 2240, "complete": {"ITS1": 30, "ITS2": 20}, "bins": {"ITS1": [[1, 1, 450], [2, 2, 20], [3, 5, 10], [6, 10, 20]], "ITS2": [[1, 1, 450], [2, 2, 30], [3, 5, 0], [51, null, 20]]},
            "unflagged": {"ITS1": [[1, 1, 400], [2, 2, 10], [6, 10, 5]], "ITS2": [[1, 1, 400], [2, 2, 5], [51, null, 5]]}});
        let n = Numbers(all(&catalog, &searched, Some(245114)));
        let said = |name: &str| n.fill(&format!("{{{{total:{name}}}}}")).unwrap();
        for (name, is) in [("samples", "299,740"), ("searched_samples", "288,140"), ("specimen_sequences", "245,114"), ("sequences", "1,000"), ("sequences_ITS2", "500"), ("in_two_samples", "50"), ("in_two_studies", "100"), ("in_six_studies", "40"),
            ("percent_unflagged", "25"), ("width_two", "60.0"), ("width_six_unflagged", "6.0"), ("of_100_one_study", "90"), ("of_100_two_studies", "5"), ("of_100_more_studies", "5"), ("percent_two_studies", "5.0")] {
            assert_eq!(said(name), is, "{name}");
        }
        assert_eq!(said("squares").matches("<i").count(), 100);
    }

    #[test]
    fn totals_leave_out_18s_and_28s() {
        let catalog = json!({"regions": {"all": {"studies": 2412, "samples": 329060, "reads": 1}}});
        let searched = json!({"runs": 349013, "studies": 2599, "its": {"samples": 328571, "studies": 2373}, "complete": {"ITS1": 30, "ITS2": 20, "18S_V4": 500}, "bins": {"ITS1": [[1, 1, 80], [2, 2, 20]], "18S_V4": [[1, 1, 900], [2, 2, 100]]},
            "unflagged": {"ITS1": [[1, 1, 80], [2, 2, 5]]}});
        let n = Numbers(all(&catalog, &searched, None));
        assert_eq!(n.fill("{{total:searched_samples}} {{total:searched_studies}} {{total:in_two_samples}} {{total:sequences}} {{total:percent_unflagged}}").unwrap(), "328,571 2,373 50 100 25");
    }

    #[test]
    fn a_missing_total_is_a_dash_and_an_unknown_name_an_error() {
        let n = Numbers(all(&Value::Null, &json!({"bins": {}}), None));
        assert_eq!(n.fill("<b>{{total:samples}}</b> and {{total:sequences}}, {{edition}}").unwrap(), "<b>–</b> and –, {{edition}}");
        assert!(n.fill("{{total:sample}}").is_err() && n.fill("{{total:samples").is_err());
    }
}
