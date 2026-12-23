"""Turn per-run observations into the shared tables, one sealed segment per study.

  python totals.py segments DIR --observations 'OBS/*.parquet' --runs runs.csv      # every study
  python totals.py build DIR OUT.parquet                                            # sequences, from every segment
  python totals.py add  DIR OUT.parquet --observations ... --runs ... --study S     # add or replace a study
  python totals.py drop DIR OUT.parquet --study S                                   # withdraw a study

runs.csv comes from run_list.py. It has columns run, sample, study, control_role, and optionally platform and center. Only complete sequences are counted here;
match_partials.py handles the rest. A study's segment is DIR/occurrences/study=S and DIR/sequence_study/study=S.
add and drop sum again only the sequences of that study, and must give the same table as build.
"""
import argparse
import os
import shutil
from pathlib import Path

import duckdb

KEY = "substr(sha256(sequence), 1, 32)::uuid"
SUMS = """select sequence_key, region, sum(copies) filter (control_role = 'sample') full_copies,
    count(distinct sample) filter (control_role = 'sample') full_samples,
    count(distinct study) filter (control_role = 'sample') full_studies,
    count(distinct platform) filter (control_role = 'sample') full_platforms,
    count(distinct center) filter (control_role = 'sample') full_centers,
    sum(copies) filter (control_role in ('mock', 'negative')) control_copies,
    count(distinct study) filter (control_role in ('mock', 'negative')) control_studies
    from {source} group by all"""


def segments(con, directory, observations, runs, studies=None):
    con.execute("create or replace table run_info as select * from read_csv(?, all_varchar = true)", [str(runs)])
    have = {r[0] for r in con.execute("describe run_info").fetchall()}
    for column in ("platform", "center"):
        if column not in have:
            con.execute(f"alter table run_info add column {column} varchar")
    con.execute("""create or replace table part as select o.sequence, o.region::varchar region, i.sample, i.study,
        coalesce(i.control_role, 'sample') control_role, i.platform, i.center, sum(o.copies - o.copies_mate)::bigint copies,
        count(distinct o.run)::int runs
        from read_parquet(?) o join run_info i using (run)
        where o.left_edge::varchar = 'closed' and o.right_edge::varchar = 'closed' and (?::varchar[] is null or list_contains(?, i.study))
        group by all""", [str(observations), studies, studies])
    found = [r[0] for r in con.execute("select distinct study from part").fetchall()]
    for study in studies or found:
        remove(directory, study)
    for name, query in (
        ("occurrences", f"select {KEY} sequence_key, * exclude (sequence) from part order by sequence_key"),
        ("sequence_study", f"""select {KEY} sequence_key, any_value(sequence) sequence, region, study, sum(copies)::bigint copies,
            count(distinct sample)::int samples from part group by sequence_key, region, study order by sequence_key""")):
        (Path(directory) / name).mkdir(parents=True, exist_ok=True)
        con.execute(f"copy ({query}) to '{Path(directory) / name}' (format parquet, partition_by (study), overwrite_or_ignore)")
    return found


def remove(directory, study):
    for name in ("occurrences", "sequence_study"):
        shutil.rmtree(Path(directory) / name / f"study={study}", ignore_errors=True)


def source(directory, name):
    return f"read_parquet('{Path(directory) / name}/*/*.parquet', hive_partitioning = true, hive_types = {{'study': varchar}})"


def write(con, query, out):
    con.execute(f"copy ({query}) to '{out}.tmp' (format parquet)")
    os.replace(f"{out}.tmp", out)


def total(directory, keys=None):
    """SQL for the sequences table, for all sequences or only those in the table named by keys."""
    pick = f" semi join {keys} using (sequence_key, region)" if keys else ""
    return f"""select t.*, s.sequence, length(s.sequence) length from ({SUMS.format(source=source(directory, 'occurrences') + pick)}) t
        join (select sequence_key, region, any_value(sequence) sequence from {source(directory, 'sequence_study')}{pick} group by all) s
        using (sequence_key, region) order by sequence_key, region"""


def build(con, directory, out):
    write(con, total(directory), out)


def update(con, directory, out, touched):
    """touched: SQL giving the (sequence_key, region) of every segment that was added, replaced or removed, old and new."""
    con.execute(f"create or replace table touched as select distinct sequence_key, region from ({touched})")
    write(con, f"""select * from (select * from '{out}' anti join touched using (sequence_key, region)
        union all by name ({total(directory, 'touched')})) order by sequence_key, region""", out)


def keys_of(directory, studies):
    names = ", ".join(f"'{s}'" for s in studies)
    return f"select sequence_key, region from {source(directory, 'occurrences')} where study in ({names})"


def drop(con, directory, out, studies):
    con.execute(f"create or replace table gone as {keys_of(directory, studies)}")
    for study in studies:
        remove(directory, study)
    update(con, directory, out, "from gone")


def replace(con, directory, out, observations, runs, studies):
    """Add or replace the segments of studies, and bring OUT up to date."""
    con.execute("create or replace table gone as " + keys_of(directory, studies))
    segments(con, directory, observations, runs, studies)
    update(con, directory, out, f"from gone union all {keys_of(directory, studies)}")


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("action", choices=("segments", "build", "add", "drop"))
    p.add_argument("directory")
    p.add_argument("out", nargs="?")
    p.add_argument("--observations")
    p.add_argument("--runs")
    p.add_argument("--study", nargs="*")
    a = p.parse_args()
    con = duckdb.connect()
    if a.action == "segments":
        print(len(segments(con, a.directory, a.observations, a.runs, a.study)), "studies")
    elif a.action == "build":
        build(con, a.directory, a.out)
    elif a.action == "add":
        replace(con, a.directory, a.out, a.observations, a.runs, a.study)
    else:
        drop(con, a.directory, a.out, a.study)


if __name__ == "__main__":
    main()
