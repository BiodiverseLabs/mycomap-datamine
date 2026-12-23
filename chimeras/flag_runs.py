"""Run the chimera evidence over finished runs and write the three chimera tables of ../sequences/schema.sql.

    python flag_runs.py --observations observations.parquet --runs runs.csv --out DIR [--vouchers vouchers.parquet]

runs.csv needs run, study, control_role and platform. vouchers.parquet needs region, sequence and specimens (a count).
Only complete regions are tested. Nanopore runs are skipped: nearly every raw read is unique, so there are no copies to
compare. Counts are read, never changed. read_shapes covers only reads placed as "joined" (--reads, --placements).
"""
import argparse
import collections
import os
import sys
from multiprocessing import get_context
from pathlib import Path

os.environ.setdefault("NUMBA_NUM_THREADS", "1")
sys.path[:0] = [str(Path(__file__).parent), str(Path(__file__).parents[1] / "sequences")]
import duckdb
import evidence as e
import pandas as pd
from common import sequence_key

METHOD, VERSION = "datamine-chimeras", "3"
SKIPPED = {"OXFORD_NANOPORE"}
RUNS = {}                  # run: (sequences, copies), most copies first. Filled before the workers are forked


def in_run(run):
    sequences, copies = RUNS[run]
    found = e.fusions(sequences, copies)
    copy_of = e.copies_of_suspects(sequences, copies, found)
    return run, [(i, f, c) for i, (f, c) in enumerate(zip(found, copy_of)) if f or c is not None]


def without_fusion(task):
    """For each (sequence, sequence it copies or None): are possible parents in this run?"""
    run, wanted = task
    packed = e.pack(RUNS[run][0])
    return run, [(s, e.parents_present(s, packed) or bool(c and e.parents_present(c, packed))) for s, c in wanted]


def fetch(sql, values=()):
    """Rows from a connection that is closed again: forking while DuckDB's threads run can leave a worker waiting forever."""
    with duckdb.connect() as con:
        return con.execute(sql, values).fetchall()


def region_tables(observations, region, roles, vouchers, pool_size):
    rows = fetch(f"""select run, list(sequence order by copies desc, sequence), list(copies order by copies desc, sequence)
        from '{observations}' where region = ? and left_edge = 'closed' and right_edge = 'closed' group by run""", [region])
    RUNS.clear()
    RUNS.update({r: (s, c) for r, s, c in rows if roles[r][2] not in SKIPPED})
    skipped = {x for r, s, _ in rows if roles[r][2] in SKIPPED for x in s}
    del rows
    order = sorted(RUNS, key=lambda r: -len(RUNS[r][0]))
    candidates, margins, copied = [], collections.defaultdict(dict), {}
    with get_context("fork").Pool(pool_size) as pool:
        for run, hits in pool.imap_unordered(in_run, order):
            seqs, n = RUNS[run]
            study, role, _ = roles[run]
            fused = {i: f for i, f, _ in hits if f}
            for i, f, c in hits:
                # a copy of a suspect is explained by the suspect's parents. Its margin is the suspect's
                g = fused[c] if c is not None else f
                key = lambda j: sequence_key(seqs[j])
                candidates.append((run, region, key(i), key(g.left), key(g.right), g.join_from, g.join_to, g.margin, n[i],
                                   n[g.left], n[g.right], key(c) if c is not None else None, METHOD, VERSION))
                if role == "sample":
                    margins[seqs[i]][study] = max(g.margin, margins[seqs[i]].get(study, 0))
                    if c is not None:
                        copied.setdefault(seqs[i], seqs[c])
        # studies that hold a suspect without a fusion: could its parents be there at all?
        suspects = {s for s, m in margins.items() if max(m.values()) >= e.MARGIN}
        studies, tasks = collections.defaultdict(set), []
        for run in order:
            study, role, _ = roles[run]
            if role == "sample":
                for s in RUNS[run][0]:
                    studies[s].add(study)
                wanted = [(s, copied.get(s)) for s in RUNS[run][0]
                          if s in suspects and study not in margins[s]]
                if wanted:
                    tasks.append((run, wanted))
        present = collections.defaultdict(dict)
        for run, answers in pool_map(pool_size, without_fusion, tasks):
            for s, yes in answers:
                study = roles[run][0]
                present[s][study] = present[s].get(study, False) or yes
    results = []
    for s, held in studies.items():
        absent = sum(not yes for yes in present.get(s, {}).values())
        label = e.verdict(list(margins.get(s, {}).values()), absent, vouchers.get((region, s), 0))
        results.append((region, sequence_key(s), label, len(held), absent))
    results += [(region, sequence_key(s), "not testable", 0, 0) for s in skipped if s not in studies
                if vouchers.get((region, s), 0) < 2]
    results += [(region, sequence_key(s), "matches specimens", 0, 0) for s in skipped if s not in studies
                if vouchers.get((region, s), 0) >= 2]
    return candidates, results


