"""Mark linked sequences that may not be fungi: they are closer to the DNA of plants, algae, animals or other organisms.

  python nonfungi.py reference REF               # once: ITS records of other organisms from GenBank, a few minutes
  python nonfungi.py mark WORK REF ITS1          # after links.py; the same for ITS2

The naming reference holds only fungi, so plant DNA can be given a fungal name. That is why every linked sequence is checked, named or not.
Both references hold misnamed records, so both are cleaned. Records of other organisms that match a fungal specimen or type at 85% are really
fungi, and are left out of REF/nonfungi.fa. `mark` passes over the records in REF/ITS1.fa (lifestyles.py) that match what is left at 85%.
A sequence is marked when its best match to another organism is at 70% identity or more, and more than 2 points above its best match to a fungus.
WORK/ITS1/nonfungi.parquet gets k, other_group, other_identity and fungal_identity, for the marked ones. Sequences without a link are not checked.
"""
import json
import os
import random
import subprocess
import sys
import time
import urllib.parse
import urllib.request

import duckdb
import pandas as pd

from classes import KINDS, REGIONS

SITE = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/"
RECORDS = {"Viridiplantae": 20000, "Chlorophyta": 3000, "Metazoa": 5000, "Stramenopiles": 3000, "Alveolata": 3000, "Rhizaria": 2000, "Amoebozoa": 1000, "Rhodophyta": 1000}
YEARS = ("1990:2004", "2005:2009", "2010:2012", "2013:2015", "2016:2018", "2019:2021", "2022:2100")  # NCBI lists at most 9,999 records for one question
WAIT = 0.4  # seconds between requests: NCBI allows three a second
LEAST_IDENTITY, MARGIN = 70, 2


def ask(what, **said):
    for wait in (2, 5, 15, 30, None):
        time.sleep(WAIT)
        try:
            with urllib.request.urlopen(SITE + what, urllib.parse.urlencode({"db": "nuccore", **said}).encode(), timeout=90) as r:
                return r.read().decode()
        except OSError:
            if wait is None:
                raise
            time.sleep(wait)


def fetch(out):
    rng = random.Random(1)
    with open(out, "w") as f:
        for group, most in RECORDS.items():
            ids = set()
            for years in YEARS:
                term = f'{group}[orgn] AND "internal transcribed spacer 2"[titl] AND 350:1500[slen] AND {years}[pdat]'
                ids |= set(json.loads(ask("esearch.fcgi", term=term, retmode="json", retmax=9999), strict=False)["esearchresult"].get("idlist", []))
            ids = sorted(ids)
            rng.shuffle(ids)
            n = 0
            for i in range(0, min(most, len(ids)), 400):
                for record in ask("efetch.fcgi", id=",".join(ids[i:min(i + 400, most)]), rettype="fasta", retmode="text").split(">")[1:]:
                    head, _, bases = record.partition("\n")
                    f.write(f">{head.split()[0]}|{group}\n{bases.replace(chr(10), '').upper()}\n")
                    n += 1
            print(group, n, flush=True)


def vsearch(*said):
    subprocess.run(["vsearch", "--usearch_global", *said, "--quiet"], check=True)


def matches(queries, database, out, *more, strand="plus"):
    """Every match as a table of query, target and identity."""
    subprocess.run(["vsearch", "--usearch_global", queries, "--db", database, "--iddef", "2", "--maxrejects", "64", "--strand", strand, *more,
                    "--userfields", "query+target+id", "--userout", out, "--quiet"], check=True)
    found = pd.read_csv(out, sep="\t", names=["query", "target", "identity"], dtype={"query": str, "target": str})
    os.remove(out)
    return found


def pick(source, names, out, keep):
    """Copies the records with these names, or all but them. Gives how many were copied."""
    n = 0
    with open(source) as f, open(out, "w") as g:
        for record in f.read().split(">")[1:]:
            if (record.split("\n")[0] in names) == keep:
                g.write(f">{record}")
                n += 1
    return n


def reference(ref):
    everything = f"{ref}/nonfungi_all.fa"
    if not os.path.exists(everything):
        fetch(f"{everything}.part")
        os.rename(f"{everything}.part", everything)
    fungi = set()
    for region in REGIONS:
        fungi |= set(matches(everything, f"{ref}/{region}_specimens.fa", f"{ref}/out.tsv", "--id", "0.85", "--target_cov", "0.9", "--maxaccepts", "1", strand="both")["query"])
    print("really fungi, left out:", len(fungi), "kept:", pick(everything, fungi, f"{ref}/nonfungi.fa", keep=False))


def best(found):
    return found.sort_values("identity", ascending=False, kind="stable").drop_duplicates("query").set_index("query")


def mark(work, ref, region):
    folder, con = f"{work}/{region}", duckdb.connect()
    linked = " union ".join(f"select k from read_parquet('{folder}/links_{kind}.parquet') where link > 0" for kind in KINDS)
    queries, out = f"{folder}/linked.fa", f"{folder}/linked.tsv"
    with open(queries, "w") as f:
        f.writelines(f">{k}\n{s}\n" for k, s in con.execute(f"select k, sequence from read_parquet('{folder}/sequences.parquet') semi join ({linked}) using (k) order by k").fetchall())
    near = ("--id", "0.65", "--query_cov", "0.7", "--maxaccepts", "5")
    other = best(matches(queries, f"{ref}/nonfungi.fa", out, *near))
    fungi = matches(queries, f"{ref}/{region}.fa", out, *near)
    pick(f"{ref}/{region}.fa", set(fungi.target), queries, keep=True)
    misnamed = set(matches(queries, f"{ref}/nonfungi.fa", out, "--id", "0.85", "--query_cov", "0.9", "--maxaccepts", "1", strand="both")["query"])
    os.remove(queries)
    m = other.join(best(fungi[~fungi.target.isin(misnamed)]).identity.rename("fungal_identity")).rename(columns={"identity": "other_identity"})
    m = m[(m.other_identity >= LEAST_IDENTITY) & (m.other_identity > m.fungal_identity.fillna(0) + MARGIN)].reset_index()
    m["k"], m["other_group"] = m["query"].astype("int32"), m.target.str.rsplit("|", n=1).str[1]
    con.register("m", m[["k", "other_group", "other_identity", "fungal_identity"]])
    con.execute(f"copy (select * from m order by k) to '{folder}/nonfungi.parquet' (format parquet)")
    print(region, "may not be fungi:", len(m), m.other_group.value_counts().to_dict(), "misnamed fungal records passed over:", len(misnamed))


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "reference":
        reference(sys.argv[2])
    elif len(sys.argv) == 5 and sys.argv[1] == "mark" and sys.argv[4] in REGIONS:
        mark(*sys.argv[2:])
    else:
        sys.exit(__doc__)
