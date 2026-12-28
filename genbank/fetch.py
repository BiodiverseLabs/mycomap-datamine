"""Keep a copy of GenBank's fungal ribosomal records, with everything their records say about the specimen and the paper.

  python fetch.py records.sqlite          # the first time about 2.35 million records, two to five hours. Stop and start it as you like
  python fetch.py records.sqlite          # later: only what is new or changed since, and what was withdrawn is taken out
  python fetch.py --of genes genes.sqlite # the same for the records of LSU (28S) or SSU (18S) that don't mention ITS, about 650,000

Many ITS records hold a part of LSU or SSU too. Those are in the first copy only, so no record is in both.

Every run asks NCBI for the list of all records that fit, and compares it with the copy: a record that is not in the copy, or has another version, is
fetched. Changes that keep the version, such as a new name, are found by the date NCBI last changed a record. A record that is no longer in the list
moves to the table `gone` with the date; a list that lost more than 2% is not believed.

`record` has one row for each record: accession, version, taxid, organism, lineage, title, created, updated (as year-month-day), keywords, project,
sample, source (all that the record says about its source, as JSON), paper (title, journal, pubmed, authors as JSON), submitter, sequence.
"""
import argparse
import http.client
import json
import os
import random
import sqlite3
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "uploads"))
import genbank  # noqa: E402

SPACER = '("internal transcribed spacer 1" OR "internal transcribed spacer 2" OR "internal transcribed spacer" OR ITS1 OR ITS2 OR "ITS region")'
WANTED = f"Fungi[orgn] AND {SPACER} AND 50:20000[slen]"


def titled(*words):
    return "(" + " OR ".join(f'"{w}"[titl]' for w in words) + ")"


# By the words of the title, because the text of a record names these genes for many other reasons. Mitochondria have an SSU and an LSU of their own.
GENES = (f"Fungi[orgn] AND {titled('28S', '26S', '25S', 'large subunit ribosomal RNA', 'LSU', 'large subunit rRNA', '18S', 'small subunit ribosomal RNA', 'SSU', 'small subunit rRNA')}"
         f" AND 50:20000[slen] NOT {titled('mitochondrial', 'mitochondrion')} NOT {SPACER} NOT gbdiv pat[prop] NOT biomol mrna[prop]")
TERMS = {"its": WANTED, "genes": GENES}
BATCH, LISTED = 500, 5000
AT_ONCE = 24                     # NCBI takes over a minute for 500 older records and a few seconds for newer ones. GAP keeps us within its limit
LOSS = 0.02
COLUMNS = ("accession", "version", "taxid", "organism", "lineage", "title", "created", "updated", "keywords", "project", "sample", "source", "paper",
           "submitter", "sequence")
TABLES = f"""
    create table if not exists record ({", ".join(COLUMNS)}, primary key (accession));
    create table if not exists gone (accession primary key, version, organism, left_on) without rowid;
    create table if not exists said (name primary key, value) without rowid;
"""


genbank.GAP = 0.75                                  # so that fetch_sets.py can run beside this without asking too often
WAITS = (2, 5, 10, 20, 30, 60, 60, 120, 300, 300)


def ask(what, **said):
    """NCBI's answer. When it is asked too often it says how long to wait, mostly two seconds, and that is all we wait."""
    told = 0
    for wait in (*WAITS, None):
        while True:
            with genbank.lock:
                time.sleep(max(0, genbank.last[0] + genbank.GAP - time.time()))
                genbank.last[0] = time.time()
            try:
                with urllib.request.urlopen(genbank.SITE + what, urllib.parse.urlencode(said).encode(), timeout=180) as r:
                    return r.read().decode()
            except urllib.error.HTTPError as e:
                after = e.headers.get("Retry-After", "")
                if e.code != 429 or not after.isdigit() or told == 100:
                    break
                told += 1
                time.sleep(int(after) + random.random())
            except (http.client.HTTPException, OSError):    # an answer that stops in the middle, or NCBI is busy for longer
                break
        if wait is None:
            raise OSError(f"NCBI does not answer {what}")
        time.sleep(wait)


def listed(term, pool):
    """The accession and version of every record that fits."""
    n, kept = genbank.find(term)

    def some(start):
        for tries in range(5):
            got = ask("efetch.fcgi", **kept, retstart=start, retmax=LISTED, rettype="acc", retmode="text").splitlines()
            if len(got) >= min(LISTED, n - start):          # a record that was just taken out leaves an empty line
                return [x for x in got if x]
            time.sleep(5 * (tries + 1))
        raise OSError(f"the list is not complete from {start}")

    return {x for part in pool.map(some, range(0, n, LISTED)) for x in part}


def day(text):
    return datetime.strptime(text, "%d-%b-%Y").date().isoformat() if text else None


