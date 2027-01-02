"""Compares the finished download files with the counts an edition of the site was built from (site/edition/public.py).

  python check.py OUT COUNTED [WORK [DIGITS]]

COUNTED holds sequences/, found/ and samples.parquet. Both count the same runs, so the number of repeated sequences, their sample counts and their reads must be the same.
The site also calls a sequence whole if its two ends were only ever found in different reads. The files have those few under partial, as `either open`, and they are added here.
With WORK it also adds up every read: the three kinds together must hold what the observations do, run by run.
DIGITS is what make.py files was given as --digits in a trial.
"""
import sys

import duckdb

REGIONS = {"ITS1": 1, "ITS2": 2}


def check(out, counted, work=None, digits="0123456789abcdef"):
    con = duckdb.connect()
    con.execute("set enable_progress_bar = false")
    wrong = []

    def same(what, ours, theirs):
        print("same" if ours == theirs else "DIFFERENT", what, ours, theirs, flush=True)
        if ours != theirs:
            wrong.append(what)

    for region, n in REGIONS.items():
        ours = con.execute(f"select count(*), coalesce(sum(samples), 0)::bigint, coalesce(sum(reads), 0)::bigint from '{out}/repeated/{region}/*.parquet'").fetchone()
        theirs = con.execute(f"""select count(distinct key), count(*), coalesce(sum(reads), 0)::bigint from '{counted}/found/*.parquet'
            semi join (select key from '{counted}/sequences/*.parquet' where region = {n} and open_ends = 0 and contains('{digits}', lower(hex(id)[1]))) using (key)""").fetchone()
        either = con.execute(f"""select count(*), coalesce(sum(samples), 0)::bigint, coalesce(sum(reads), 0)::bigint from (select count(distinct sample) as samples, sum(reads) as reads
            from '{out}/partial/{region}/*.parquet' join '{out}/catalog/runs.parquet' using (run_no) where ends = 'either open' group by sequence having count(distinct sample) > 1)""").fetchone()
        print(f"{region}: either open", either)
        same(f"{region}: repeated sequences, sequence-sample pairs, reads", tuple(a + b for a, b in zip(ours, either)), theirs)
        held = con.execute(f"select count(distinct seq_no), coalesce(sum(reads), 0)::bigint from '{out}/counts/{region}/*.parquet'").fetchone()
        same(f"{region}: sequences and reads of counts against repeated", held, (ours[0], ours[2]))
    same("samples", con.execute(f"select count(*) from '{out}/catalog/samples.parquet'").fetchone(), con.execute(f"select count(*) from '{counted}/samples.parquet'").fetchone())
    if work:
        for region in (*REGIONS, "ITS"):
            rows = " union all by name ".join(f"select run_no, reads from '{out}/{kind}/{region}/*.parquet'" for kind in ("counts", "one-sample", "partial", "controls"))
            differ = con.execute(f"""select count(*) from (select run_no, sum(reads)::bigint as reads from ({rows}) group by all) a
                full join (select n as run_no, sum(reads)::bigint as reads from '{work}/runs/*.parquet' where region = '{region}' group by all) b using (run_no)
                where a.reads is distinct from b.reads""").fetchone()[0]
            same(f"{region}: runs whose reads do not add up", differ, 0)
    return wrong


if __name__ == "__main__":
    sys.exit(1 if check(*sys.argv[1:]) else 0)
