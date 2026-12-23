# The DataMine website

The site at datamine.mycomap.org: sequence pages, search, places, studies, downloads and an API, over one dated **edition** of the
data. It starts as a preview that needs a MycoMap account to open.

| Folder | What it is |
| --- | --- |
| `edition/` | Python that makes an edition: a numbered folder with everything the site reads, never changed once made |
| `server/` | One Rust program that serves the pages, the search and the API from an edition. The search itself is [`../search`](../search/README.md) |
| `web/` | The pages: plain HTML, CSS and JavaScript, with nothing to build |
| `deploy/` | The server: setup, deploys, editions, the weekly refresh, the daily request to Library, checks |

## Run it here

```bash
(cd search && cargo build --release)
python site/edition/build.py --help          # what goes into an edition; use seed/ for --papers
cd site/server
cargo run --release -- check EDITION
DATAMINE_ACCESS=open cargo run --release -- serve EDITION ../web   # http://127.0.0.1:5200
```

Tests: `cargo test` in `site/server`, `python -m pytest site/edition/tests`, and `bash site/deploy/test-box.sh EDITION TABLES`, which sets
up a whole server in a container and uses it.

## Rules

- **An edition never changes.** New data makes a new edition beside the old one. It is checked in full (checksums, row counts, test
  questions with known answers) before the site switches to it, and the one before it stays for going back.
- **The catalog refreshes itself.** Once a day the server looks for a newer
  [weekly catalog](https://github.com/BiodiverseLabs/mycomap-datamine/releases). If there is one, `edition/refresh.py` makes a new edition with it. The
  sequences and vouchers change only when `build.py` is run again.
- **Papers open in MycoMap Library when it holds them.** Once a day `edition/library.py` asks Library about the live edition's papers and
  saves the answers beside the editions. It only asks, and never writes to Library. If Library doesn't answer, the last answers stay; a
  paper it doesn't hold opens at its publisher.
- **Closed unless told otherwise.** Without a setting, or with a misspelled one, visitors must sign in. Sign-in uses MycoMap.org's bridge;
  this site holds only its public key and a session cookie of its own, and cannot write to MycoMap.org.
- **MycoBLAST runs only when a person chooses its tab.** The server then sends that one sequence to MycoMap.org with
  `DATAMINE_MYCOBLAST_KEY` and reads the matches back (`server/src/mycoblast.rs`). GenBank is searched only for the GenBank tab. The searches
  show in the MycoBLAST history of the account that owns the key, titled "DataMine search", without who asked. A person can start 15 in
  10 minutes, and MycoMap.org takes 30 new sequences in 10 minutes from one key. It needs a signed-in person, so a site open to everyone
  does not lend out its key.
- **No coordinates of specimens.** An edition holds their state or country, and a spot on the map rounded to about 10 km. The spot comes from the location their source shows the public, which is already obscured where the true one is private.
- A sequence is titled by its ID. One base apart is another sequence. A sequence nobody else has found is "not yet replicated", never
  "false", and a missing match is not absence.

## The server

Ubuntu 24.04, 8 GB of memory, behind Cloudflare (proxied, SSL mode Full (strict)). nginx passes everything to the program on 127.0.0.1:5200.

### First setup

```bash
git clone https://github.com/BiodiverseLabs/mycomap-datamine.git && cd mycomap-datamine
sudo bash site/deploy/setup-box.sh
```

1. Put the Cloudflare origin certificate and its key in `/etc/ssl/datamine/origin.pem` and `/etc/ssl/datamine/origin.key`, then
   `sudo systemctl restart nginx`.
2. In `/etc/datamine/datamine.env`, set `DATAMINE_BRIDGE_PUBLIC_KEY`: the public key of MycoMap.org's sign-in bridge, with the quotes. The
   session secret is already made.
3. Add `https://datamine.mycomap.org` to `SIGNIN_BRIDGE_SITES` on MycoMap.org.
4. `sudo /usr/local/lib/datamine/deploy.sh <commit>`: compiles the program, about 5 minutes the first time.
5. `sudo /usr/local/lib/datamine/edition.sh install <address> <sha256>`: downloads, checks and switches on the edition. The site starts.

Open the server's ports 80 and 443 to [Cloudflare's addresses](https://www.cloudflare.com/ips/) only, and 22 for yourself.

To switch on MycoBLAST: allow a member API key to run it at `/admin/api-keys` on MycoMap.org (the account must be linked to MycoMap.com), put
the key in `/etc/datamine/datamine.env` as `DATAMINE_MYCOBLAST_KEY`, and `sudo systemctl restart datamine`.

### Afterwards

| To | Run |
| --- | --- |
| Deploy, or go back to an earlier commit | `sudo /usr/local/lib/datamine/deploy.sh <commit>` |
| See the editions, or go back to one | `edition.sh list`, `sudo /usr/local/lib/datamine/edition.sh use <name>` |
| Change scripts, units or nginx | `git pull` in the checkout, then `setup-box.sh` again |
| Refresh the catalog now | `sudo systemctl start datamine-refresh` |
| Ask Library about the papers now | `sudo systemctl start datamine-library` |
| Open the site to everyone | `DATAMINE_ACCESS=open`, then `sudo systemctl restart datamine` |

A deploy or a new edition that does not start is taken back by itself. Going back to an older edition makes the daily refresh fail with a
message, because the newer one is still there: remove that folder, or wait for the next catalog.

### When something fails

The site is checked every 5 minutes and the refresh and the request to Library report on themselves. A failure is in the login banner and in
`journalctl -t datamine-alert` until it passes. Nothing is sent by mail. `[CONFIG-ALERT]` lines in `journalctl -u datamine` say which setting is
missing.
