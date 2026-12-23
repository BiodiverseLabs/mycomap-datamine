"""Reference writer: one sequencing run's reads to the per-run files in schema.sql.

  python write_run.py RUN OUTDIR --single x.fastq
  python write_run.py RUN OUTDIR --joined m.fastq --r1 nf.fastq --r2 nr.fastq   # vsearch --fastq_mergepairs output

--r1 and --r2 are the pairs that did not join, in the same order. Writes OUTDIR/RUN.reads.parquet,
.read_quality.parquet, .pairs.parquet and, last, .run_report.parquet: a run without a report is not finished.
Reads go through temporary files in OUTDIR, so a run may be larger than memory. They take about as much disk as the FASTQ files.
"""
import argparse
import csv
import hashlib
import json
import os
import tempfile
import uuid
from collections import Counter
from concurrent.futures import Future, ProcessPoolExecutor
from contextlib import contextmanager
from multiprocessing import get_context
from pathlib import Path

import duckdb
import numpy as np

from common import insert_sorted, reverse_complement, write_table

FORMAT = 1
PIPELINE = "reference-1"
KINDS = ("joined", "single", "r1", "r2")
PART_BYTES = 100_000_000     # of FASTQ handled at a time by each process, which needs up to about 1 GB of memory for it
MAX_PARTS = 800              # files a process keeps open
SCHEMA = (Path(__file__).parent / "schema.sql").read_text()


@contextmanager
def workers(jobs):
    """A function that starts another in one of jobs processes and returns its future; with one job, it just runs it."""
    if jobs > 1:
        with ProcessPoolExecutor(jobs, mp_context=get_context("spawn")) as pool:
            yield pool.submit
    else:
        def now(f, *args):
            done = Future()
            done.set_result(f(*args))
            return done
        yield now


def fastq(path):
    with open(path) as f:
        while header := f.readline():
            sequence = f.readline().strip().upper()
            f.readline()
            yield header[1:].split(), sequence, f.readline().rstrip("\n")


def split(kind, path, work, parts):
    """First pass over one input file: spread its reads over PARTS files by sequence, so that equal reads meet in one of them.

    Writes WORK/KIND.N (one line per read, in input order: strand, sequence, quality) and WORK/KIND.keys (16 bytes per input read,
    all zero for an empty one). Returns what the run report needs."""
    reads, lengths, levels, first, flowcells = 0, Counter(), set(), Counter(), Counter()
    outs = [open(f"{work}/{kind}.{n}", "w", buffering=1 << 17) for n in range(parts)]
    with open(f"{work}/{kind}.keys", "wb") as keys:
        for header, sequence, quality in fastq(path):
            reads += 1
            if not sequence:
                keys.write(bytes(16))
                continue
            levels.update(quality)
            lengths[len(sequence)] += 1
            if kind != "r2":
                first[sequence[:20]] += 1
            for word in header[1:2]:                      # fastq-dump puts the original read name second
                fields = word.split(":")
                if len(fields) >= 7:
                    flowcells[":".join((fields[0], fields[2], fields[3]))] += 1
            other = reverse_complement(sequence)
            flipped = other < sequence
            if flipped:
                sequence, quality = other, quality[::-1]
            key = read_key(sequence)
            keys.write(key)
            outs[int.from_bytes(key[:4], "little") % parts].write(f"{'-' if flipped else '+'}{sequence}\t{quality}\n")
    for f in outs:
        f.close()
    return reads, lengths, levels, first, flowcells


def read_key(sequence):
    return hashlib.blake2b(sequence.encode(), digest_size=16).digest()