def read(entry):
    """One GBSeq as a row of `record`."""
    text = entry.findtext
    source = {}
    for feature in entry.iterfind("GBSeq_feature-table/GBFeature"):
        if feature.findtext("GBFeature_key") == "source":
            for q in feature.iterfind("GBFeature_quals/GBQualifier"):
                name, value = q.findtext("GBQualifier_name"), q.findtext("GBQualifier_value")
                if name not in ("organism", "mol_type"):
                    source.setdefault(name, []).append(value or "")
            break
    paper, submitter = {}, None
    for r in entry.iterfind("GBSeq_references/GBReference"):
        title, journal = r.findtext("GBReference_title") or "", r.findtext("GBReference_journal") or ""
        if title == "Direct Submission":
            submitter = submitter or journal
        elif not paper or (r.findtext("GBReference_pubmed") and "pubmed" not in paper):
            paper = {"title": title, "journal": journal, "authors": [a.text for a in r.iterfind("GBReference_authors/GBAuthor")]}
            if r.findtext("GBReference_pubmed"):
                paper["pubmed"] = r.findtext("GBReference_pubmed")
            for x in r.iterfind("GBReference_xref/GBXref"):
                if x.findtext("GBXref_dbname") == "doi":
                    paper["doi"] = x.findtext("GBXref_id")
    links = {x.findtext("GBXref_dbname"): x.findtext("GBXref_id") for x in entry.iterfind("GBSeq_xrefs/GBXref")}
    taxid = next((x[6:] for x in source.get("db_xref", ()) if x.startswith("taxon:")), None)
    version = text("GBSeq_accession-version")
    return (version.split(".")[0], version, int(taxid) if taxid else None, text("GBSeq_organism"), text("GBSeq_taxonomy"), text("GBSeq_definition"),
            day(text("GBSeq_create-date")), day(text("GBSeq_update-date")), "; ".join(k.text for k in entry.iterfind("GBSeq_keywords/GBKeyword")),
            links.get("BioProject") or text("GBSeq_project"), links.get("BioSample"), json.dumps(source, ensure_ascii=False),
            json.dumps(paper, ensure_ascii=False) if paper else None, submitter, (text("GBSeq_sequence") or "").upper())


def fetch(versions):
    """The rows of these records, without those NCBI has no answer for."""
    rows, left = [], set(versions)
    for tries in range(4):
        try:
            tree = ET.fromstring(ask("efetch.fcgi", db="nuccore", id=",".join(sorted(left)), rettype="gb", retmode="xml"))
        except ET.ParseError:
            time.sleep(5 * (tries + 1))
            continue
        part = [read(entry) for entry in tree.iterfind("GBSeq") if entry.findtext("GBSeq_sequence")]
        rows += part
        left -= {r[1] for r in part}
        if not left:
            break
    return rows, left


def update(path, term=WANTED):
    con = sqlite3.connect(path, timeout=300)        # a copy may be made of it meanwhile
    con.executescript("pragma synchronous = normal;" + TABLES)
    said = dict(con.execute("select name, value from said"))
    if said.get("term", term) != term:
        sys.exit(f"{path} is a copy of other records: {said['term']}")
    con.execute("insert or replace into said values ('term', ?)", (term,))
    con.commit()
    have = dict(con.execute("select version, accession from record"))
    today = date.today().isoformat()
    with ThreadPoolExecutor(AT_ONCE) as pool:
        now = listed(term, pool)
        if "full_on" in said and len(now) < (1 - LOSS) * len(have):
            sys.exit(f"NCBI lists {len(now):,} records and the copy has {len(have):,}. Nothing was changed.")
        changed = set()
        if "full_on" in said:                       # two days earlier, because NCBI's index runs behind its dates
            since = (date.fromisoformat(said["full_on"]) - timedelta(days=2)).strftime("%Y/%m/%d")
            changed = listed(f"{term} AND {since}:3000[mdat]", pool)
        wanted = sorted((now - have.keys()) | (changed & now))
        print(f"{len(now):,} records listed, {len(have):,} in the copy, {len(wanted):,} to fetch", flush=True)
        batches = [wanted[i:i + BATCH] for i in range(0, len(wanted), BATCH)]
        missing, began, done = set(), time.time(), 0
        for start in range(0, len(batches), 40):    # not all at once, so that a stop loses little
            for rows, left in pool.map(fetch, batches[start:start + 40]):
                con.executemany(f"insert or replace into record values ({', '.join('?' * len(COLUMNS))})", rows)
                missing |= left
                done += len(rows)
            con.commit()
            print(f"{done:,} fetched in {(time.time() - began) / 60:.0f} minutes", flush=True)
    kept = {v.split(".")[0] for v in now}
    gone = [(a, v) for v, a in have.items() if a not in kept]
    con.executemany("insert or replace into gone select accession, version, organism, ? from record where accession = ?", [(today, a) for a, _ in gone])
    con.executemany("delete from record where accession = ?", [(a,) for a, _ in gone])
    con.execute("delete from gone where accession in (select accession from record)")
    if len(missing) > 0.001 * len(now):
        con.commit()
        sys.exit(f"{len(missing):,} records did not come. Run this again.")
    con.execute("insert or replace into said values ('full_on', ?)", (today,))
    con.commit()
    print(f"{con.execute('select count(*) from record').fetchone()[0]:,} records in the copy, {len(gone):,} withdrawn, {len(missing):,} did not come", *sorted(missing)[:20])


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("copy")
    p.add_argument("--of", choices=TERMS, default="its")
    a = p.parse_args()
    update(a.copy, TERMS[a.of])
