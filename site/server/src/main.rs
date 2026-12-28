//! datamine-server serve EDITION WEB [ADDRESS]    serves the site, on 127.0.0.1:5200 unless told otherwise
//! datamine-server check EDITION                  checks an edition before it is switched on; fails if anything is wrong. Files that are
//!                                                hard links to those of DATAMINE_CHECKED, an edition that passed before, are not read again
//! datamine-server lists EDITION OUT [NAMES]     writes each study's sequences in columns; site/edition/study_lists.py calls it

use datamine_server::{account::Account, auth::Access, current::Current, edition::{Edition, Failure}, feedback::Feedback, keys::Keys, library::Library, members::Members, mycoblast::MycoBlast, reports::Reports, results::Results, searches::Searches, site, species::Species, trees::Trees, uploads::Uploads};
use std::{path::Path, time::Duration};

#[tokio::main]
async fn main() -> Result<(), Failure> {
    let args: Vec<String> = std::env::args().skip(1).collect();
    match args.iter().map(String::as_str).collect::<Vec<_>>()[..] {
        ["check", folder] => {
            let edition = Edition::open(Path::new(folder))?;
            let checked = std::env::var_os("DATAMINE_CHECKED").filter(|c| !c.is_empty());
            edition.check(checked.as_deref().map(Path::new))?;
            println!("edition {} is complete and answers its test questions", edition.name());
        }
        ["lists", folder, out, ref names @ ..] if names.len() < 2 => {
            Edition::open(Path::new(folder))?.write_lists(names.first().map(Path::new), Path::new(out))?;
        }
        ["serve", folder, web, ref rest @ ..] if rest.len() < 2 => {
            let edition = Edition::open(Path::new(folder))?;
            let (access, alerts) = Access::from_env(|name| std::env::var(name).ok());
            let (trees, about_trees) = Trees::from_env(|name| std::env::var(name).ok());
            let (keys, about_keys) = Keys::from_env(|name| std::env::var(name).ok());
            let (searches, about_searches) = Searches::from_env(|name| std::env::var(name).ok());
            let (results, about_results) = Results::from_env(|name| std::env::var(name).ok());
            let (account, about_account) = Account::from_env(|name| std::env::var(name).ok());
            let (feedback, about_feedback) = Feedback::from_env(|name| std::env::var(name).ok());
            let (uploads, about_uploads) = Uploads::from_env(|name| std::env::var(name).ok());
            let (members, about_members) = Members::from_env(|name| std::env::var(name).ok());
            for alert in alerts.into_iter().chain(about_trees).chain(about_keys).chain(about_searches).chain(about_results).chain(about_account).chain(about_members).chain(about_feedback).chain(about_uploads) {
                eprintln!("[CONFIG-ALERT] {alert}");
            }
            // The papers MycoMap Library holds: the file that site/edition/library.py writes.
            let library = Library::new(std::env::var_os("DATAMINE_LIBRARY").map(Into::into));
            let reports = Reports(std::env::var_os("DATAMINE_REPORTS").map(Into::into));
            let mycoblast = MycoBlast::from_env(|name| std::env::var(name).ok());
            let species = Species::new("https://mycomap.org");
            let current = Current::new("https://mycomap.org");
            let news = std::env::var_os("DATAMINE_CHANGES").map(|folder| site::News { folder: folder.into(), every: Duration::from_secs(10) });
            let address = rest.first().copied().unwrap_or("127.0.0.1:5200");
            let listener = tokio::net::TcpListener::bind(address).await?;
            println!("edition {} on http://{address}", edition.name());
            axum::serve(listener, site::router(edition, site::Services { library, mycoblast, species, current, trees, keys, searches, results, news, account, members, feedback, uploads, reports }, access, Path::new(web))?).with_graceful_shutdown(stopped()).await?;
        }
        _ => {
            eprintln!("usage: datamine-server serve EDITION WEB [ADDRESS] | check EDITION | lists EDITION OUT [NAMES]");
            std::process::exit(64);
        }
    }
    Ok(())
}

/// Finishes the requests under way when systemd or a keyboard stops the server.
async fn stopped() {
    let mut terminate = tokio::signal::unix::signal(tokio::signal::unix::SignalKind::terminate()).expect("signals can be heard");
    tokio::select! {
        _ = terminate.recv() => {}
        _ = tokio::signal::ctrl_c() => {}
    }
}
