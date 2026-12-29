"""Make a new edition from the live one and MycoMap.org's newest nightly files. Only the specimens change; the samples stay.

    python update_specimens.py OLD EDITIONS_DIR [DOWNLOADS_URL]

If MycoMap.org has published newer files than the live edition's specimens come from, makes a new edition beside the old one
and prints its folder. Prints nothing if there is nothing newer. The old edition is not touched: files that stay the same are
hard links to it. The caller checks the new edition and switches to it.

The new edition keeps its specimens in specimens.sqlite, which the site reads in place of the ones in datamine.sqlite. So that
file, by far the largest, is shared by all the daily editions. GenBank's types and the list of records to leave out stay as
they are until an edition is built anew.
"""
import contextlib
import hashlib
import itertools
import json
import os
import re
import sqlite3
import subprocess
import sys
import tempfile
import urllib.parse

import duckdb

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)  # python -I leaves it out
import build  # noqa: E402
import carryover  # noqa: E402
import catalog  # noqa: E402
import mycomap_source  # noqa: E402
import set_aside  # noqa: E402
import specimen_reads  # noqa: E402
import synonymy  # noqa: E402
import verified  # noqa: E402
import voucher_files  # noqa: E402
from layout import write_manifest  # noqa: E402
from refresh import fetch, link  # noqa: E402

DOWNLOADS = "https://mycomap.org/api/downloads"
TABLES = ("sequence", "record", "marks", "link")
# Files that lost this much are more likely a failed export than withdrawn specimens.
SMALLEST_SHARE = 0.98
# Curators take sequences back from the Trash more freely.
SMALLEST_TRASH = 0.9
MEMORY = "2GB"  # in December 2026 1.5 GB was enough only some of the time, and without a limit it takes 3
ROWS = 100_000  # that many are held in Python at once


def download(listed, path):
    digest = hashlib.sha256()
    with fetch(listed["url"]) as r, open(path, "wb") as f:
        while part := r.read(1 << 20):
            digest.update(part)
            f.write(part)
    if digest.hexdigest() != listed["sha256"]:
        sys.exit(f"{listed['id']} does not match MycoMap.org's checksum")


def in_little_memory(step, folder):
    """Runs `step` with a DuckDB that leaves the server's memory to the searches and keeps what doesn't fit in `folder`. DuckDB can still
    say that it needs more, now and then with the same files. A day without new specimens would be worse, so it then gets what it asks for."""
    con = duckdb.connect()
    con.execute(f"set memory_limit = '{MEMORY}'; set threads = 2; set temp_directory = '{folder}/duckdb'")
    try:
        return step(con)
    except duckdb.OutOfMemoryException as e:
        print(f"trying again without a limit on memory: {str(e).splitlines()[0]}", file=sys.stderr)
    finally:
        con.close()
    return step(None)


def linked_observations(sequences, out):
    subprocess.run([sys.executable, "-I", f"{HERE}/linked_observations.py", sequences, out], stdout=sys.stderr, check=True)


def replace(path, write):
    """Writes a file anew. The one there may be a hard link to the old edition's, which must not change."""
    if os.path.exists(path):
        os.remove(path)
    write(path)


def samples_of(edition):
    """The samples and their sequences, those found in one sample (one_sample.py) among them if the edition has them."""
    db = sqlite3.connect(f"file:{edition}/datamine.sqlite?immutable=1", uri=True)
    if os.path.exists(f"{edition}/one_sample.sqlite"):
        db.execute("attach ? as one", [f"file:{edition}/one_sample.sqlite?immutable=1"])
        db.execute(f"""create temp view sequence as select id, region, collection, number, open_ends from main.sequence where collection = {build.SAMPLES}
            union all select id, region, {build.SAMPLES}, number, open_ends from one.one_sequence""")
        db.execute("create temp view found as select region, number, sample, reads from main.found union all select region, number, sample, reads from one.single")
    return db


