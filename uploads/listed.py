"""What DataMine already has of a pool's sequences.

  python listed.py make OUT --observations 'OBS/*.parquet' --runs runs.csv --likely-errors likely_errors.parquet     # once for each edition
  python listed.py find POOL LISTED KNOWN [--to-name SEQUENCES] [--near SEQUENCES] [--others OTHERS]                                   # once for each pool

`make` writes every complete ITS1 and ITS2 of DataMine, those read once included, as 256 files by the first two letters of the SHA-256 of the bases:
region, key (half of the SHA-256), copies, samples, studies, and neighbour_copies where the sequence is a likely error. It holds no bases, so the
files stay small enough to read whole for each pool. Controls are left out, and studies that were deposited twice count once, as in sequences/totals.py.

`find` writes the file KNOWN that process.py and report.py read, and two lists for the later steps: sequences to name (all that have a DM number), and
those to look up neighbours for (kept by cleaning, or read NEAR_READS times or more).
"""
import argparse
import glob
import os
import shutil
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import duckdb
import pandas as pd

import process

sys.path.insert(0, str(process.HERE.parent / "sequences"))
from common import read_runs  # noqa: E402

PARTS = [f"{i:02x}" for i in range(256)]
KEY = "substr(sha256(sequence), 1, 32)::uuid"
NEAR_READS = 5


def make(out, observations, runs, errors, memory, jobs):
    files, out = sorted(glob.glob(observations)), Path(out)
    if not files:
        raise SystemExit(f"no files match {observations}")
    work = out / "work"
    work.mkdir(parents=True, exist_ok=True)
    con = duckdb.connect()
    con.execute(f"set memory_limit = '{memory}'; set temp_directory = '{work}/spill'; set preserve_insertion_order = false")
    read_runs(con, runs)
    for n, f in enumerate(files):
        if (work / f"{n}.done").exists():
            continue
        con.execute(f"""copy (select substr(sha256(o.sequence), 1, 2) part, {KEY.replace('sequence', 'o.sequence')} key, o.region::varchar region, i.sample, i.study_group,
                sum(o.copies - o.copies_mate)::bigint copies
            from read_parquet('{f}') o join run_info i using (run)
            where o.left_edge::varchar = 'closed' and o.right_edge::varchar = 'closed' and o.region::varchar in {process.REGIONS}
                and coalesce(i.control_role, 'sample') = 'sample' group by all)
            to '{work}/pieces' (format parquet, partition_by (part), filename_pattern 'f{n}_{{i}}', overwrite_or_ignore)""")
        (work / f"{n}.done").touch()
        print(f"{n + 1} of {len(files)} files read", flush=True)
    con.execute(f"""copy (select left(sequence_key::varchar, 2) part, sequence_key key, region::varchar region, max(neighbour_copies)::bigint neighbour_copies
        from '{errors}' group by all) to '{work}/errors' (format parquet, partition_by (part), overwrite_or_ignore)""")

    def finish(part):
        c = con.cursor()
        held = work / "pieces" / f"part={part}"
        flags = work / "errors" / f"part={part}"
        left = f"left join (select key, region, neighbour_copies from read_parquet('{flags}/*.parquet')) e using (key, region)" if flags.exists() else ""
        have = f"read_parquet('{held}/*.parquet')" if held.exists() else "(select null::uuid key, '' region, '' sample, '' study_group, 0::bigint copies limit 0)"
        c.execute(f"""copy (select region, key, copies, samples, studies, {'e.neighbour_copies' if left else 'null::bigint'} neighbour_copies
            from (select region, key, sum(copies)::bigint copies, count(distinct sample)::int samples, count(distinct study_group)::int studies from {have} group by all
                having sum(copies) > 0) {left} order by key, region) to '{out}/{part}.new' (format parquet, compression zstd)""")
        os.replace(out / f"{part}.new", out / f"{part}.parquet")

    with ThreadPoolExecutor(jobs) as ex:
        list(ex.map(finish, PARTS))
    shutil.rmtree(work)


def find(pool, listed, known, to_name, near, others=None):
    missing = [p for p in PARTS if not os.path.exists(f"{listed}/{p}.parquet")]
    if missing:
        raise SystemExit(f"{listed} lacks {len(missing)} of 256 files")
    runs, _, found = process.sequences_to_look_up(pool)
    con = duckdb.connect()
    con.register("asked", pd.DataFrame([(r, s, n) for (r, s), n in found.items()], columns="region sequence reads".split()))
    con.execute(f"create table q as select region, sequence, reads, {KEY} key from asked")
    con.execute(f"""copy (select q.region, q.sequence, l.copies, l.samples, l.studies, l.neighbour_copies from q join read_parquet('{listed}/*.parquet') l using (key, region)
        order by q.region, q.sequence) to '{known}' (format parquet)""")
    con.execute("create table kept (region varchar, sequence varchar)")
    for run in runs:
        con.execute(f"insert into kept select region::varchar, sequence from '{pool}/runs/{run}.consensus.parquet' where region::varchar in {process.REGIONS}")
    con.execute(f"create table have as select region, sequence from '{known}'")
    con.execute(f"create table other as select region, sequence from '{others}' where not error" if others else "create table other (region varchar, sequence varchar)")
    # A sequence read once that neither DataMine nor another private pool has gets no DM number, so it needs no name.
    if to_name:
        con.execute(f"""copy (select region, sequence from q where reads > 1 or (region, sequence) in (from have) or (region, sequence) in (from kept)
                or (region, sequence) in (from other) order by all) to '{to_name}' (format parquet)""")
    if near:
        con.execute(f"copy (select region, sequence from q where reads >= {NEAR_READS} or (region, sequence) in (from kept) order by all) to '{near}' (format parquet)")
    return con.execute(f"select count(*) from '{known}'").fetchone()[0], len(found)


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="action", required=True)
    a = sub.add_parser("make")
    a.add_argument("out")
    for x in ("--observations", "--runs", "--likely-errors"):
        a.add_argument(x, required=True)
    a.add_argument("--memory", default="8GB")
    a.add_argument("--jobs", type=int, default=4)
    b = sub.add_parser("find")
    for x in ("pool", "listed", "known"):
        b.add_argument(x)
    b.add_argument("--to-name")
    b.add_argument("--near")
    b.add_argument("--others", help="what other private pools hold of it, from pools.py")
    a = p.parse_args()
    if a.action == "make":
        make(a.out, a.observations, a.runs, a.likely_errors, a.memory, a.jobs)
    else:
        n, of = find(a.pool, a.listed, a.known, a.to_name, a.near, a.others)
        print(f"DataMine has {n} of {of} sequences")


if __name__ == "__main__":
    main()