def distinct(kind, part, work):
    """Second pass over one part: its distinct reads, with copies and quality, to WORK/KIND.N.parquet."""
    rows, path = {}, f"{work}/{kind}.{part}"       # sequence -> [copies, reversed, ee_sum, ee_min, errors]
    # errors is the summed error per base, or for a single copy just its qualities: an eighth of the memory
    with open(path) as f:
        for line in f:
            sequence, quality = line[1:].rstrip("\n").split("\t")
            q = np.frombuffer(quality.encode(), np.uint8).astype(np.int8) - np.int8(33)
            errors = error_rates(q)
            ee, flipped, row = float(errors.sum()), line[0] == "-", rows.get(sequence)
            if row is None:
                rows[sequence] = [1, int(flipped), ee, ee, q]
            else:
                row[0] += 1
                row[1] += flipped
                row[2] += ee
                row[3] = min(row[3], ee)
                row[4] = (error_rates(row[4]) if row[0] == 2 else row[4]) + errors
    con = duckdb.connect()
    con.execute("set threads = 1")
    con.execute(SCHEMA)
    con.execute(PART)
    load(con, "part", "kind, sequence, copies, copies_reversed, ee_mean, ee_min, quality7, key",
         ((kind, s, n, flipped, ee / n, low, quality7((error_rates(e) if n == 1 else e) / n), uuid.UUID(bytes=read_key(s)))
          for s, (n, flipped, ee, low, e) in rows.items()))
    con.execute(f"copy (from part order by copies desc, sequence) to '{path}.parquet' (compression zstd, row_group_size 10000)")
    os.remove(path)


PART = """create table part (kind read_kind, sequence varchar, copies integer, copies_reversed integer, ee_mean float, ee_min float,
    quality7 varchar, key uuid)"""


def error_rates(q):
    return np.power(10.0, -q.astype(np.int16) / 10.0)


