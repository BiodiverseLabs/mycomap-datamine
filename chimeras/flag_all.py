"""The chimera evidence over hundreds of thousands of runs, too many to hold in memory. flag_runs.py does the same for a few hundred.

The observations are packed files with whole runs in them, sorted by run. Each step takes one file or joins what the files gave, so the
files can be shared out over machines:

    python flag_all.py pages    --sequences 'counted/sequences/*.parquet' --out pages.npy
    python flag_all.py scan     --observations p0000.parquet --runs runs.csv --pages pages.npy --out scan/p0000.parquet
    python flag_all.py suspects --scans 'scan/*.parquet' --runs runs.csv --out suspects.parquet
    python flag_all.py weigh    --observations p0000.parquet --runs runs.csv --suspects suspects.parquet --out weigh/p0000.parquet
    python flag_all.py results  --scans 'scan/*.parquet' --weighed 'weigh/*.parquet' --runs runs.csv --out chimeras.parquet

runs.csv needs run, study, control_role and platform. With study_group, studies that deposited the same samples count as one. Runs that are not
in it are left out, and so are runs in --leave-out, one a line. --sequences are those of site/edition/public.py: the sequences with a page.
Only ITS1 and ITS2 read from end to end are tested, only in samples (not in controls), and not in Nanopore runs: nearly every raw read there is unique.

chimeras.parquet has one row for each sequence with a page that is a suspect in some study, with the numbers behind the label and not the label,
because the last thing it depends on, how many specimens match, changes every day: evidence.verdict() gives it. A sequence that is not in the
file was never at least 3 edits from both parents of a fusion. Sequences "too close to call" are not listed.
"""
import argparse
import csv
import hashlib
import itertools
import os
import sys
import time
from multiprocessing import get_context
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import duckdb
import evidence as e
import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq

REGIONS = ("ITS1", "ITS2")
SKIPPED = {"OXFORD_NANOPORE"}
BATCH = 400_000            # rows read at once, or one run if it has more
WHOLE = "left_edge = 'closed' and right_edge = 'closed'"
SCAN = pa.schema([("run", pa.string()), ("region", pa.string()), ("key", pa.string()), ("sequence", pa.string()), ("copies", pa.int32()),
                  ("margin", pa.int32()), ("left_parent", pa.string()), ("right_parent", pa.string()), ("join_from", pa.int32()), ("join_to", pa.int32()),
                  ("left_copies", pa.int32()), ("right_copies", pa.int32()), ("copy_of", pa.string()), ("copied", pa.string())])
WEIGHED = pa.schema([("run", pa.string()), ("region", pa.string()), ("sequence", pa.string()), ("parents", pa.bool_())])
PAGES = None               # filled before the workers are forked


def key(sequence):
    """The first 128 bits of the sequence's ID, as in ../sequences/common.py."""
    return hashlib.sha256(sequence.encode()).hexdigest()[:32]


def connect(memory=None, threads=None):
    con = duckdb.connect()
    con.execute(f"set enable_progress_bar = false; set preserve_insertion_order = false; set temp_directory = 'duckdb.{os.getpid()}.tmp'")
    if memory:
        con.execute(f"set memory_limit = '{memory}'")
    if threads:
        con.execute(f"set threads = {threads}")
    return con


def study_of(path, leave_out=None):
    """{run: study group} of the runs that are tested."""
    out = set(Path(leave_out).read_text().split()) if leave_out else set()
    with open(path, newline="") as f:
        return {r["run"]: r.get("study_group") or r["study"] for r in csv.DictReader(f)
                if r["control_role"] == "sample" and r["platform"] not in SKIPPED and r["run"] not in out}


def tested(con, a):
    con.execute("create table tested (run varchar, study varchar)")
    runs = study_of(a.runs, a.leave_out)
    names, studies = pa.array(list(runs)), pa.array(list(runs.values()))
    listed = pa.table({"run": names, "study": studies})  # noqa: F841  DuckDB reads it by its name
    con.execute("insert into tested from listed")


def batches(observations, a):
    """The tested runs of a file, in the file's order, as (first run, last run, {runs}) of about BATCH rows."""
    with connect() as con:
        tested(con, a)
        rows = con.execute(f"select run, count(*) from read_parquet('{observations}') semi join tested using (run) where region in {REGIONS} group by 1 order by 1").fetchall()
    out, held = [], 0
    for run, n in rows:
        if not out or held + n > BATCH:
            out.append([])
            held = 0
        out[-1].append(run)
        held += n
    return out


