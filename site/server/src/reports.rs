//! The reports of MycoMap.org's sequencing runs, which site/edition/run_reports.py writes. MycoMap.org shows them, and reads them here with a key that opens nothing else.

use crate::account::Caller;
use crate::trees::Refused;
use rusqlite::{Connection, OpenFlags, OptionalExtension};
use serde_json::{json, Value};
use std::path::PathBuf;
use std::time::Duration;

/// Reports in one answer of the list. One is up to about a megabyte.
const PAGE: i64 = 5;

/// The file with the reports, if DATAMINE_REPORTS names one.
#[derive(Default)]
pub struct Reports(pub Option<PathBuf>);

pub enum File {
    Json,
    Page,
    Finds,
}

fn failed(e: impl std::fmt::Display) -> Refused {
    eprintln!("run reports: {e}");
    Refused(500, "failed", "Something went wrong on our side.".into())
}

fn none_yet() -> Refused {
    Refused(404, "not_found", "There is no report of this run yet.".into())
}

impl Reports {
    /// Only for MycoMap.org: a report also says what most likely came from another well, which the site shows nobody.
    fn open(&self, who: &Caller) -> Result<Connection, Refused> {
        if *who != Caller::Reports {
            return Err(Refused(403, "not_allowed", "The reports of sequencing runs are on MycoMap.org.".into()));
        }
        let file = self.0.as_ref().filter(|f| f.exists()).ok_or_else(|| Refused(503, "not_set_up", "There are no reports here yet.".into()))?;
        let db = Connection::open_with_flags(file, OpenFlags::SQLITE_OPEN_READ_ONLY).map_err(failed)?;
        db.busy_timeout(Duration::from_secs(10)).map_err(failed)?;
        Ok(db)
    }

    /// The reports written since a place in the list, oldest first.
    pub fn list(&self, who: &Caller, after: Option<&str>) -> Result<Value, Refused> {
        let after: i64 = after.unwrap_or("0").parse().ok().filter(|n| *n >= 0).ok_or_else(|| Refused(400, "bad_request", "after is the next of the last answer, or 0".into()))?;
        let db = self.open(who)?;
        // A place that this list never gave is of another copy of it.
        let last: i64 = db.query_row("select coalesce((select seq from sqlite_sequence where name = 'report'), 0)", [], |r| r.get(0)).map_err(failed)?;
        if after > last {
            return Err(Refused(410, "start_over", "This place was not given by this list. Start again from 0.".into()));
        }
        let mut found = db.prepare("select place, run, version, made, report from report where place > ? order by place limit ?")
            .and_then(|mut q| q.query_map([after, PAGE + 1], |r| Ok((r.get::<_, i64>(0)?, r.get::<_, i64>(1)?, r.get::<_, i64>(2)?, r.get::<_, String>(3)?, r.get::<_, String>(4)?)))?.collect::<Result<Vec<_>, _>>()).map_err(failed)?;
        let more = found.len() as i64 > PAGE;
        found.truncate(PAGE as usize);
        let next = found.last().map_or(after, |r| r.0);
        let reports = found.into_iter().map(|(_, run, version, made, report)| {
            let report: Value = serde_json::from_str(&report).map_err(failed)?;
            // Nothing of the run is public any more. What was given before has to go.
            Ok(if report["removed"] == true { json!({"id": run, "version": version, "made": made, "removed": true}) } else { json!({"id": run, "version": version, "made": made, "report": report}) })
        }).collect::<Result<Vec<_>, Refused>>()?;
        Ok(json!({"reports": reports, "next": next.to_string(), "more": more}))
    }

    /// (type, name to save it under, text)
    pub fn file(&self, who: &Caller, run: &str, file: File) -> Result<(&'static str, String, String), Refused> {
        let db = self.open(who)?;
        let run: i64 = run.parse().map_err(|_| none_yet())?;
        let found = db.query_row("select report, page, finds from report where run = ? and page is not null", [run], |r| Ok((r.get::<_, String>(0)?, r.get::<_, String>(1)?, r.get::<_, String>(2)?))).optional().map_err(failed)?;
        let (report, page, finds) = found.ok_or_else(none_yet)?;
        let about: Value = serde_json::from_str(&report).map_err(failed)?;
        // A header holds plain letters only.
        let name: String = about["run"]["name"].as_str().unwrap_or("run").chars().map(|c| if c.is_ascii_alphanumeric() || "-_.".contains(c) { c } else { '-' }).collect();
        Ok(match file {
            File::Json => ("application/json", format!("{name}-datamine-report.json"), report),
            File::Page => ("text/html; charset=utf-8", format!("{name}-datamine-report.html"), page),
            File::Finds => ("text/csv; charset=utf-8", format!("{name}-datamine-finds.csv"), finds),
        })
    }
}
