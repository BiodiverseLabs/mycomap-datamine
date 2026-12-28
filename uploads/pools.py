"""Lets private pools learn from each other: each leaves its counts in storage, and is compared with those of the others.

  python pools.py write POOL ID OUT [--replaces ID]             # after process.py count
  python pools.py gather POOL ID COUNTS OUT [--replaces ID]     # COUNTS/ID/report/counts.parquet for each pool. OUT has only what this pool holds too

`write` keeps the reads of every whole sequence in each sample: those that count, and those read once ("singleton"). Wells of one sample are added up, so PCR
copies are one sample. Blanks and mocks are left out. The file has region, sequence, sample, reads, error (a likely error), pool and replaces.

`gather` adds up the other pools: region, sequence, samples, pools, reads, and error when every pool calls it a likely error. The pool itself never counts, nor
one that it replaces, nor one that replaces it, nor any pool that another one replaced. Neither do samples of another pool that this one has too, by name: the same DNA was sequenced again, which
supports nothing. A sample that several other pools have counts once. A pool that is removed takes its file with it.

Two pools checked at the same time may miss each other's single reads. pool.sh gathers again before the report, so its numbers hold whatever was there by then.
"""
import argparse
import glob
import json
from pathlib import Path

import duckdb
import pandas as pd

import process


def write(pool, name, out, replaces=""):
    wells = json.loads((Path(pool) / "wells.json").read_text())["wells"]
    con = duckdb.connect()
    con.register("well", pd.DataFrame([(w["run"], w["sample"]) for w in wells if w["role"] == "sample"], columns=["run", "sample"]))
    con.execute(f"""copy (select region, if(outcome = 'singleton', sequence, target) as sequence, sample, sum(reads)::int reads, bool_and(outcome = 'flagged' or error_of <> '') error,
            ? as pool, ? as replaces from '{pool}/pieces.parquet' join well using (run) where outcome in {(*process.COUNTED, 'singleton')} group by 1, 2, 3 order by 1, 2, 3)
        to '{out}' (format parquet, compression zstd)""", [name, replaces])


def gather(pool, name, counts, out, replaces=""):
    con = duckdb.connect()
    con.register("asked", pd.DataFrame(list(process.sequences_to_look_up(pool)[2]), columns=["region", "sequence"]))
    files = sorted(glob.glob(f"{counts}/*/report/counts.parquet"))
    if files:
        con.execute(f"create view c as select * from read_parquet({files})")
    else:
        con.execute("create table c (region varchar, sequence varchar, sample varchar, reads int, error bool, pool varchar, replaces varchar)")
    con.execute("create table pools as select distinct pool, replaces from c")
    con.execute("""create table others as select pool from pools where pool <> ? and pool <> ? and replaces <> ? and pool not in (select replaces from pools where replaces <> '')""",
                [name, replaces, name])
    wells = json.loads((Path(pool) / "wells.json").read_text())["wells"]
    con.register("own", pd.DataFrame({"sample": [w["sample"].strip().lower() for w in wells]}, dtype=str))
    con.execute(f"""copy (select region, sequence, count(distinct lower(trim(sample)))::int samples, count(distinct pool)::int pools, sum(reads)::bigint reads, bool_and(error) error
        from c semi join asked using (region, sequence) semi join others using (pool)
        where lower(trim(sample)) not in (select sample from own) group by 1, 2 order by 1, 2) to '{out}' (format parquet)""")
    return con.execute("select count(*) from others").fetchone()[0], con.execute(f"select count(*) from '{out}'").fetchone()[0]


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="action", required=True)
    for action, more in (("write", ("out",)), ("gather", ("counts", "out"))):
        a = sub.add_parser(action)
        for x in ("pool", "id", *more):
            a.add_argument(x)
        a.add_argument("--replaces", default="")
    a = p.parse_args()
    if a.action == "write":
        write(a.pool, a.id, a.out, a.replaces)
    else:
        print("%d other pools hold %d of these sequences" % gather(a.pool, a.id, a.counts, a.out, a.replaces))


if __name__ == "__main__":
    main()