def runs_of(observations, runs):
    """(run, region, sequences, copies) for each run and region, most copies first."""
    with connect(threads=1) as con:
        rows = con.execute(f"""select run, region, sequence, copies from read_parquet('{observations}')
            where run between ? and ? and run in (select unnest(?)) and region in {REGIONS} and {WHOLE} order by run, region, copies desc, sequence""", [runs[0], runs[-1], runs])
        while_open = itertools.chain.from_iterable(iter(lambda: rows.fetchmany(100_000), []))
        for (run, region), some in itertools.groupby(while_open, key=lambda r: r[:2]):
            sequences, copies = map(list, zip(*((r[2], r[3]) for r in some)))
            yield run, region, sequences, copies


# ---------------------------------------------------------------- the steps

def pages(a):
    """The sequences that have a page, as sorted numbers: 64 bits of each ID, one list per region."""
    with connect(a.memory) as con:
        lists = [con.execute(f"select ('0x' || left(hex(id), 16))::ubigint as n from read_parquet('{a.sequences}') where region = ? and open_ends = 0", [r]).fetchnumpy()["n"]
                 for r in (1, 2)]
    with open(a.out, "wb") as f:
        for x in lists:
            np.save(f, np.sort(np.asarray(x, np.uint64)))


def has_page(region, k):
    x, n = PAGES[region], np.uint64(int(k[:16], 16))
    i = np.searchsorted(x, n)
    return i < len(x) and x[i] == n


def scan_batch(task):
    found = []
    for run, region, sequences, copies in runs_of(*task):
        fused = e.fusions(sequences, copies)
        copy_of = e.copies_of_suspects(sequences, copies, fused)
        for i, (f, c) in enumerate(zip(fused, copy_of)):
            # A copy of a suspect is explained by the suspect's parents, and its margin is the suspect's.
            g = f if c is None else fused[c]
            if g is None or g.margin < e.MARGIN:
                continue
            k = key(sequences[i])
            if has_page(region, k):
                found.append((run, region, k, sequences[i], copies[i], g.margin, key(sequences[g.left]), key(sequences[g.right]), g.join_from, g.join_to,
                              copies[g.left], copies[g.right], None if c is None else key(sequences[c]), None if c is None else sequences[c]))
    return found


def write(rows, schema, path):
    """Writes lists of rows as they come. The file has its name only once it is whole."""
    n = 0
    with pq.ParquetWriter(f"{path}.tmp", schema, compression="zstd") as w:
        for some in rows:
            if some:
                w.write_table(pa.table([pa.array(c, t) for c, t in zip(zip(*some), schema.types)], schema=schema))
                n += len(some)
    os.replace(f"{path}.tmp", path)
    return n


def pool(a, work, tasks):
    with get_context("fork").Pool(a.workers, maxtasksperchild=50) as p:
        yield from p.imap_unordered(work, tasks)


def scan(a):
    global PAGES
    with open(a.pages, "rb") as f:
        PAGES = {r: np.load(f) for r in REGIONS}
    tasks = [(a.observations, runs) for runs in batches(a.observations, a)]
    print("rows", write(pool(a, scan_batch, tasks), SCAN, a.out), flush=True)


def suspects(a):
    """One row for each suspect: the studies that explain it, and the more common suspect it is a copy of in some run, whose
    parents explain it too."""
    with connect(a.memory) as con:
        tested(con, a)
        con.execute(f"""copy (select region, sequence, list(distinct study) as studies, arg_max(copied, (copies, run)) as copied
            from read_parquet('{a.scans}') join tested using (run) group by region, sequence) to '{a.out}' (format parquet, compression zstd)""")
        print("suspects", con.execute(f"select region, count(*) from '{a.out}' group by 1 order by 1").fetchall(), flush=True)


