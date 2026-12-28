"""Make the naming references of plants, animals, algae and other non-fungi from what genbank.py fetched.

  python references.py GENBANK_DIR ITS_SEARCH OUT --flanks ../sequences/flanks-2026-12-26.tsv

OUT gets P.ITS1.seg and P.ITS2.seg (for the programs in ../search), and P.ITS1.names.parquet and P.ITS2.names.parquet with a row for each record:
number in the segment, accession, mark (type, voucher or nothing), name, whether it names a species, and its genus, family, order, class, phylum and kingdom,
and the bases.
E.ITS1.seg and so on hold the environmental records in the same way: DNA from soil or water that nobody saw the organism of. What they are called is a
guess from other records, and some of these "animals" and "plants" are fungi. names.py says what they may decide.
Records that GenBank itself marks as filed under a doubtful organism are left out, and so is one submission (WRONG).
Only pieces cut at both ends are used, so an identity always covers the whole ITS1 or ITS2.
"""
import argparse
import csv
import glob
import gzip
import os
import re
import subprocess
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import duckdb
import pandas as pd

sys.path.insert(0, str(Path(__file__).parent.parent / "sequences"))
import boundaries  # noqa: E402
from common import reverse_complement  # noqa: E402

RANKS = ("genus", "family", "order", "class", "phylum", "kingdom")
UNNAMED = re.compile(r"\b(sp|cf|aff|nr|gen|uncultured|unidentified|unclassified|environmental|hybrid|mixed|metagenome)\b|[\d']| x ", re.I)
ENVIRONMENTAL = re.compile(r"\b(uncultured|unidentified|environmental sample|metagenome)\b", re.I)
DOUBTFUL = "UNVERIFIED_ORG"
# Short reads from soil (van Agtmaal 2017, MF481000 to MF488999) that a program named. Many of its killifish, flies, plants and algae are fungi.
WRONG = re.compile(r"MF48[1-8]\d{3}\.\d+\t.*\bisolate soil \d+\b")
SHORTEST, LONGEST = 60, 1500


def species_of(organism, ranks):
    """The species, or nothing when the record is named only to genus, as provisional or as a cross."""
    name = ranks.get("species", "")
    words = name.split()
    return " ".join(words[:2]) if len(words) >= 2 and words[0][:1].isupper() and not UNNAMED.search(name[1:]) else ""


def usable(accession, title):
    return not title.startswith(DOUBTFUL) and not WRONG.match(f"{accession}\t{title}")


def cut(task):
    path, start, step, flanks = task
    flanks, out = boundaries.load(flanks), []
    with gzip.open(path, "rt") as f:
        for i, line in enumerate(f):
            if i % step != start:
                continue
            accession, taxid, organism, title, s = line.rstrip("\n").split("\t")
            if not usable(accession, title):
                continue
            source = "E" if ENVIRONMENTAL.search(organism) or ENVIRONMENTAL.search(title) else "P"
            p = boundaries.place(s, flanks)
            if not p.cuts:
                continue
            s = reverse_complement(s) if p.reversed else s
            for name, i0, j0, left, right in boundaries.regions(s, p.cuts, flanks):
                if name != "ITS" and left == right == "closed" and SHORTEST <= j0 - i0 <= LONGEST:
                    out.append((source, name, accession, taxid, organism, s[i0:j0]))
    return out


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    for x in ("genbank", "its_search", "out"):
        p.add_argument(x)
    p.add_argument("--flanks", required=True)
    a = p.parse_args()
    os.makedirs(a.out, exist_ok=True)
    taxa, marks = {}, {}
    with open(f"{a.genbank}/taxa.tsv") as f:
        for taxid, _, _, line in csv.reader(f, delimiter="\t", quoting=csv.QUOTE_NONE):
            taxa[taxid] = dict(x.split("=", 1) for x in line.split("|") if "=" in x)
    for path in glob.glob(f"{a.genbank}/*.marks.tsv"):
        with open(path) as f:
            for accession, mark in csv.reader(f, delimiter="\t"):
                if marks.get(accession) != "type":
                    marks[accession] = mark
    jobs = os.cpu_count()
    tasks = [(path, i, 4 * jobs, a.flanks) for path in sorted(glob.glob(f"{a.genbank}/*.tsv.gz")) for i in range(4 * jobs)]
    with ProcessPoolExecutor(jobs) as ex:
        rows = [r for part in ex.map(cut, tasks) for r in part]
    for source, region in ((s, r) for s in "PE" for r in ("ITS1", "ITS2")):
        mine = sorted({r[2]: r[2:] for r in rows if r[:2] == (source, region) and set(r[5]) <= set("ACGTRYSWKMBDHVN")}.values(), key=lambda r: r[0])
        text = "".join(f"{accession}\t0\t{bases}\n" for accession, _, _, bases in mine)
        done = subprocess.run([a.its_search, "build", f"{a.out}/{source}.{region}.seg"], input=text, capture_output=True, text=True, check=True).stdout
        number = dict(x.split("\t") for x in done.splitlines())
        table = []
        for accession, taxid, organism, bases in mine:
            ranks = taxa.get(taxid, {})
            species = species_of(organism, ranks)
            table.append((int(number[accession]), accession, marks.get(accession, ""), species or organism, bool(species), *(ranks.get(x, "") for x in RANKS), bases))
        names = pd.DataFrame(table, columns=["number", "accession", "mark", "name", "named", *RANKS, "sequence"])  # noqa: F841
        duckdb.execute(f"copy (select * from names order by number, accession) to '{a.out}/{source}.{region}.names.parquet' (format parquet)")
        print(source, region, len(mine), "records,", names["number"].nunique(), "sequences,", names[names["named"]]["name"].nunique(), "species", flush=True)


if __name__ == "__main__":
    main()
