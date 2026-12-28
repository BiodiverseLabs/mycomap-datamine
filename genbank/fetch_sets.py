"""Fetch the sequences of GenBank's bulk amplicon sets, called Targeted Locus Studies: those of ITS, and those of fungal 18S and 28S.

  python fetch_sets.py DIR          # about 170 sets with 9 million sequences, several hours. Run again to go on after a stop
  python fetch_sets.py DIR --again  # later: looks for new, changed and withdrawn sets first

A search of GenBank finds a set's one main record but not the sequences in it, so records.sqlite from fetch.py lacks them. DIR gets sets.json, what
each main record says (accession, sequences, organism, project, sample, source, paper, submitter), and SET.tsv.gz for each: accession and bases. The
names of the sequences are not kept: they are the submitter's own labels. A set is a list of different sequences that a study reports, mostly after
its own cleaning and grouping. It gives no reads or samples for them.
"""
import argparse
import gzip
import json
import os
import re
import sys
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor

from fetch import ask, genbank, read

SETS = '"tls master"[prop]'
OF_ITS = re.compile(r"internal transcribed spacer|intergenic spacer|\bITS[12]?\b", re.I)
OF_GENES = re.compile(r"\b(?:18|2[568])S\b|(?:small|large) subunit ribosomal|\b[SL]SU\b", re.I)  # many sets of 18S are of all eukaryotes, and are left out
BATCH, AT_ONCE = 500, 6


def sets(pool):
    n, kept = genbank.find(SETS)
    found = {}
    for part in pool.map(lambda i: ask("efetch.fcgi", **kept, retstart=i, retmax=200, rettype="gb", retmode="xml"), range(0, n, 200)):
        for entry in ET.fromstring(part).iterfind("GBSeq"):
            row = dict(zip(("accession", "version", "taxid", "organism", "lineage", "title", "created", "updated", "keywords", "project", "sample", "source", "paper", "submitter"), read(entry)))
            of = "its" if OF_ITS.search(row["title"]) else "genes" if OF_GENES.search(row["title"]) and "Fungi" in row["lineage"].split("; ") else None
            if of:
                ranges = [(i.findtext("GBAltSeqItem_first-accn"), i.findtext("GBAltSeqItem_last-accn")) for i in entry.iter("GBAltSeqItem")]
                found[row["accession"]] = row | {"of": of, "source": json.loads(row["source"]), "paper": json.loads(row["paper"] or "null"),
                                                 "sequences": int(entry.findtext("GBSeq_length")), "ranges": ranges}
    return found


def names(ranges):
    for first, last in ranges:
        stem = re.match(r"[A-Z]+\d\d", first)[0]
        yield from (f"{stem}{i:0{len(first) - len(stem)}}" for i in range(int(first[len(stem):]), int(last[len(stem):]) + 1))


def some(ids):
    left, got = set(ids), {}
    for tries in range(4):
        for piece in ask("efetch.fcgi", db="nuccore", id=",".join(sorted(left)), rettype="fasta", retmode="text").split(">")[1:]:
            name, _, bases = piece.partition("\n")
            got[name.split(".")[0]] = "".join(bases.split()).upper()
        left -= got.keys()
        if not left:
            break
    return got


def main(folder, again=False):
    os.makedirs(folder, exist_ok=True)
    with ThreadPoolExecutor(AT_ONCE) as pool:
        if again or not os.path.exists(f"{folder}/sets.json"):
            found, before = sets(pool), {}
            if os.path.exists(f"{folder}/sets.json"):
                with open(f"{folder}/sets.json") as f:
                    before = json.load(f)
            if len(found) < 0.9 * len(before):
                sys.exit(f"NCBI lists {len(found)} sets and there were {len(before)}. Nothing was changed.")
            for name, s in before.items():      # one that was withdrawn, or has a new version
                if s["version"] != found.get(name, {}).get("version") and os.path.exists(f"{folder}/{name}.tsv.gz"):
                    os.remove(f"{folder}/{name}.tsv.gz")
            with open(f"{folder}/sets.json.part", "w") as f:
                json.dump(found, f, ensure_ascii=False, indent=1)
            os.rename(f"{folder}/sets.json.part", f"{folder}/sets.json")
        with open(f"{folder}/sets.json") as f:
            found = json.load(f)
        for name, s in sorted(found.items(), key=lambda x: x[1]["sequences"]):
            out = f"{folder}/{name}.tsv.gz"
            if os.path.exists(out):
                continue
            ids, came = list(names(s["ranges"])), 0
            with gzip.open(out + ".part", "wt") as f:
                for got in pool.map(some, (ids[i:i + BATCH] for i in range(0, len(ids), BATCH))):
                    f.writelines(f"{k}\t{v}\n" for k, v in sorted(got.items()))
                    came += len(got)
            if came < 0.99 * s["sequences"]:
                print(f"{name}: only {came:,} of {s['sequences']:,} came, left out", flush=True)
                continue
            os.rename(out + ".part", out)
            print(f"{name}: {came:,} of {s['sequences']:,}", flush=True)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("folder")
    p.add_argument("--again", action="store_true")
    a = p.parse_args()
    main(a.folder, a.again)
