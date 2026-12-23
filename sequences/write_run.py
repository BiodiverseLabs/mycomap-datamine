"""Reference writer: one sequencing run's reads to the per-run files in schema.sql.

  python write_run.py RUN OUTDIR --single x.fastq
  python write_run.py RUN OUTDIR --joined m.fastq --r1 nf.fastq --r2 nr.fastq   # vsearch --fastq_mergepairs output

--r1 and --r2 are the pairs that did not join, in the same order. Writes OUTDIR/RUN.reads.parquet,
.read_quality.parquet, .pairs.parquet and, last, .run_report.parquet: a run without a report is not finished.
"""
import argparse
import csv
import json
import tempfile
from collections import Counter
from pathlib import Path

import duckdb
import numpy as np

from common import reverse_complement, write_table

FORMAT = 1
PIPELINE = "reference-1"
KINDS = ("joined", "single", "r1", "r2")
SCHEMA = (Path(__file__).parent / "schema.sql").read_text()


def fastq(path):
    with open(path) as f:
        while header := f.readline():
            sequence = f.readline().strip().upper()
            f.readline()
            yield header[1:].split(), sequence, f.readline().rstrip("\n")


class Reads:
    """Distinct reads of one run, with copies and quality."""

    def __init__(self):
        self.rows = {}              # (kind, sequence) -> [copies, reversed, ee_sum, ee_min, errors]
        # errors is the summed error per base, or for a single copy just its qualities: an eighth of the memory
        self.counts = Counter()
        self.lengths = {"joined": [], "unjoined": []}
        self.levels, self.first, self.flowcells = set(), Counter(), Counter()

    def add(self, kind, header, sequence, quality):
        self.counts[kind] += 1
        if not sequence:
            return None
        q = np.frombuffer(quality.encode(), np.uint8).astype(np.int16) - 33
        if len(self.levels) < 20:
            self.levels.update(q.tolist())
        self.lengths["unjoined" if kind in ("r1", "r2") else "joined"].append(len(sequence))
        if kind != "r2":
            self.first[sequence[:20]] += 1
        for word in header[1:2]:                      # fastq-dump puts the original read name second
            parts = word.split(":")
            if len(parts) >= 7:
                self.flowcells[":".join((parts[0], parts[2], parts[3]))] += 1
        other = reverse_complement(sequence)
        flipped = other < sequence
        if flipped:
            sequence, q = other, q[::-1]
        errors = error_rates(q)
        ee = float(errors.sum())
        row = self.rows.get((kind, sequence))
        if row is None:
            self.rows[kind, sequence] = [1, int(flipped), ee, ee, q.astype(np.int8)]
        else:
            row[0] += 1
            row[1] += flipped
            row[2] += ee
            row[3] = min(row[3], ee)
            row[4] = (error_rates(row[4]) if row[0] == 2 else row[4]) + errors
        return kind, sequence

    def quality_kind(self):
        n = len(self.levels)
        return "none" if n == 0 else "constant" if n == 1 else "binned" if n <= 8 else "full"


def error_rates(q):
    return np.power(10.0, -q.astype(np.int16) / 10.0)


def quality7(mean_error):
    q = np.minimum(-10 * np.log10(np.maximum(mean_error, 1e-9)) + 1e-6, 41).astype(int)
    return (np.minimum(q // 6, 6) + 48).astype(np.uint8).tobytes().decode()


def load(con, table, columns, rows):
    """Bulk insert through a temporary CSV, which is far faster than row by row. '' becomes null."""
    if not rows:
        return
    with tempfile.NamedTemporaryFile("w", suffix=".csv", newline="") as f:
        csv.writer(f, quoting=csv.QUOTE_MINIMAL).writerows(rows)
        f.flush()
        con.execute(f"copy {table} ({columns}) from '{f.name}' (format csv, header false, delimiter ',', quote '\"', nullstr '')")


def write_run(run, outdir, joined=None, single=None, r1=None, r2=None, study=None, control_role="unknown", tools=""):
    if (r1 is None) != (r2 is None):
        raise ValueError("r1 and r2 go together")
    reads, pairs = Reads(), Counter()
    for kind, path in (("joined", joined), ("single", single)):
        if path:
            for header, sequence, quality in fastq(path):
                reads.add(kind, header, sequence, quality)
    if r1:
        for a, b in zip(fastq(r1), fastq(r2), strict=True):
            pairs[reads.add("r1", *a), reads.add("r2", *b)] += 1

    has_quality = reads.quality_kind() in ("full", "binned")
    order = sorted(reads.rows, key=lambda k: (KINDS.index(k[0]), -reads.rows[k][0], k[1]))
    number = {k: i for i, k in enumerate(order, 1)}
    con = duckdb.connect()
    con.execute(SCHEMA)
    rows, quality = [], []
    for k in order:
        copies, flipped, ee_sum, ee_min, errors = reads.rows[k]
        rows.append((run, number[k], k[0], k[1], copies, flipped,
                     ee_sum / copies if has_quality else "", ee_min if has_quality else ""))
        if has_quality:
            quality.append((run, number[k], quality7((error_rates(errors) if copies == 1 else errors) / copies)))
    load(con, "reads", "run, read_no, kind, sequence, copies, copies_reversed, ee_mean, ee_min", rows)
    load(con, "read_quality", "run, read_no, quality7", quality)
    load(con, "pairs", "run, r1_no, r2_no, copies",
         sorted((run, number[a], number[b], n) for (a, b), n in pairs.items() if a and b))

    quantiles = {k: [int(x) for x in np.percentile(v, (0, 5, 25, 50, 75, 95, 100))] if v else []
                 for k, v in reads.lengths.items()}
    c = reads.counts
    con.execute("""insert into run_reports (run, study, format, pipeline, tools, finished_at, control_role, pairs_in,
        singles_in, joined, unjoined, distinct_reads, seen_once, quality_kind, length_quantiles,
        unjoined_length_quantiles, flowcells, first_bases)
        values (?, ?, ?, ?, ?, now()::timestamp, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                [run, study, FORMAT, PIPELINE, tools, control_role, c["joined"] + c["r1"], c["single"], c["joined"], c["r1"],
                 len(order), sum(r[0] == 1 for r in reads.rows.values()), reads.quality_kind(), quantiles["joined"],
                 quantiles["unjoined"], [x for x, _ in reads.flowcells.most_common(8)],
                 [x for x, _ in reads.first.most_common(5)]])
    out = Path(outdir)
    out.mkdir(parents=True, exist_ok=True)
    for table in ("reads", "read_quality", "pairs", "run_reports"):
        name = "run_report" if table == "run_reports" else table
        write_table(con, table, str(out / f"{run}.{name}.parquet"))
    return {"distinct": len(order), **c}


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("run")
    p.add_argument("outdir")
    for x in ("joined", "single", "r1", "r2", "study", "tools"):
        p.add_argument("--" + x)
    p.add_argument("--control-role", default="unknown")
    a = vars(p.parse_args())
    print(json.dumps(write_run(**{k.replace("-", "_"): v for k, v in a.items() if v is not None})))


if __name__ == "__main__":
    main()
