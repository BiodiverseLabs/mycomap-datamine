//! Background jobs: searches of many sequences, and lists of every sequence that fits, made into a file to download.
//!
//! One runs at a time. It gives its turn back at every step, so that people who wait for an answer go first.

use crate::account::{Account, Done, Job};
use crate::api::{self, Task};
use crate::edition::{narrow::Narrow, Edition, Refusal};
use flate2::{write::GzEncoder, Compression};
use std::collections::HashSet;
use std::fs::File;
use std::io::{BufWriter, Write};

/// Most sequences in one export.
const MOST_ROWS: usize = 1_000_000;
/// Rows written before others get a turn.
const STEP: usize = 500;

fn disk(e: std::io::Error) -> Refusal {
    // Said in the log, because it is ours to mend.
    eprintln!("[ALERT] a background job can't write its results: {e}");
    Refusal::Bad("The results could not be saved. This is our fault; please start it again later.".into())
}

/// Does one job and says how it ended. `rest` lets others go first and stops a job nobody wants any more.
pub fn run(account: &Account, edition: &Edition, job: &Job, rest: &dyn Fn() -> Result<(), Refusal>) -> Result<Done, String> {
    let work = || -> Result<Done, Refusal> {
        let task = api::task(job.ask.as_bytes())?;
        edition.hold_open();
        let part = account.file(&job.id, "part");
        let mut out = GzEncoder::new(BufWriter::new(File::create(&part).map_err(disk)?), Compression::fast());
        let (rows, studies) = match &task {
            Task::Sequences { narrow, fasta } => every(edition, narrow, *fasta, &mut out, rest)?,
            Task::Search { sequences, difference, narrow, fasta } => search(edition, sequences, *difference, narrow, *fasta, &mut out, rest)?,
        };
        out.finish().and_then(|mut f| f.flush()).map_err(disk)?;
        let credits = serde_json::Value::from(edition.credits(&studies)?);
        std::fs::write(account.file(&job.id, "credits"), credits.to_string()).map_err(disk)?;
        let bytes = part.metadata().map_err(disk)?.len();
        std::fs::rename(&part, account.file(&job.id, "results")).map_err(disk)?;
        Ok(Done { rows, bytes, edition: edition.name().to_owned(), specimens_read: edition.specimens_read().map(str::to_owned) })
    };
    // A bug in one job must not end the thread that all of them need.
    match std::panic::catch_unwind(std::panic::AssertUnwindSafe(work)) {
        Ok(Ok(done)) => Ok(done),
        Ok(Err(Refusal::Bad(why) | Refusal::Missing(why))) => Err(why),
        Ok(Err(Refusal::Several(_))) | Err(_) => Err("Something went wrong on our side. Please start it again.".into()),
    }
}

type Written = (usize, HashSet<usize>);

fn every(e: &Edition, narrow: &Narrow, fasta: bool, out: &mut impl Write, rest: &dyn Fn() -> Result<(), Refusal>) -> Result<Written, Refusal> {
    let (rows, studies) = e.every(narrow, MOST_ROWS, rest)?;
    if !fasta {
        writeln!(out, "{}", api::EVERY_COLUMNS.join("\t")).map_err(disk)?;
    }
    for some in rows.chunks(STEP) {
        rest()?;
        for row in some {
            let row = e.every_row(row)?;
            let line = if fasta { api::fasta(&row) } else { api::line(&api::EVERY_COLUMNS, &row) };
            out.write_all(line.as_bytes()).map_err(disk)?;
        }
    }
    Ok((rows.len(), studies))
}

fn search(e: &Edition, sequences: &[(String, String)], difference: f64, narrow: &Narrow, fasta: bool, out: &mut impl Write, rest: &dyn Fn() -> Result<(), Refusal>) -> Result<Written, Refusal> {
    if !fasta {
        writeln!(out, "{}", api::MATCH_COLUMNS.join("\t")).map_err(disk)?;
    }
    let (mut written, mut studies, mut told) = (0, HashSet::new(), HashSet::new());
    for one in sequences {
        rest()?;
        let result = api::search_one(e, one, difference, narrow);
        for row in api::matches(&result) {
            if fasta && (row["id"].is_null() || !told.insert(row["id"].to_string())) {
                continue;
            }
            written += 1;
            let line = if fasta { api::fasta(&row) } else { api::line(&api::MATCH_COLUMNS, &row) };
            out.write_all(line.as_bytes()).map_err(disk)?;
        }
        studies.extend(e.studies_holding(&api::found(&result), narrow)?);
    }
    Ok((written, studies))
}
