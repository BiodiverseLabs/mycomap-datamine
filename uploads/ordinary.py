"""Make the naming references of ordinary GenBank records of fungi: those that are neither types nor in UNITE. They vote in names.py.

  python ordinary.py GENBANK REFERENCES VOUCHERS ITS_SEARCH NEAR [--taxonomy LIST]

GENBANK     a folder with genbank.sqlite, genbank.ITS1.seg and genbank.ITS2.seg, made by ../site/edition/from_genbank.py
REFERENCES  the folder with the other references of fungi. N.ITS1.seg, N.ITS1.names.tsv and the same for ITS2 are written there
VOUCHERS    voucher_sequences.parquet, as for voucher_references.py
LIST        MycoMap.org's list of names, to know which names are one species. taxonomy.json of REFERENCES if not given

names.tsv has a row for each sequence and name: number in the segment, name, genus, how many records, and one of them.

Many records in GenBank have a wrong name, so not all of them vote:
- a record of something nobody saw, one that GenBank marks as unverified, and one without the name of a species
- a clone without a specimen or culture, and an OTU: a program or a comparison with other records gave the name
- a record of a specimen that votes already as MycoMap's, and one that is a GenBank type or in UNITE
- GenBank's own copy of a type record (NR_ and a number) where its name has another record: the original votes already
- a record that contradicts all others of its name: more than APART percent from every whole reference that has the name. One that is the only
  record of its name can't be checked in this way; names.py marks the names that rest on one record.
"""
import argparse
import csv
import gzip
import json
import os
import re
import sqlite3
import subprocess
import sys
import tempfile
from collections import Counter, defaultdict

import duckdb

sys.path[:0] = [os.path.dirname(os.path.abspath(__file__))]  # python -I leaves it out
import names  # noqa: E402
from voucher_references import validated  # noqa: E402

APART = 3
OTU = re.compile(r"\b[A-Za-z_.]*(OTU|ASV|MOTU)[_ .-]?\d*", re.I)
NO_NAME = re.compile(r"\b(fungus|fungi|endophyte|associated|isolate|yeast|mycorrhizal?|symbiont|basidiomycete|ascomycete)\b", re.I)
COPY = "NR_"
KEPT = "votes"


def table(path):
    with open(path, encoding="utf-8") as f:
        yield from csv.reader(f, delimiter="\t", quoting=csv.QUOTE_NONE)


def written(name):
    return name.rstrip(" ,")


def judged(record, current, of_mycomap, elsewhere):
    """KEPT, or why a record doesn't vote. current: {older name: MycoMap.org's}. of_mycomap: MycoMap numbers that vote. elsewhere: accessions that do."""
    name = written(record["name"])
    if record["kind"] == "environmental":
        return "environmental"
    if record.get("flags"):
        return "GenBank marks it as unverified"
    if not names.is_species(current.get(name.lower(), name)) or NO_NAME.search(name):
        return "no species name"
    seen = record.get("voucher") or record.get("strain") or record.get("culture") or "type" in record
    if record.get("clone") and not seen or OTU.search(" ".join(str(record.get(k) or "") for k in ("clone", "isolate", "strain", "voucher"))):
        return "a clone or an OTU, named by comparison"
    if record.get("mycomap") in of_mycomap:
        return "of a validated MycoMap specimen"
    return "in UNITE or a GenBank type" if record["id"] in elsewhere else KEPT


def contradicts(name, whole, near):
    """Whether other references have the name with a whole region (whole: names), and none of them is close (near: names of those that are)."""
    return name in whole and name not in near


def without_copies(kept, others, now):
    """Leaves out GenBank's own copies of type records, except of a name that has no other record. kept: {bases: {name: accessions}}. others: names that the types and
    UNITE have. Returns how many were left out."""
    have, out = set(others), 0
    have |= {now(name) for of in kept.values() for name, ids in of.items() if any(not i.startswith(COPY) for i in ids)}
    for s, of in list(kept.items()):
        for name, ids in list(of.items()):
            copies = {i for i in ids if i.startswith(COPY)}
            if copies and now(name) in have:
                out += len(copies)
                of[name] = ids - copies
                if not of[name]:
                    del of[name]
        if not of:
            del kept[s]
    return out


def whole_sequences(its_search, segment):
    """{number: bases} of the sequences cut at both ends."""
    with subprocess.Popen([its_search, "list", segment], stdout=subprocess.PIPE, text=True) as p:
        rows = (line.rstrip("\n").split("\t") for line in p.stdout)
        out = {int(number): bases for number, ends, bases in rows if ends == "0"}
    if p.returncode:
        raise SystemExit(f"{segment} can't be read")
    return out