def weigh_batch(task):
    observations, wanted = task
    found = []
    for run, region, sequences, copies in runs_of(observations, sorted({r for r, _ in wanted})):
        if (run, region) not in wanted:
            continue
        packed = e.pack(sequences)
        # A fusion 1 or 2 edits from a parent doesn't make it a suspect here, but its parents are there.
        fused = {s for s, f in zip(sequences, e.fusions(sequences, copies)) if f}
        for s, copied in wanted[run, region]:
            found.append((run, region, s, s in fused or e.parents_present(s, packed) or bool(copied and e.parents_present(copied, packed))))
    return found


def weigh(a):
    """For each suspect in each run of a study that doesn't explain it: could any two sequences there, however rare, be its parents?"""
    wanted = {}
    with connect(a.memory) as con:
        tested(con, a)
                # The file's own sequences are held in memory and the suspects of all files pass by them, with only what a match needs.
        con.execute(f"""create table held as select run, study, region, sequence from read_parquet('{a.observations}') join tested using (run) where region in {REGIONS} and {WHOLE}
            and hash(sequence) in (select hash(sequence) from read_parquet('{a.suspects}'))""")
        found = con.execute(f"""select o.run, o.region, o.sequence, s.copied from read_parquet('{a.suspects}') s join held o on s.region = o.region and s.sequence = o.sequence
            where not list_contains(s.studies, o.study)""")
        for run, region, s, copied in itertools.chain.from_iterable(iter(lambda: found.fetchmany(100_000), [])):
            wanted.setdefault((run, region), []).append((s, copied))
    tasks = []
    for runs in batches(a.observations, a):
        some = {(r, g): wanted[r, g] for r in runs for g in REGIONS if (r, g) in wanted}
        # In pieces, or one batch with many suspects would keep a machine waiting for its last core.
        for k, v in list(some.items()):
            if len(v) > 2000:
                tasks += [(a.observations, {k: v[i:i + 2000]}) for i in range(0, len(v), 2000)]
                del some[k]
        if some:
            tasks.append((a.observations, some))
    print("rows", write(pool(a, weigh_batch, tasks), WEIGHED, a.out), flush=True)


def results(a):
    """`studies` hold it whole; in `explained` it is a fusion, in `without_parents` no run holds possible parents, and in the rest the parents are there but not twice as
    common, or one is only 1 or 2 edits from it. The parents, the join and the margin are those of the run with the most copies of it, where possible one in which it is itself a fusion."""
    with connect(a.memory) as con:
        tested(con, a)
        con.execute(f"""create table seen as select region, key, any_value(sequence) as sequence, count(distinct study) as explained, count(*) as runs,
                arg_max(struct_pack(run, copies, margin, left_parent, right_parent, join_from, join_to, left_copies, right_copies, copy_of), ((copied is null)::int, copies, margin, run)) as best
            from read_parquet('{a.scans}') join tested using (run) group by region, key""")
        con.execute(f"""create table held as select region, sequence, count(*) as studies, count(*) filter (not parents) as without_parents from (
            select region, sequence, study, bool_or(parents) as parents from read_parquet('{a.weighed}') join tested using (run) group by all) group by all""")
        con.execute(f"""copy (select region, key, explained + coalesce(h.studies, 0) as studies, explained, coalesce(without_parents, 0) as without_parents, runs, best.*
            from seen left join held h using (region, sequence) order by region, key) to '{a.out}' (format parquet, compression zstd)""")
        print(con.execute(f"""select region, case when without_parents >= {e.MIN_STUDIES} then 'seen without parents' when without_parents > 0 then 'disputed' else 'suspected' end as label,
            count(*), count(*) filter (studies > 1) as in_more_studies from '{a.out}' group by all order by all""").fetchall(), flush=True)


STEPS = {"pages": (pages, "sequences out"), "scan": (scan, "observations runs pages out"), "suspects": (suspects, "scans runs out"),
         "weigh": (weigh, "observations runs suspects out"), "results": (results, "scans weighed runs out")}


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    steps = p.add_subparsers(dest="step", required=True)
    for name, (_, needs) in STEPS.items():
        s = steps.add_parser(name)
        for x in needs.split():
            s.add_argument(f"--{x}", required=True)
        s.add_argument("--leave-out")
        s.add_argument("--memory")
        s.add_argument("--workers", type=int, default=os.cpu_count())
    a = p.parse_args()
    began = time.time()
    STEPS[a.step][0](a)
    print(a.step, f"{time.time() - began:.0f} s", flush=True)


if __name__ == "__main__":
    main()
