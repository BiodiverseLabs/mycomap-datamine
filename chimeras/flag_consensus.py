"""Chimera evidence for the Nanopore consensus sequences of ../sequences/consensus.py, in two tables of their own.

    python flag_consensus.py --consensus 'DIR/*.consensus.parquet' --runs runs.csv --out DIR [--vouchers vouchers.parquet]

consensus_chimeras.parquet: in one run, a consensus that two others, each with twice its reads or more, fit much better together
than either does alone. consensus_chimera_results.parquet: the verdict per sequence, comparing the studies that hold it by
consensus. Experimental runs (typical error 2-4%) are in the first table and left out of the second, like mocks and negatives.
Nothing here enters or changes the exact counts, nor the results of flag_runs.py, which can differ for the same sequence.
"""
import argparse
import collections
import os
from multiprocessing import get_context
from pathlib import Path

os.environ.setdefault("NUMBA_NUM_THREADS", "1")
import duckdb
import evidence
import nanopore
from flag_runs import fetch, sequence_key, write

METHOD, VERSION = "datamine-nanopore-chimeras", "1"
RUNS = {}                  # (run, region): [(sequence, reads)], most reads first. Filled before the workers are forked


def in_run(at):
    return at, nanopore.fused_calls(RUNS[at])


def without_fusion(task):
    """For each sequence: could two others in this run make it, however few reads they have?"""
    at, wanted = task
    parents, place = nanopore.Parents(RUNS[at]), {s: i for i, (s, _) in enumerate(RUNS[at])}
    return at, [(s, nanopore.suspected(parents.test(s, skip=place[s]), len(s))) for s in wanted]


def flag(rows, runs, vouchers, workers):
    """rows: (run, region, sequence, reads, status). runs: {run: (study, control role)}. Returns (candidates, results)."""
    RUNS.clear()
    built = set()
    for run, region, sequence, reads, status in sorted(rows, key=lambda r: (-r[3], r[2])):
        RUNS.setdefault((run, region), []).append((sequence, reads))
        if status == "built" and runs[run][1] == "sample":
            built.add((run, region))
    candidates, margins, held, tasks = [], collections.defaultdict(dict), collections.defaultdict(set), []
    with get_context("fork").Pool(workers) as pool:
        for (run, region), calls in pool.imap_unordered(in_run, sorted(RUNS, key=lambda at: -len(RUNS[at]))):
            found, study = RUNS[run, region], runs[run][0]
            for i, c in calls.items():
                (s, n), (left, left_n), (right, right_n) = found[i], found[c.left], found[c.right]
                candidates.append((run, region, sequence_key(s), sequence_key(left), sequence_key(right), c.join, c.one, c.two,
                                   n, left_n, right_n, METHOD, VERSION))
                if (run, region) in built:
                    margins[region, s][study] = max(c.one - c.two, margins[region, s].get(study, 0))
        for run, region in built:
            for s, _ in RUNS[run, region]:
                held[region, s].add(runs[run][0])
            wanted = [s for s, _ in RUNS[run, region] if (region, s) in margins and runs[run][0] not in margins[region, s]]
            if wanted:
                tasks.append(((run, region), wanted))
        present = collections.defaultdict(dict)
        for (run, region), answers in pool.imap_unordered(without_fusion, tasks):
            for s, yes in answers:
                study = runs[run][0]
                present[region, s][study] = present[region, s].get(study, False) or yes
    results = []
    for (region, s), studies in held.items():
        absent = sum(not yes for yes in present.get((region, s), {}).values())
        label = evidence.verdict(list(margins.get((region, s), {}).values()), absent, vouchers.get((region, s), 0))
        results.append((region, sequence_key(s), label, len(studies), absent))
    return candidates, results


def main():
    a = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    for name in ("consensus", "runs", "out"):
        a.add_argument("--" + name, required=True)
    for name in ("vouchers", "voucher-release"):
        a.add_argument("--" + name)
    a.add_argument("--release", default="draft")
    a.add_argument("--workers", type=int, default=os.cpu_count())
    a = a.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    # consensus_run is written last, so a run without it isn't finished
    rows = fetch(f"""select run, region::varchar, sequence, reads_used, status from read_parquet('{a.consensus}')
        join (select run, region, status from read_parquet('{a.consensus.replace('.consensus.parquet', '.consensus_run.parquet')}'))
        using (run, region)""")
    runs = {r: (s, c or "sample") for r, s, c in fetch(
        "select run, study, control_role from read_csv(?, all_varchar = true)", [a.runs])}
    vouchers = {(r, s): n for r, s, n in fetch(
        "select region, sequence, specimens from read_parquet(?)", [a.vouchers])} if a.vouchers else {}
    candidates, results = flag(rows, runs, vouchers, a.workers)
    print(len(candidates), collections.Counter((r[0], r[2]) for r in results))
    con = duckdb.connect()
    write(con, candidates, ["run", "region", "sequence_key", "left_parent", "right_parent", "join_at", "edits_one", "edits_two",
          "reads_used", "left_reads", "right_reads", "method", "method_version"], out / "consensus_chimeras.parquet")
    write(con, [(a.release, *r, a.voucher_release, METHOD, VERSION) for r in results],
          ["release", "region", "sequence_key", "result", "studies", "studies_without_parents", "voucher_release", "method",
           "method_version"], out / "consensus_chimera_results.parquet")


if __name__ == "__main__":
    main()
