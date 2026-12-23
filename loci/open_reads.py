"""Open the first reads of chosen runs and say which locus they are, and whether they are fungal.

    python open_reads.py out/to_open.csv calls.csv --references loci.fa --fastq-dump PATH --vsearch PATH [--jobs 40]

Reads come straight from NCBI's public bucket, about 1 MB a run. Up to 16 reads of a run are placed by vsearch's SINTAX
against the references from references.py. Runs already in CALLS are skipped, so a stopped job resumes.
"""
import argparse
import csv
import json
import re
import subprocess
import sys
import tempfile
from collections import Counter, defaultdict
from functools import partial
from multiprocessing import Pool
from pathlib import Path

import rules

sys.path.append(str(Path(__file__).parents[1] / "catalog"))
import screen  # noqa: E402

FIELDS = ["run", "status", "spots", "median_len", "fungal_its", "hits"]
READS, LENGTH = 16, 500
SURE_LOCUS, SURE_KIND = .8, .7
# SINTAX names can't hold spaces or commas
NAMES = {x.replace(" ", "_").replace(",", ""): x for x in rules.LOCI}
LINE = re.compile(r"d:(.*?)\(([\d.]+)\),p:(.*?)\(([\d.]+)\)")


def fetch(run, tool):
    try:
        return run, screen.dump(tool, screen.URL.format(run), 100, 60)
    except (subprocess.TimeoutExpired, OSError):
        return run, None


def place(lines):
    """SINTAX output -> {run: Counter of locus:kind}. The kind is ? where fungi and others are too alike."""
    hits = defaultdict(Counter)
    for line in lines:
        name, _, rest = line.partition("\t")
        m = LINE.match(rest)
        if m and float(m[2]) >= SURE_LOCUS:
            hits[name.rsplit("_", 1)[0]][f"{NAMES.get(m[1], m[1])}:{m[3] if float(m[4]) >= SURE_KIND else '?'}"] += 1
    return hits


def classify(batch, vsearch, references):
    """batch: [(run, spots or None)]. One row per run."""
    with tempfile.TemporaryDirectory() as tmp:
        q, o = Path(tmp) / "q.fa", Path(tmp) / "o.tsv"
        rows, used = {}, {}
        with q.open("w") as f:
            for run, spots in batch:
                spots = [s for s in ([r for r in s[:2] if len(r) >= 50] for s in spots or []) if s]
                if len(spots) < 5:
                    rows[run] = dict(run=run, status="too few reads" if spots else "no reads", spots=len(spots))
                    continue
                c = screen.call_reads(spots)
                rows[run] = dict(run=run, status="ok", spots=len(spots), median_len=c["median_len"], fungal_its=c["fungal"])
                used[run] = min(len(spots), READS)
                for i, s in enumerate(spots[:READS]):
                    f.write(f">{run}_{i}\n{re.sub('[^ACGTN]', 'N', max(s, key=len)[:LENGTH])}\n")
        if used:
            subprocess.run([vsearch, "--sintax", q, "--db", references, "--tabbedout", o, "--strand", "both", "--randseed", "1", "--quiet"], check=True)
            hits = place(o.open())
            for run, n in used.items():
                rows[run]["hits"] = json.dumps({k: round(v / n, 2) for k, v in hits[run].most_common(6)})
        return list(rows.values())


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("runs", type=Path)
    p.add_argument("calls", type=Path)
    p.add_argument("--references", required=True)
    p.add_argument("--fastq-dump", default="fastq-dump")
    p.add_argument("--vsearch", default="vsearch")
    p.add_argument("--jobs", type=int, default=40)
    a = p.parse_args()
    done = {r["run"] for r in csv.DictReader(a.calls.open())} if a.calls.exists() else set()
    todo = [r["run"] for r in csv.DictReader(a.runs.open()) if r["run"] not in done]
    with a.calls.open("a", newline="") as fh, Pool(a.jobs) as pool:
        w = csv.DictWriter(fh, FIELDS, lineterminator="\n")
        if not done:
            w.writeheader()
        batch = []
        for n, got in enumerate(pool.imap_unordered(partial(fetch, tool=a.fastq_dump), todo), 1):
            batch.append(got)
            if len(batch) == 500 or n == len(todo):
                w.writerows(classify(batch, a.vsearch, a.references))
                fh.flush()
                batch = []


if __name__ == "__main__":
    main()