def pool_map(size, f, tasks):
    with get_context("fork").Pool(size) as pool:
        yield from pool.imap_unordered(f, tasks)


def write(con, rows, columns, path):
    frame = pd.DataFrame(rows, columns=columns)
    for c in frame.columns:
        if c.endswith(("_key", "_parent")) or c == "copy_of":
            frame[c] = frame[c].map(lambda u: None if u is None else str(u))
    con.register("frame", frame)
    casts = ", ".join(f"{c}::uuid as {c}" if c.endswith(("_key", "_parent")) or c == "copy_of" else c for c in columns)
    con.execute(f"copy (select {casts} from frame order by region, sequence_key) to '{path}.tmp' (format parquet, compression zstd)")
    con.unregister("frame")
    os.replace(f"{path}.tmp", path)


def main():
    a = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    for name in ("observations", "runs", "out"):
        a.add_argument("--" + name, required=True)
    for name in ("vouchers", "reads", "placements", "flanks"):
        a.add_argument("--" + name)
    a.add_argument("--release", default="draft")
    a.add_argument("--voucher-release")
    a.add_argument("--workers", type=int, default=os.cpu_count())
    a = a.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    roles = {r: (s, c, p) for r, s, c, p in fetch("select run, study, control_role, platform from read_csv(?)", [a.runs])}
    vouchers = {(r, s): n for r, s, n in fetch(
        "select region, sequence, specimens from read_parquet(?)", [a.vouchers])} if a.vouchers else {}
    candidates, results = [], []
    for region in ("ITS1", "ITS2", "ITS"):
        c, r = region_tables(a.observations, region, roles, vouchers, a.workers)
        candidates += c
        results += [(a.release, *x[:5], a.voucher_release, METHOD, VERSION) for x in r]
        print(region, len(c), collections.Counter(x[2] for x in r), flush=True)
    con = duckdb.connect()
    write(con, candidates, ["run", "region", "sequence_key", "left_parent", "right_parent", "join_from", "join_to", "margin",
          "copies", "left_copies", "right_copies", "copy_of", "method", "method_version"], out / "chimera_candidates.parquet")
    write(con, results, ["release", "region", "sequence_key", "result", "studies", "studies_without_parents",
          "voucher_release", "method", "method_version"], out / "chimera_results.parquet")
    if a.reads and a.placements:
        flanks = e.load_flanks(a.flanks)
        joined = con.execute(f"""select run, read_no, sequence from read_parquet('{a.reads}')
            join (select run, read_no from '{a.placements}' where status = 'joined') using (run, read_no)""").fetchall()
        shapes = pd.DataFrame([(r, n, e.shape(s, flanks), METHOD, VERSION) for r, n, s in joined],
                              columns=["run", "read_no", "shape", "method", "method_version"])
        con.register("shapes", shapes)
        con.execute(f"copy (select * from shapes order by run, read_no) to '{out}/read_shapes.parquet' (format parquet, compression zstd)")
        print("shapes", shapes["shape"].value_counts().to_dict())


if __name__ == "__main__":
    main()
