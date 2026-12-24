"""The chimera flag of the sequence page: which public sequences two commoner ones of the same samples could have been joined to make.

    python chimeras.py make chimeras.parquet chimeras.sqlite     # once, from what chimeras/flag_all.py results wrote
    python chimeras.py add EDITION chimeras.sqlite NEW           # a new edition with it, in the folder NEW

The new edition shares every other file with the old one, which does not change, and those made from it later (refresh.py, update_specimens.py) keep
the flag. The file names sequences by their IDs, so it doesn't depend on how an edition numbers them. Without it the page says that chimeras were not checked.

A sequence that is not in the file has no sign of a join. It has to come from the same runs as the edition, or that would be said of sequences
nobody looked at: `add` refuses it if not. No count changes, and nothing is hidden. The label is worked out by the server (server/src/edition.rs), because
it depends on how many specimens have the sequence today.
"""
import os
import sqlite3
import sys

import duckdb

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)  # python -I leaves it out
from refresh import add_file  # noqa: E402

SCHEMA = """
-- IDs are the first 16 bytes. Of the studies that hold it, `explained` have it as a fusion and `without_parents` hold no possible parents. The rest of the
-- row is the run with the most copies of it: `edits` to the nearer parent, and a join anywhere from base `join_from` to `join_to`.
create table chimera (region int, id blob, studies int, explained int, without_parents int, run text, copies int, edits int, left_parent blob, right_parent blob,
    left_copies int, right_copies int, join_from int, join_to int, copy_of blob, primary key (region, id)) without rowid;
"""
SAMPLES = 1
COMPARED = 2000  # sequences that `add` looks up


def make(table, out):
    if os.path.exists(out):
        sys.exit(f"{out} exists")
    con, db = duckdb.connect(), sqlite3.connect(out)
    db.executescript("pragma journal_mode = off; pragma synchronous = off;" + SCHEMA)
    rows = con.execute(f"""select right(region, 1)::int, unhex(key), studies, explained, without_parents, run, copies, margin, unhex(left_parent), unhex(right_parent),
        left_copies, right_copies, join_from, join_to, unhex(copy_of) from read_parquet('{table}') order by region, key""")
    while some := rows.fetchmany(50_000):
        db.executemany(f"insert into chimera values ({', '.join('?' * 15)})", some)
    db.commit()
    print(db.execute("select region, count(*) from chimera group by region").fetchall())
    db.close()


def fits(edition, file):
    """How many of some sequences were looked up, and how many of those the edition holds, in as many studies or a few more: the file leaves out
    studies that never read the sequence from end to end, and Nanopore."""
    db = sqlite3.connect(f"file:{file}?mode=ro", uri=True)
    db.execute("attach ? as e", [f"file:{edition}/datamine.sqlite?mode=ro"])
    asked = good = 0
    for region in (1, 2):
        # IDs are checksums, so any stretch of them is a random sample.
        for key, studies in db.execute("select id, studies from chimera where region = ? limit ?", [region, COMPARED // 2]).fetchall():
            found = db.execute("""select s.studies from e.sequence q join e.summary s using (region, number) where q.id between ? and ? and q.region = ? and q.collection = ?
                and q.open_ends = 0""", [key + b"\0" * 16, key + b"\xff" * 16, region, SAMPLES]).fetchone()
            asked += 1
            good += found is not None and studies <= found[0] <= 1.25 * studies + 1
    return asked, good


def add(edition, file, target):
    if os.path.basename(file) != "chimeras.sqlite":
        sys.exit("the file has to be named chimeras.sqlite")
    asked, good = fits(os.path.realpath(edition), file)
    if not asked or good < 0.95 * asked:
        sys.exit(f"of {asked} sequences compared, only {good} are in as many studies here: the file was counted from other runs; nothing changed")
    add_file(edition, file, target)
    print(f"made {target}; {good} of {asked} sequences compared fit")


if __name__ == "__main__":
    if len(sys.argv) == 4 and sys.argv[1] == "make":
        make(*sys.argv[2:])
    elif len(sys.argv) == 5 and sys.argv[1] == "add":
        add(*sys.argv[2:])
    else:
        sys.exit(__doc__)
