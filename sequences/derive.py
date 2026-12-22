"""Place reads on ITS and count observations. Repeatable: it needs only the per-run files.

  python derive.py RUN DIR --flanks flanks.tsv

Reads the flank list cannot fully place are left for pyitsx: status "incomplete" or "unplaced" when the read was seen
2 or more times in the run, "deferred" when it was seen once. DIR/RUN.todo.fa lists the first kind.
"""
import argparse
import json
from collections import Counter
from pathlib import Path

import duckdb
import numpy as np

import boundaries
from common import reverse_complement, write_table
from write_run import SCHEMA, load


def region_errors(quality, start, end, reversed_):
    """Expected errors of oriented bases start..end from the 7-level quality (middle of each level)."""
    q = np.frombuffer(quality.encode(), np.uint8).astype(int) - 48
    q = q[::-1] if reversed_ else q
    return float(np.power(10.0, -(q[start:end] * 6 + 2.5) / 10).sum())


def observe(reads, pairs, quality, flanks):
    """reads: {read_no: (kind, sequence, copies)}. Returns placements, observations."""
    placements, pieces = {}, {}
    for no, (kind, s, copies) in reads.items():
        p = boundaries.place(s, flanks)
        status = p.status
        if status in ("unplaced", "incomplete", "conflict") and copies == 1:
            status = "deferred"
        placements[no] = (status, p.reversed, p.cuts)
        oriented = reverse_complement(s) if p.reversed else s
        pieces[no] = [(name, oriented[i:j], left, right, i, j)
                      for name, i, j, left, right in boundaries.regions(oriented, p.cuts, flanks)
                      if "missed" not in (left, right)]
    totals = {}

    def count(no, piece, copies, mate):
        name, s, left, right, i, j = piece
        t = totals.setdefault((name, s, left, right), [0, 0, 0.0, None])
        t[0] += copies
        t[1] += copies if mate else 0
        if no in quality:
            ee = region_errors(quality[no], i, j, placements[no][1])
            t[2] += ee * copies
            t[3] = ee if t[3] is None else min(t[3], ee)

    for no, (kind, s, copies) in reads.items():
        if kind in ("joined", "single"):
            for piece in pieces[no]:
                count(no, piece, copies, False)
    for a, b, copies in pairs:                       # one pair is one count per region, and a complete read beats a partial
        for name in ("ITS1", "ITS2", "ITS"):
            both = [(no, p) for no in (a, b) for p in pieces[no] if p[0] == name]
            whole = [(no, p) for no, p in both if p[2] == p[3] == "closed"]
            for i, (no, piece) in enumerate(whole[:1] or both):
                count(no, piece, copies, i > 0)
    return placements, totals


def derive(run, directory, flanks_path):
    d = Path(directory)
    flanks = boundaries.load(flanks_path)
    rules = f"{Path(flanks_path).stem}+{boundaries.RULES}"
    con = duckdb.connect()
    con.execute(SCHEMA)
    read = lambda name, cols: con.execute(f"select {cols} from '{d / run}.{name}.parquet'").fetchall()
    reads = {no: (k, s, n) for no, k, s, n in read("reads", "read_no, kind, sequence, copies")}
    quality = dict(read("read_quality", "read_no, quality7"))
    placements, totals = observe(reads, read("pairs", "r1_no, r2_no, copies"), quality, flanks)
    load(con, "placements", "run, read_no, rules, status, method, reversed, ssu_end, s58_start, s58_end, lsu_start",
         [(run, no, rules, status, "flanks" if cuts else "", "" if rev is None else rev,
           *(cuts.get(b, "") for b in boundaries.ORDER)) for no, (status, rev, cuts) in placements.items()])
    load(con, "observations", "run, rules, region, sequence, left_edge, right_edge, copies, copies_mate, ee_mean, ee_min",
         [(run, rules, *key, n, mate, ee / n if low is not None else "", "" if low is None else low)
          for key, (n, mate, ee, low) in sorted(totals.items(), key=lambda x: (x[0][0], -x[1][0], x[0][1]))])
    write_table(con, "placements", str(d / f"{run}.placements.parquet"))
    write_table(con, "observations", str(d / f"{run}.observations.parquet"))
    with open(d / f"{run}.todo.fa", "w") as f:
        for no, (status, _, _) in placements.items():
            if status in ("unplaced", "incomplete", "conflict"):
                f.write(f">{run}.{no}\n{reads[no][1]}\n")
    return {"reads": dict(Counter(s for s, _, _ in placements.values())), "observations": len(totals)}


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("run")
    p.add_argument("directory")
    p.add_argument("--flanks", required=True)
    a = p.parse_args()
    print(json.dumps(derive(a.run, a.directory, a.flanks)))


if __name__ == "__main__":
    main()
