"""The sequences of public samples, counted a part at a time so that neither memory nor disk has to hold them all at once.

build.py runs this first. By hand: python public.py --observations 'OBS/*.parquet' --runs runs.csv --out DIR

--observations  one row per run, region and sequence (sequences/)
--runs          run, study, control_role, sample and biosample, from sequences/run_list.py. Runs that are not in it are left out.
                A sample is what the submitter sampled: one BioSample can hold many.

OUT gets, for the sequences found in two or more samples:

    sequences.parquet   key, region (1 or 2), id (SHA-256 of the bases), open_ends, sequence. Cut at both boundaries anywhere counts as whole.
    found.parquet       key, sample, reads
    controls.parquet    key, negatives, mocks: how many control runs held it

and, for all sequences, one-time ones included:

    totals.parquet      run, region, reads
    bins.json           {region: {number of studies: whole sequences found in that many}}

A read pair whose two ends both cover a region counts once (copies less copies_mate, as in sequences/totals.py).
"""
import argparse
import json
import os
import shutil

import duckdb

LEAST_SAMPLES = 2
PARTS = 32


def connect(path, memory=None):
    """A new DuckDB database in a file, so that tables larger than memory wait on the disk."""
    con = duckdb.connect(path)
    con.execute(f"set temp_directory = '{path}.tmp'; set preserve_insertion_order = false; set partitioned_write_max_open_files = {PARTS}")
    if memory:
        con.execute(f"set memory_limit = '{memory}'")
    return con


def split(con, observations, out):
    """The observations of the runs in use, in PARTS folders. All rows of a sequence are in the same one."""
    con.execute(f"""copy (select u.n, right(region, 1)::tinyint as r, sequence, left_edge = 'closed' as l, right_edge = 'closed' as e, (copies - copies_mate)::int as c, (hash(sequence) % {PARTS})::int as b
          from read_parquet({observations!r}) join used u using (run) where region in ('ITS1', 'ITS2') and copies > copies_mate)
        to '{out}' (format parquet, compression zstd, partition_by (b), overwrite_or_ignore)""")


def count(con, parts, out):
    """Counts each part and joins the results."""
    con.execute("create table totals (n int, r tinyint, reads bigint); create table bins (r tinyint, studies int, sequences bigint)")
    for name in ("sequences", "found", "controls"):
        os.makedirs(f"{out}/{name}", exist_ok=True)
    for b in range(PARTS):
        if not os.path.isdir(f"{parts}/b={b}"):
            continue
        part = f"read_parquet('{parts}/b={b}/*.parquet', hive_partitioning = false)"
        con.execute(f"insert into totals select n, r, sum(c) from {part} group by all")
        con.execute(f"""create or replace temp table counts as select r, sequence, u.s, any_value(u.study) as study, sum(c)::int as reads, bool_or(l) as starts, bool_or(e) as stops, bool_or(l and e) as whole
            from {part} join used u using (n) where u.role = 'sample' group by all""")
        con.execute("""insert into bins select r, studies, count(*) from (select r, sequence, count(distinct study)::int as studies from counts group by all having bool_or(whole)) group by all""")
        con.execute(f"""create or replace temp table kept as select {b}::bigint * 1000000000 + row_number() over () as key, * from (
            select r, sequence, case when bool_or(whole) then 0 else (not bool_or(starts))::int + 2 * (not bool_or(stops))::int end as open_ends
              from counts group by all having count(*) >= {LEAST_SAMPLES})""")
        con.execute(f"copy (select key, r as region, unhex(sha256(sequence)) as id, open_ends, sequence from kept) to '{out}/sequences/{b}.parquet' (format parquet, compression zstd)")
        con.execute(f"copy (select key, s as sample, reads from counts join kept using (r, sequence)) to '{out}/found/{b}.parquet' (format parquet, compression zstd)")
        con.execute(f"""copy (select key, count(distinct n) filter (role = 'negative') as negatives, count(distinct n) filter (role = 'mock') as mocks
            from {part} join used u using (n) join kept using (r, sequence) where role in ('negative', 'mock') group by key) to '{out}/controls/{b}.parquet' (format parquet, compression zstd)""")
        shutil.rmtree(f"{parts}/b={b}")
        print(f"part {b + 1} of {PARTS}", flush=True)
    con.execute(f"copy (select run, r as region, sum(reads)::bigint as reads from totals join used using (n) group by all) to '{out}/totals.parquet' (format parquet)")
    bins = {1: {}, 2: {}}
    for r, studies, n in con.execute("select r, studies, sum(sequences)::bigint from bins group by all order by all").fetchall():
        bins[r][studies] = n
    with open(f"{out}/bins.json", "w") as f:
        json.dump(bins, f)


def use(con, runs, out):
    """The runs in use, their samples numbered in the order of their names, and samples.parquet: number, id, run, study, biosample."""
    con.execute(f"create table used as select run, study, control_role as role, sample, coalesce(nullif(biosample, ''), run) as biosample, row_number() over (order by run)::int as n from read_csv('{runs}', all_varchar = true)")
    # A sample goes by its BioSample. When several share one, each goes by its run, the only name in the archive that is its own.
    con.execute("""create table samples as
        with s as (select sample, min(run) as run, any_value(study) as study, arg_min(biosample, run) as biosample from used where role = 'sample' group by sample)
        select (row_number() over (order by id) - 1)::int as number, * from (
            select case when count(*) over (partition by biosample) = 1 then biosample else run end as id, * from s)""")
    con.execute("create or replace table used as select u.*, s.number as s from used u left join samples s on s.sample = u.sample and u.role = 'sample'")
    con.execute(f"copy (select number, id, run, study, biosample from samples order by number) to '{out}/samples.parquet' (format parquet)")
    con.execute(f"copy (select run, study, role, s as sample from used order by run) to '{out}/runs.parquet' (format parquet)")


def main(observations, runs, out, memory=None):
    os.makedirs(out, exist_ok=True)
    con = connect(f"{out}/public.duckdb", memory)
    use(con, runs, out)
    split(con, observations, f"{out}/parts")
    count(con, f"{out}/parts", out)
    con.close()
    os.remove(f"{out}/public.duckdb")
    shutil.rmtree(f"{out}/parts", ignore_errors=True)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    for x in ("observations", "runs", "out"):
        p.add_argument(f"--{x}", required=True)
    p.add_argument("--memory")
    a = p.parse_args()
    main(a.observations, a.runs, a.out, a.memory)
