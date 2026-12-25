"""Fetch the ITS records of plants, animals and other organisms that are not fungi from GenBank, with what is needed to name a match.

  python genbank.py DIR            # about 770,000 records, about an hour. Run again to go on after a stop

DIR gets, for each group:

    GROUP.tsv.gz     accession, taxid, organism, title, sequence
    GROUP.marks.tsv  accession, mark: "type" (sequence from type material) or "voucher" (the record names a specimen)

and taxa.tsv: taxid, name, rank, and its named ranks as rank=name|rank=name, from NCBI's taxonomy.
"""
import argparse
import csv
import gzip
import json
import os
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from threading import Lock

SITE = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/"
GROUPS = ("Rhizaria", "Amoebozoa", "Rhodophyta", "Alveolata", "Stramenopiles", "Metazoa", "Viridiplantae")
WANTED = '{}[orgn] AND "internal transcribed spacer 2" AND 200:3000[slen]'
MARKS = {"type": " AND sequence_from_type[filter]", "voucher": ' AND "src specimen voucher"[prop]'}
BATCH, GAP = 500, 0.36          # NCBI allows three requests a second
RANKS = ("superkingdom", "domain", "kingdom", "phylum", "class", "order", "family", "genus", "species")
lock, last = Lock(), [0.0]


def ask(what, **said):
    for wait in (2, 5, 15, 30, 60, None):
        with lock:
            time.sleep(max(0, last[0] + GAP - time.time()))
            last[0] = time.time()
        try:
            with urllib.request.urlopen(SITE + what, urllib.parse.urlencode(said).encode(), timeout=180) as r:
                return r.read().decode()
        except OSError:
            if wait is None:
                raise
            time.sleep(wait)


def find(term):
    """How many records there are, and where NCBI keeps the list."""
    r = json.loads(ask("esearch.fcgi", db="nuccore", term=term, retmode="json", retmax=0, usehistory="y"), strict=False)["esearchresult"]
    return int(r["count"]), {"db": "nuccore", "WebEnv": r["webenv"], "query_key": r["querykey"]}


def records(kept, start):
    for tries in range(4):
        try:
            tree = ET.fromstring(ask("efetch.fcgi", **kept, retstart=start, retmax=BATCH, rettype="fasta", retmode="xml"))
        except ET.ParseError:                       # NCBI sometimes stops in the middle of an answer
            time.sleep(5 * (tries + 1))
            continue
        return [[(r.findtext(f"TSeq_{x}") or "").replace("\t", " ") for x in ("accver", "taxid", "orgname", "defline", "sequence")] for r in tree]
    raise OSError(f"no complete answer for the records from {start}")


def fetch(group, folder, pool):
    out = f"{folder}/{group}.tsv.gz"
    if not os.path.exists(out):
        n, kept = find(WANTED.format(group))
        got = 0
        with gzip.open(out + ".part", "wt") as f:
            for part in pool.map(lambda i: records(kept, i), range(0, n, BATCH)):
                f.writelines("\t".join(r) + "\n" for r in part)
                got += len(part)
        if got < 0.99 * n:
            raise OSError(f"{group}: {got} of {n} records came")
        os.rename(out + ".part", out)
        print(group, got, "of", n, flush=True)
    marks = f"{folder}/{group}.marks.tsv"
    if not os.path.exists(marks):
        with open(marks + ".part", "w") as f:
            for mark, more in MARKS.items():
                n, kept = find(WANTED.format(group) + more)
                for part in pool.map(lambda i: ask("efetch.fcgi", **kept, retstart=i, retmax=5000, rettype="acc", retmode="text"), range(0, n, 5000)):
                    f.writelines(f"{x}\t{mark}\n" for x in part.split())
        os.rename(marks + ".part", marks)


def taxa(folder, pool):
    ids = set()
    for group in GROUPS:
        with gzip.open(f"{folder}/{group}.tsv.gz", "rt") as f:
            ids |= {line.split("\t", 2)[1] for line in f}
    ids = sorted(ids - {""}, key=int)

    def some(i):
        rows = []
        for t in ET.fromstring(ask("efetch.fcgi", db="taxonomy", id=",".join(ids[i:i + 300]), retmode="xml")):
            line = {x.findtext("Rank"): x.findtext("ScientificName") for x in t.iterfind("LineageEx/Taxon")}
            line[t.findtext("Rank")] = t.findtext("ScientificName")
            ranks = "|".join(f"{r}={line[r]}" for r in RANKS if r in line)
            names = [t.findtext("TaxId"), *(x.text for x in t.iterfind("AkaTaxIds/TaxId"))]
            rows += [(n, t.findtext("ScientificName"), t.findtext("Rank"), ranks) for n in names]
        return rows

    with open(f"{folder}/taxa.tsv", "w", newline="") as f:
        for rows in pool.map(some, range(0, len(ids), 300)):
            csv.writer(f, delimiter="\t").writerows(rows)


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("folder")
    folder = p.parse_args().folder
    os.makedirs(folder, exist_ok=True)
    with ThreadPoolExecutor(6) as pool:
        for group in GROUPS:
            fetch(group, folder, pool)
        taxa(folder, pool)


if __name__ == "__main__":
    main()
