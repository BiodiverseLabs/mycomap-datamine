"""Flag sequences that are probably machine errors of a much commoner one, for the second count shown beside the raw count.

  python likely_errors.py OUT.parquet --observations 'packed/*.parquet' --runs runs.csv --release NAME [--work DIR]

A complete ITS1 or ITS2 sequence is flagged when another one base away (changed, missing or extra) has at least 200 times its
copies. Both totals are summed over all ordinary samples of all studies, so runs that hold only the commoner sequence count too:
without them a single stray copy passes in every shallow run. Raw counts never change and nothing is removed.

The result depends on every study, so run it again whenever the totals change. runs.csv comes from run_list.py, with confirmed
copies left out. Pack small files first (see README).

How it stays small: totals are kept as a 64-bit hash and a number, in parts that fit in memory. Only sequences with 200 or more
copies can cause a flag, so only their one-base variants are made and looked up. With billions of sequences a chance hash match is
expected less than once.
"""
import argparse
import multiprocessing
import os
import shutil
import tempfile
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import duckdb

from common import read_runs

TIMES = 200
METHOD, VERSION = "datamine-likely-errors", "1"
COMPLETE = """region::varchar in ('ITS1', 'ITS2') and left_edge::varchar = 'closed' and right_edge::varchar = 'closed'
    and run in (select run from counted)"""
# DuckDB's own hash() is too weak here: it gives the same number to many pairs of similar sequences
HASH = "md5_number_lower(region::varchar || {})"
# op: 0-3 change to that base, 4 leave the base out, 5-8 put that base in before it. spot counts from 1
VARIANT = """s[1:spot - 1] || case when op = 4 then '' else 'ACGT'[op % 5 + 1] end || case when op < 5 then s[spot + 1:] else s[spot:] end"""


def connect(memory, work):
    con = duckdb.connect()
    con.execute(f"set temp_directory = '{work}/spill'; set preserve_insertion_order = false")
    if memory:
        con.execute(f"set memory_limit = '{memory}'")
    return con


def batches(con, pattern, rows):
    """The input files in groups of about `rows` rows, so that each group can be summed in memory."""
    group, size = [], 0
    for name, n in con.execute("select file_name, num_rows from parquet_file_metadata(?) order by 1", [pattern]).fetchall():
        if group and size + n > rows:
            yield group
            group, size = [], 0
        group.append(name)
        size += n
    if group:
        yield group


def spell_variants(job):
    """Writes every sequence one base from the common sequences numbered first to last."""
    work, first, last, parts = job
    con = duckdb.connect()
    con.execute(f"set threads = 1; set memory_limit = '1GB'; set temp_directory = '{work}/spill{first}'")
    con.execute(f"""copy (select h, id, spot, op, (h % {parts})::int part from (
          select {HASH.format('(' + VARIANT + ')')} h, id, spot::smallint spot, op::tinyint op
          from (select id, region, s, unnest(range(1, length(s) + 2)) spot from '{work}/parents.parquet' where id between {first} and {last})
            cross join (select unnest(range(9)) op)
          where spot <= length(s) or op > 4)
        ) to '{work}/variants' (format parquet, compression zstd, partition_by (part), filename_pattern 'f{first}_{{i}}', overwrite_or_ignore)""")