def samples_with(con, samples):
    """Fills `numbered` and `found` with the public sequences that have exactly a named specimen's bases, for the home page."""
    ids = con.execute(f"""select distinct v.id, v.region from numbered v join links l on l.region = 'ITS' || v.region and l.number = v.number
        join records r on r.id = l.record where v.collection = {build.VOUCHERS} and v.open_ends = 0 and r.marks & {build.NAMED} > 0""").fetchall()
    same = [(sid, region, *row) for sid, region in ids
            for row in samples.execute(f"select number, open_ends from sequence where id = ? and region = ? and collection = {build.SAMPLES}", (sid, region))]
    if same:
        con.execute(f"insert into numbered select unnest(?::blob[]), unnest(?::int[]), {build.SAMPLES}, unnest(?::bigint[]), unnest(?::int[])", [list(x) for x in zip(*same)])
    # Some at a time: a common sequence is in tens of thousands of samples, and all the rows at once would take gigabytes.
    con.execute("create table seen (region int, number bigint, sample int)")
    rows = ((region, number, sample) for _, region, number, _ in same for sample, in samples.execute("select sample from found where region = ? and number = ?", (region, number)))
    while some := list(itertools.islice(rows, ROWS)):
        con.execute("insert into seen select unnest(?::int[]), unnest(?::bigint[]), unnest(?::int[])", [list(x) for x in zip(*some)])
    con.execute("create table groups (sample int, study_group varchar)")
    rows = samples.execute("select number, coalesce(json_extract(facts, '$.study_group'), study) from sample")
    while some := rows.fetchmany(ROWS):
        con.execute("insert into groups select unnest(?::int[]), unnest(?::varchar[])", [list(x) for x in zip(*some)])
    con.execute("create view found as select region, number, sample, study_group from seen join groups using (sample)")


def specimen_tables(con, path, vouchers):
    """Writes TABLES to a new file, from what build.voucher_numbers left in `con`. Returns it, still open."""
    db = sqlite3.connect(f"file:{path}", uri=True)  # a file attached to it can then be opened as one that never changes
    wanted = re.findall(rf"^create (?:table|index) (?:\w+ on )?(?:{'|'.join(TABLES)}) .*;$", build.SCHEMA, re.M)
    db.executescript("pragma journal_mode = off; pragma synchronous = off;" + "\n".join(wanted))
    build.copy(con, db, "sequence", "select id, region, collection, number, open_ends from numbered order by all")
    build.records(con, db, vouchers)
    return db


def set_aside_of(files, edition, work):
    """Indexes the day's Trash. A day on which MycoMap.org doesn't give it, or gives something that can't be read or lost much, keeps what the edition
    before had, because the specimens matter more. Returns the counts, or None."""
    try:
        live = {i for i, in duckdb.connect().execute(f"select mm_id from '{edition}/vouchers/voucher_sequences.parquet'").fetchall()}
        with tempfile.TemporaryDirectory(dir=work) as made:
            for name in ("downloads", "work"):
                os.mkdir(f"{made}/{name}")
            os.link(f"{edition}/flanks.tsv", f"{made}/flanks.tsv")
            counts = set_aside.main(files, made, f"{made}/work", live)
            before = f"{edition}/aside.sqlite"
            if os.path.exists(before):
                with contextlib.closing(sqlite3.connect(f"file:{before}?immutable=1", uri=True)) as db:
                    was = db.execute("select count(*) from record").fetchone()[0]
                if counts["sequences"] < SMALLEST_TRASH * was:
                    raise ValueError(f"it has {counts['sequences']:,} sequences, down from {was:,}")
            for name in set_aside.MADE:
                replace(f"{edition}/{name}", lambda path: os.rename(f"{made}/{name}", path))
        return counts
    except Exception as e:  # noqa: BLE001
        print(f"MycoMap.org's Trash of the day is not used: {e}", file=sys.stderr)
        return None


def specimens_of(edition, work, sample_sequences=None, old=None, runs=()):
    """Writes specimens.sqlite, the specimens' search files and names.json from the edition's vouchers/ folder. Returns the row counts.
    `sample_sequences` is how many sequences the samples have, if known: counting them reads through much of a large file. `old` is the edition before.
    `runs` are the folders of the sequencing runs whose reads were cleaned. Without them the reads stay as they are in the edition."""
    vouchers = f"{edition}/vouchers"
    build.prepare_vouchers.main(vouchers, f"{edition}/flanks.tsv", work, f"{vouchers}/leave_out.txt")
    for region in build.REGIONS:
        replace(f"{edition}/vouchers.{region}.seg", lambda path: os.rename(f"{work}/{region}.seg", path))
    if runs:
        specimen_reads.main(edition, runs, specimen_reads.validated_of(vouchers, work))
    elif os.path.exists(f"{edition}/reads.sqlite"):
        specimen_reads.write_list(edition)
    con = duckdb.connect()
    build.voucher_numbers(con, work)
    if os.path.exists(f"{edition}/specimens.sqlite"):
        os.remove(f"{edition}/specimens.sqlite")
    db = specimen_tables(con, f"{edition}/specimens.sqlite", vouchers)
    samples = samples_of(edition)
    source = mycomap_source.main(con, edition, work, samples, db, old)
    if (found := carryover.main(con, db, edition)) is not None:
        source["likely_carryover"] = found
        if (repeated := verified.main(con, db, edition, work)) is not None:
            source["verified"] = repeated
    db.commit()
    db.execute("analyze")
    counts = {t: db.execute(f"select count(*) from {t}").fetchone()[0] for t in TABLES}
    if os.path.exists(f"{edition}/aside.sqlite"):
        with contextlib.closing(sqlite3.connect(f"file:{edition}/aside.sqlite?immutable=1", uri=True)) as aside:
            source["set_aside"] = aside.execute("select count(*) from record").fetchone()[0]
    if os.path.exists(f"{edition}/reads.sqlite"):
        source["reads"] = specimen_reads.summary(edition, samples)
    print(mycomap_source.write(edition, source))
    db.close()

    samples_with(con, samples)
    of_its = -1  # all
    if os.path.isdir(f"{edition}/loci"):  # the samples read for 18S or 28S only come after those of ITS
        with open(f"{edition}/pages/pilot.json") as f:
            of_its = json.load(f)["its"]["samples"]
    listed = ({**json.loads(facts), "number": number} for number, facts in samples.execute("select number, facts from sample order by number limit ?", (of_its,)))
    names = build.home_genera(con, f"{edition}/pages/place-genera.json", listed)
    replace(f"{edition}/pages/names.json", lambda path: catalog.dump(path, names))
    counts["sequence"] += sample_sequences or samples.execute(f"select count(*) from main.sequence where collection = {build.SAMPLES}").fetchone()[0]
    samples.close()
    del counts["marks"]
    return counts