def quality7(mean_error):
    q = np.minimum(-10 * np.log10(np.maximum(mean_error, 1e-9)) + 1e-6, 41).astype(int)
    return (np.minimum(q // 6, 6) + 48).astype(np.uint8).tobytes().decode()


def load(con, table, columns, rows):
    """Bulk insert through a temporary CSV, which is far faster than row by row. '' becomes null."""
    with tempfile.NamedTemporaryFile("w", suffix=".csv", newline="") as f:
        csv.writer(f, quoting=csv.QUOTE_MINIMAL).writerows(rows)
        f.flush()
        if not f.tell():
            return
        con.execute(f"copy {table} ({columns}) from '{f.name}' (format csv, header false, delimiter ',', quote '\"', nullstr '')")


def write_run(run, outdir, joined=None, single=None, r1=None, r2=None, study=None, control_role="unknown", tools="", jobs=1,
              memory=None, part_bytes=PART_BYTES):
    """jobs: processes. memory: for DuckDB, such as "20GB"; beyond it, it writes to disk. The files do not depend on either."""
    if (r1 is None) != (r2 is None):
        raise ValueError("r1 and r2 go together")
    inputs = {k: p for k, p in zip(KINDS, (joined, single, r1, r2)) if p}
    out = Path(outdir)
    out.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=f".{run}.", dir=out) as work, workers(jobs) as start:
        parts = {k: min(1 + os.path.getsize(p) // part_bytes, MAX_PARTS) for k, p in inputs.items()}
        stats = {k: start(split, k, p, work, parts[k]) for k, p in inputs.items()}
        stats = {k: x.result() for k, x in stats.items()}
        for x in [start(distinct, k, n, work) for k in inputs for n in range(parts[k])]:
            x.result()
        con = duckdb.connect(f"{work}/db")
        con.execute(f"set temp_directory = '{work}/spill'")
        con.execute(f"set threads = {jobs}")
        if memory:
            con.execute(f"set memory_limit = '{memory}'")
        con.execute(SCHEMA)
        kind_of = quality_kind(set().union(*(x[2] for x in stats.values())))
        scored = kind_of in ("full", "binned")
        con.execute(PART)
        if inputs:
            con.execute(f"create view unsorted as select * replace (kind::read_kind as kind) from read_parquet('{work}/*.parquet')")
            insert_sorted(con, "part", "unsorted", "kind")
        con.execute("create view numbered as select (rowid + 1)::int read_no, * from part")
        ee = "ee_mean, ee_min" if scored else "null::float ee_mean, null::float ee_min"
        write_table(con, f"(select '{run}' run, read_no, kind, sequence, copies, copies_reversed, {ee} from numbered)", str(out / f"{run}.reads.parquet"))
        write_table(con, f"(select '{run}' run, read_no, quality7 from numbered where {scored})", str(out / f"{run}.read_quality.parquet"))
        if r1:
            count_pairs(con, run, work)
        write_table(con, "pairs", str(out / f"{run}.pairs.parquet"))
        report(con, run, study, control_role, tools, stats, kind_of)
        write_table(con, "run_reports", str(out / f"{run}.run_report.parquet"))
        return {"distinct": con.execute("select count(*) from numbered").fetchone()[0], **{k: x[0] for k, x in stats.items()}}


def count_pairs(con, run, work):
    """Which reads occurred together, from the keys that both input files left in the same order."""
    a, b = (np.fromfile(f"{work}/{k}.keys", ">u8").astype(np.uint64).reshape(-1, 2) for k in ("r1", "r2"))
    if len(a) != len(b):
        raise ValueError(f"{len(a)} forward and {len(b)} reverse reads: the files do not match")
    seen = {"a1": a[:, 0], "a2": a[:, 1], "b1": b[:, 0], "b2": b[:, 1]}      # noqa: F841 (DuckDB reads it by name)
    con.execute("create table together as select a1, a2, b1, b2, count(*)::int copies from seen group by all")
    con.execute("""create table named as select kind, read_no, ('0x' || replace(key::varchar, '-', '')[:16])::ubigint k1,
        ('0x' || replace(key::varchar, '-', '')[17:])::ubigint k2 from numbered where kind in ('r1', 'r2')""")
    con.execute(f"""insert into pairs select '{run}', a.read_no, b.read_no, copies from together
        join named a on a.kind = 'r1' and a.k1 = a1 and a.k2 = a2 join named b on b.kind = 'r2' and b.k1 = b1 and b.k2 = b2
        order by a.read_no, b.read_no""")


def quality_kind(levels):
    n = len(levels)
    return "none" if n == 0 else "constant" if n == 1 else "binned" if n <= 8 else "full"


def report(con, run, study, control_role, tools, stats, kind_of):
    def total(field, kinds=KINDS):
        return sum((stats[k][field] for k in kinds if k in stats), Counter())

    def quantiles(lengths):
        values = np.repeat(*np.array(sorted(lengths.items())).T) if lengths else []
        return [int(x) for x in np.percentile(values, (0, 5, 25, 50, 75, 95, 100))] if lengths else []

    c = Counter({k: x[0] for k, x in stats.items()})
    seen, once = con.execute("select count(*), count(*) filter (copies = 1) from numbered").fetchone()
    con.execute("""insert into run_reports (run, study, format, pipeline, tools, finished_at, control_role, pairs_in,
        singles_in, joined, unjoined, distinct_reads, seen_once, quality_kind, length_quantiles,
        unjoined_length_quantiles, flowcells, first_bases)
        values (?, ?, ?, ?, ?, now()::timestamp, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                [run, study, FORMAT, PIPELINE, tools, control_role, c["joined"] + c["r1"], c["single"], c["joined"], c["r1"],
                 seen, once, kind_of, quantiles(total(1, ("joined", "single"))), quantiles(total(1, ("r1", "r2"))),
                 [x for x, _ in total(4).most_common(8)], [x for x, _ in total(3).most_common(5)]])


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("run")
    p.add_argument("outdir")
    for x in ("joined", "single", "r1", "r2", "study", "tools"):
        p.add_argument("--" + x)
    p.add_argument("--control-role", default="unknown")
    p.add_argument("--jobs", type=int, default=1)
    p.add_argument("--memory")
    a = vars(p.parse_args())
    print(json.dumps(write_run(**{k.replace("-", "_"): v for k, v in a.items() if v is not None})))


if __name__ == "__main__":
    main()
