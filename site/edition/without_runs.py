"""Takes runs out of a folder that public.py made, without counting everything again: for a study that turns out not to be fungal, say.

    python without_runs.py COUNTED LIST OBSERVATIONS NEW [--memory 24GB]

COUNTED       the folder. It is not changed
LIST          the runs to leave out, one a line
OBSERVATIONS  parquet files that hold those runs, among others ('OBS/*.parquet')
NEW           the folder to make, in the same shape

The result is what public.py makes from a list without the runs, apart from the keys, which say nothing. One difference is left: a sequence that was cut
at both boundaries only in the runs taken out still counts as whole. Only whole samples can go, and no controls: list every run of a sample.
"""
import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))  # python -I leaves it out
import public  # noqa: E402


def main(counted, listed, observations, new, memory=None):
    os.makedirs(new)
    con = public.connect(f"{new}/work.duckdb", memory)
    with open(listed) as f:
        names = sorted({line.strip() for line in f if line.strip()})
    con.execute("create table gone as select unnest(?::varchar[]) as run", [names])
    con.execute(f"create table runs as select * from '{counted}/runs.parquet'")
    con.execute(f"create table samples as select * from '{counted}/samples.parquet'")
    one = lambda q: con.execute(q).fetchone()[0]
    if missing := one("select count(*) from gone where run not in (select run from runs)"):
        print(f"{missing} of {len(names)} runs were not counted anyway")
    con.execute("delete from gone where run not in (select run from runs)")
    if one("select count(*) from runs join gone using (run) where role <> 'sample'"):
        raise SystemExit("some of these runs are controls; count again instead")
    if one("select count(*) from runs where sample in (select sample from runs join gone using (run)) and run not in (from gone)"):
        raise SystemExit("some samples have other runs that stay; count again instead")
    con.execute("create table left_out as select distinct sample from runs join gone using (run)")
    con.execute("""create table renumbered as select number as old, (row_number() over (order by number) - 1)::int as new
        from samples where number not in (from left_out)""")

    # What each sequence in those runs loses. All others stay as they are.
    con.execute(f"""create table touched as select region, id, bool_or(whole) as whole from (
        select right(region, 1)::tinyint as region, unhex(sha256(sequence)) as id, left_edge = 'closed' and right_edge = 'closed' as whole
          from read_parquet('{observations}') join gone using (run) where region in ('ITS1', 'ITS2') and copies > copies_mate) group by all""")
    con.execute(f"create table kept as select key, region, id, open_ends from '{counted}/sequences/*.parquet' semi join touched using (region, id)")
    con.execute(f"""create table change as select key, k.region, k.open_ends, count(distinct study_group)::int as before,
            count(distinct study_group) filter (sample not in (from left_out))::int as after, count(*) filter (sample not in (from left_out))::int as samples
        from kept k join (select key, sample from '{counted}/found/*.parquet' semi join kept using (key)) f using (key) join samples s on s.number = f.sample group by all""")
    con.execute(f"create table dropped as select key from change where samples < {public.LEAST_SAMPLES}")

    with open(f"{counted}/bins.json") as f:
        bins = {r: {int(k): n for k, n in x.items()} for r, x in json.load(f).items()}

    def move(region, studies, n):
        held = bins[str(region)]
        held[studies] = held.get(studies, 0) + n
    # Those that are not among the kept were in one sample only, one that goes.
    for region, n in con.execute("select region, count(*) from touched anti join kept using (region, id) where whole group by all").fetchall():
        move(region, 1, -n)
    for region, before, after, n in con.execute("select region, before, after, count(*) from change where open_ends = 0 and before <> after group by all").fetchall():
        move(region, before, -n)
        if after:
            move(region, after, n)
    if any(n < 0 for x in bins.values() for n in x.values()):
        raise SystemExit("the counts do not add up: these observations are not the ones that were counted")

    for name in ("sequences", "found", "controls"):
        os.makedirs(f"{new}/{name}")
        for part in sorted(os.listdir(f"{counted}/{name}")):
            rest = f"from '{counted}/{name}/{part}' t anti join dropped using (key)"
            query = f"select key, r.new as sample, reads {rest} join renumbered r on r.old = t.sample" if name == "found" else f"select t.* {rest}"
            con.execute(f"copy ({query}) to '{new}/{name}/{part}' (format parquet, compression zstd)")
    con.execute(f"copy (select t.* from '{counted}/totals.parquet' t anti join gone using (run)) to '{new}/totals.parquet' (format parquet)")
    con.execute(f"copy (select r.new as number, s.* exclude (number) from samples s join renumbered r on r.old = s.number order by 1) to '{new}/samples.parquet' (format parquet)")
    con.execute(f"copy (select u.* replace (r.new as sample) from runs u left join renumbered r on r.old = u.sample where run not in (from gone) order by run) to '{new}/runs.parquet' (format parquet)")
    with open(f"{new}/bins.json", "w") as f:
        json.dump({r: {k: n for k, n in sorted(x.items()) if n} for r, x in bins.items()}, f)
    print(f"left out {one('select count(*) from gone')} runs, {one('select count(*) from left_out')} samples and {one('select count(*) from dropped')} sequences that only one sample still holds", flush=True)
    con.close()
    os.remove(f"{new}/work.duckdb")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    for x in ("counted", "list", "observations", "new"):
        p.add_argument(x)
    p.add_argument("--memory")
    a = p.parse_args()
    main(a.counted, a.list, a.observations, a.new, a.memory)