def update(old, editions, downloads_url=DOWNLOADS, wells=None, names_url=None):
    old = os.path.realpath(old)
    names_url = names_url or urllib.parse.urljoin(downloads_url, "/api/species/synonymy")
    with open(f"{old}/manifest.json") as f:
        manifest = json.load(f)
    if not os.path.isdir(f"{old}/vouchers"):
        sys.exit(f"{old} was made without its specimen files, so its specimens can't be updated: install a newer edition")
    with fetch(downloads_url) as r:
        latest = json.load(r)["latest"]
    date = latest["version"]
    if not re.fullmatch(r"\d{4}-\d\d-\d\d", date):
        sys.exit("MycoMap.org's newest files have no date")
    if date <= manifest.get("specimens", ""):
        return None
    target, n = f"{editions}/{date}-specimens", 1
    while os.path.exists(target) and not os.path.samefile(f"{target}/datamine.sqlite", f"{old}/datamine.sqlite"):  # that day's, from before an edition with other samples was installed
        n += 1
        target = f"{editions}/{date}-specimens-{n}"
    if os.path.exists(target):
        sys.exit(f"{target} exists but is not live: it failed its check, or someone switched back. Remove it to try again.")
    files = {f["id"]: f for f in latest["files"]}
    if missing := voucher_files.FILES.keys() - files:
        sys.exit(f"MycoMap.org's newest files lack {', '.join(sorted(missing))}")
    with tempfile.TemporaryDirectory(dir=editions, prefix=".specimens-") as work, contextlib.redirect_stdout(sys.stderr):
        os.mkdir(f"{work}/files")
        for i, name in voucher_files.FILES.items():
            download(files[i], f"{work}/files/{name}")
        has_trash = set_aside.FILES.keys() <= files.keys()
        for i, name in set_aside.FILES.items() if has_trash else ():
            download(files[i], f"{work}/files/{name}")
        made, before = f"{work}/edition/vouchers/voucher_sequences.parquet", f"{old}/vouchers/voucher_sequences.parquet"
        link(old, f"{work}/edition")
        replace(made, lambda path: in_little_memory(lambda con: voucher_files.main(f"{work}/files", path, before, con), work))
        was, now = (duckdb.connect().execute(f"select count(*), count(*) filter (pilot_core) from '{f}'").fetchone() for f in (before, made))
        if any(n < SMALLEST_SHARE * w for n, w in zip(now, was)):
            sys.exit(f"the files of {date} have {now[0]:,} specimen sequences, {now[1]:,} of them named, down from {was[0]:,} and {was[1]:,}: look at them before using them")
        replace(f"{work}/edition/vouchers/linked_observations.csv", lambda path: linked_observations(made, path))
        os.mkdir(f"{work}/search")
        synonymy.update(f"{work}/edition", fetch, names_url)
        if has_trash:
            set_aside_of(f"{work}/files", f"{work}/edition", work)
        counts = manifest["counts"] | specimens_of(f"{work}/edition", f"{work}/search", manifest["counts"].get("summary"), old, specimen_reads.cleaned(wells) if wells else [])
        write_manifest(f"{work}/edition", os.path.basename(target), counts, manifest["checks"], manifest.get("catalog", manifest["edition"]), date, (latest.get("sequenceChanges") or {}).get("after"), old)
        os.rename(f"{work}/edition", target)
    return target


if __name__ == "__main__":
    if len(sys.argv) not in (3, 4):
        sys.exit(__doc__)
    if made := update(*sys.argv[1:], wells=os.environ.get("DATAMINE_WELLS")):
        print(made)
