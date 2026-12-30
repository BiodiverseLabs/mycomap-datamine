#!/usr/bin/env python3
"""Copies what the site can't make again: saved searches, cited results and those kept with links, keys and jobs, the list of private eDNA pools, and feedback.

    backup.py                      makes today's copies, checks them, and removes those that are too old
    backup.py restore FILE DATE    puts one back, with the site stopped; what was there is kept beside it
    backup.py list                 shows the copies

datamine-backup.timer makes them once a day. Results of background jobs are left out: people can start those again.
The copies are on the same disk as the originals, so they help against a mistake or a damaged file. offsite.py sends them
to private storage too, for when the server is lost.
"""
import contextlib
import datetime
import gzip
import os
import re
import shutil
import sqlite3
import sys

FOLDER = os.environ.get("DATAMINE_BACKUPS", "/var/lib/datamine-backups")
STATE = os.environ.get("DATAMINE_STATE", "/var/lib")
FILES = {"searches": "datamine-searches/searches.sqlite", "cited": "datamine-results/results-cited.sqlite", "account": "datamine-account/account.sqlite", "uploads": "datamine-account/uploads.sqlite", "feedback": "datamine-feedback/feedback.sqlite"}
KEEP = 14  # days. The search page says so, and offsite-setup.sh keeps to it: change all three.


def check(file):
    with contextlib.closing(sqlite3.connect(file)) as db:
        answer = db.execute("pragma integrity_check").fetchone()[0]
    if answer != "ok":
        raise ValueError(f"damaged: {answer}")


def copy(name, today):
    """A copy taken while the site goes on writing. It gets its name only once it is whole and checked."""
    plain, packed = (os.path.join(FOLDER, f".{name}.{end}") for end in ("sqlite", "gz"))
    try:
        with contextlib.closing(sqlite3.connect(f"file:{os.path.join(STATE, FILES[name])}?mode=ro", uri=True, timeout=60)) as live, contextlib.closing(sqlite3.connect(plain)) as new:
            live.backup(new)
            new.execute("pragma journal_mode = delete")
        check(plain)
        with open(plain, "rb") as source, gzip.open(packed, "wb", compresslevel=6) as target:
            shutil.copyfileobj(source, target, 1 << 20)
        with open(packed, "rb") as file:
            os.fsync(file.fileno())
        os.replace(packed, os.path.join(FOLDER, f"{name}-{today}.sqlite.gz"))
    finally:
        for left in (plain, packed):
            with contextlib.suppress(FileNotFoundError):
                os.remove(left)


def copies():
    found = (re.fullmatch(r"(\w+)-(\d{4}-\d\d-\d\d)\.sqlite\.gz", f) for f in sorted(os.listdir(FOLDER)))
    return [(m[1], m[2], os.path.join(FOLDER, m[0])) for m in found if m and m[1] in FILES]


def make(today):
    failed = 0
    for name, file in FILES.items():
        if not os.path.exists(os.path.join(STATE, file)):
            print(f"{name}: the site has not made this file yet")
            continue
        try:
            copy(name, today.isoformat())
            print(f"{name}: copied")
        except (OSError, ValueError, sqlite3.Error) as e:
            print(f"{name}: not copied: {e}", file=sys.stderr)
            failed += 1
            continue
        # Old copies go only once there is a new one.
        for other, date, path in copies():
            if other == name and date <= (today - datetime.timedelta(days=KEEP)).isoformat():
                os.remove(path)
    return 1 if failed else 0


def restore(name, date):
    if name not in FILES or not re.fullmatch(r"\d{4}-\d\d-\d\d", date):
        sys.exit(f"usage: backup.py restore {'|'.join(FILES)} YYYY-MM-DD")
    live = os.path.join(STATE, FILES[name])
    folder = os.stat(os.path.dirname(live))
    new = live + ".restoring"
    with gzip.open(os.path.join(FOLDER, f"{name}-{date}.sqlite.gz"), "rb") as source, open(new, "wb") as target:
        os.fchmod(target.fileno(), 0o600)
        shutil.copyfileobj(source, target, 1 << 20)
    check(new)
    if os.geteuid() == 0:
        os.chown(new, folder.st_uid, folder.st_gid)
    aside = f"{live}.before-restore-{datetime.datetime.now(datetime.timezone.utc):%Y%m%dT%H%M%S}"
    # The two files that SQLite keeps beside a database belong to the old one and would damage the new one.
    for end in ("", "-wal", "-shm"):
        if os.path.exists(live + end):
            os.rename(live + end, aside + end)
    os.rename(new, live)
    print(f"{name}: put back from {date}. What was there is in {aside}")


def main(arguments):
    os.umask(0o077)
    if arguments == ["list"]:
        for name, date, path in copies():
            print(f"{date}  {name:<9} {os.path.getsize(path):>12,} bytes")
    elif len(arguments) == 3 and arguments[0] == "restore":
        restore(*arguments[1:])
    elif not arguments:
        return make(datetime.datetime.now(datetime.timezone.utc).date())
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