def flag(con, out, observations, runs, release, work, parts=64, rows=60_000_000, parents_at_once=20_000, jobs=None):
    work = Path(work)
    read_runs(con, runs)
    con.execute("create or replace temp table counted as select distinct run from run_info where coalesce(control_role, 'sample') = 'sample'")
    groups = list(batches(con, str(observations), rows))

    # 1. Copies of every sequence, split by hash
    for i, files in enumerate(groups):
        con.execute(f"""copy (select h, n, (h % {parts})::int part from (select {HASH.format('sequence')} h, sum(copies - copies_mate)::bigint n
            from read_parquet(?) where {COMPLETE} group by 1)) to '{work}/totals'
            (format parquet, compression zstd, partition_by (part), filename_pattern 'f{i}_{{i}}', overwrite_or_ignore)""", [files])
    con.execute("create or replace temp table common (h ubigint, n bigint)")
    (work / "summed").mkdir()
    present = [p for p in range(parts) if (work / "totals" / f"part={p}").exists()]
    for p in present:
        con.execute(f"""copy (select h, sum(n)::bigint n from read_parquet('{work}/totals/part={p}/*.parquet', hive_partitioning = false) group by h)
            to '{work}/summed/{p}.parquet' (format parquet, compression zstd)""")
        shutil.rmtree(work / "totals" / f"part={p}")
        con.execute(f"insert into common select h, n from '{work}/summed/{p}.parquet' where n >= {TIMES}")

    # 2. The bases of the common ones
    con.execute("create or replace temp table seen (h ubigint, region varchar, s varchar)")
    for files in groups:
        con.execute(f"""insert into seen select distinct {HASH.format('sequence')} h, region::varchar, sequence from read_parquet(?)
            where {COMPLETE} and {HASH.format('sequence')} in (select h from common)""", [files])
    con.execute("""create or replace temp table parents as select row_number() over (order by h)::int id, region, s, n
        from (select h, any_value(region) region, any_value(s) s from seen group by h) join common using (h)""")
    count = con.execute("select count(*) from parents").fetchone()[0]

    # 3. Every sequence one base from them, split the same way. DuckDB runs this on one thread, so the work is shared between processes
    con.execute(f"copy (select id, region, s from parents order by id) to '{work}/parents.parquet' (format parquet)")
    tasks = [(str(work), first, min(first + parents_at_once - 1, count), parts) for first in range(1, count + 1, parents_at_once)]
    if len(tasks) > 1:
        with ProcessPoolExecutor(jobs or os.cpu_count(), mp_context=multiprocessing.get_context("spawn")) as pool:
            for k, _ in enumerate(pool.map(spell_variants, tasks)):
                if k % 10 == 0:
                    print(f"{k + 1} of {len(tasks)} groups of common sequences spelled out", flush=True)
    else:
        for task in tasks:
            spell_variants(task)

    # 4. Look them up, keeping the commonest neighbour
    con.execute((Path(__file__).parent / "schema.sql").read_text())
    (work / "found").mkdir()
    for p in present:
        if (work / "variants" / f"part={p}").exists():
            con.execute(f"""copy (select h, t.n, unnest(max_by({{'id': id, 'spot': spot, 'op': op}}, (parents.n, -id))) from
                read_parquet('{work}/variants/part={p}/*.parquet', hive_partitioning = false) join '{work}/summed/{p}.parquet' t using (h)
                join parents using (id) where parents.n >= {TIMES} * greatest(t.n, 1) group by h, t.n)
                to '{work}/found/{p}.parquet' (format parquet, compression zstd)""")
            shutil.rmtree(work / "variants" / f"part={p}")
        (work / "summed" / f"{p}.parquet").unlink()
    key = "substr(sha256({}), 1, 32)::uuid"
    if any((work / "found").iterdir()):
        con.execute(f"""copy (select {key.format(VARIANT)} sequence_key, region::region region, f.n copies, {key.format('s')} neighbour_key,
            parents.n neighbour_copies, '{METHOD}' as method, '{VERSION}' method_version, ?::varchar as release
            from '{work}/found/*.parquet' f join parents using (id) order by sequence_key, region)
            to '{out}.tmp' (format parquet, compression zstd)""", [release])
    else:
        con.execute(f"copy likely_errors to '{out}.tmp' (format parquet)")
    Path(f"{out}.tmp").replace(out)
    return count, con.execute(f"select count(*) from '{out}'").fetchone()[0]


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("out")
    for x in ("observations", "runs", "release"):
        p.add_argument("--" + x, required=True)
    p.add_argument("--work", help="folder on a large disk for working files, removed at the end")
    p.add_argument("--memory", help="limit for DuckDB, such as 24GB")
    p.add_argument("--jobs", type=int, help="processes for the slowest step, each using up to 1 GB beside --memory. Default: one per core")
    p.add_argument("--parts", type=int, default=64)
    a = p.parse_args()
    with tempfile.TemporaryDirectory(dir=a.work) as work:
        con = connect(a.memory, work)
        print("%d sequences are common enough to cause a flag, %d sequences flagged" %
              flag(con, a.out, a.observations, a.runs, a.release, work, a.parts, jobs=a.jobs))
        con.close()


if __name__ == "__main__":
    main()