def others(references, source, region, now):
    """{number: {names}} of a source that votes already."""
    out = defaultdict(set)
    if source == "M":
        rows = duckdb.execute(f"select number, name from '{references}/M.{region}.names.parquet'").fetchall()
    else:
        rows = (r[:2] for r in table(f"{references}/{source}.{region}.names.tsv"))
    for number, name in rows:
        out[int(number)].add(now(name))
    return out


def close_names(a, region, bases, now):
    """(names that have a whole reference, {bases: names of the references within APART percent})."""
    whole, near = set(), defaultdict(set)
    with tempfile.TemporaryFile("w+") as asked:
        asked.writelines(f"{k}\t{s}\n" for k, s in enumerate(bases))
        for source in "TUM":
            called, segment = others(a.references, source, region, now), f"{a.references}/{source}.{region}.seg"
            for number in whole_sequences(a.its_search, segment):
                whole |= called.get(number, set())
            asked.seek(0)
            with subprocess.Popen([a.near, segment, str(APART), "8", "1000"], stdin=asked, stdout=subprocess.PIPE, text=True) as p:
                for line in p.stdout:
                    k, number, _ = line.split("\t", 2)
                    near[bases[int(k)]] |= called.get(int(number), set())
            if p.returncode:
                raise SystemExit(f"near failed on {segment}")
    return whole, near


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    for x in ("genbank", "references", "vouchers", "its_search", "near"):
        p.add_argument(x)
    p.add_argument("--taxonomy")
    a = p.parse_args()
    current = names.taxonomy(a.taxonomy or f"{a.references}/taxonomy.json")[1]

    def now(name):
        return names.same(current.get(written(name).lower(), written(name)))

    with gzip.open(f"{a.references}/u.tsv.gz", "rt", encoding="utf-8") as f:
        elsewhere = {r[0].split(".")[0] for r in csv.reader(f, delimiter="\t", quoting=csv.QUOTE_NONE)}
    for region in ("ITS1", "ITS2"):
        elsewhere |= {r[4].split(".")[0] for r in table(f"{a.references}/T.{region}.names.tsv")}
    con = duckdb.connect()
    of_mycomap = {r[0] for r in con.execute(f"select mm_id from '{a.vouchers}/voucher_sequences.parquet' v where {validated(con, a.vouchers)}").fetchall()}
    db = sqlite3.connect(f"file:{a.genbank}/genbank.sqlite?mode=ro", uri=True)
    counts, votes = Counter(), {}
    for number, facts in db.execute("select number, facts from record"):
        record = json.loads(facts)
        why = judged(record, current, of_mycomap, elsewhere)
        counts[why] += 1
        if why == KEPT:
            votes[number] = record["id"], written(record["name"])
    print(*(f"{n:>9,} {why}" for why, n in counts.most_common()), sep="\n", flush=True)
    for k, region in ((1, "ITS1"), (2, "ITS2")):
        bases = whole_sequences(a.its_search, f"{a.genbank}/genbank.{region}.seg")
        records = defaultdict(lambda: defaultdict(set))       # bases: {name: accessions}
        for number, record in db.execute("select number, record from link where region = ?", (k,)):
            if record in votes and number in bases:
                accession, name = votes[record]
                records[bases[number]][name].add(accession)
        whole, near = close_names(a, region, sorted(records), now)
        kept, out = {}, 0
        for s, of in records.items():
            good = {name: ids for name, ids in of.items() if not contradicts(now(name), whole, near[s])}
            out += sum(len(ids) for name, ids in of.items() if name not in good)
            if good:
                kept[s] = good
        copies = without_copies(kept, {name for source in "TU" for of in others(a.references, source, region, now).values() for name in of}, now)
        order = sorted(kept)
        done = subprocess.run([a.its_search, "build", f"{a.references}/N.{region}.seg"], input="".join(f"{i}\t0\t{s}\n" for i, s in enumerate(order)), capture_output=True, text=True, check=True).stdout
        with open(f"{a.references}/N.{region}.names.tsv", "w", encoding="utf-8") as f:
            for i, number in (x.split("\t") for x in done.splitlines()):
                for name, ids in sorted(kept[order[int(i)]].items()):
                    f.write(f"{number}\t{name}\t{name.split()[0]}\t{len(ids)}\t{min(ids)}\n")
        print(region, f"{sum(len(ids) for of in kept.values() for ids in of.values()):,} records vote, {len(kept):,} sequences; {out:,} contradict all others of their name, {copies:,} are copies of type records", flush=True)


if __name__ == "__main__":
    main()
