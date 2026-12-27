"""GenBank as a source of its own: every fungal ITS record, beside the public samples and MycoMap's specimens.

    python from_genbank.py records RECORDS VOUCHERS OUT [--listed LISTED]
    python from_genbank.py sets SETS OUT [--listed LISTED]

RECORDS is records.sqlite from ../../genbank/fetch.py, SETS the folder of ../../genbank/fetch_sets.py and VOUCHERS an edition's folder vouchers/. LISTED is
the folder with every sequence of the public samples, those read once included, from ../../uploads/listed.py: with it, the counts say how many sequences
no public sample has. OUT gets, for the records, and for the sets under genbank-sets:

    genbank.sqlite     sequence, record and link, as in specimens.sqlite, and `about`: the counts that the pages show, as JSON
    genbank.ITS1.seg   the search file of each region

A record counts as one record, never as a sample, a study or reads. Its name is what its submitter wrote: it names no sequence and changes no name.
`kind` says what the record is of: a specimen (it names a voucher), a culture (a strain or a culture collection), environmental (DNA from soil, roots or
another mix, as "uncultured fungus"), or unsaid. Where a record is of a specimen that MycoMap has, by accession or by an iNaturalist or Mushroom
Observer number, `specimen` is that specimen's key, so that both count once. MO is also the herbarium of the Missouri Botanical Garden, so a Mushroom
Observer number counts only if the genus is the same too.
A record that is cut inside ITS1 or ITS2 has a partial one there (open_ends), which makes no link.

A set (Targeted Locus Study) is a list of the different sequences that one study reports, without samples or reads. It has one record here for all of them.
"""
import argparse
import gzip
import json
import os
import re
import shutil
import sqlite3
import sys

import duckdb

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)  # python -I leaves it out
import build  # noqa: E402
from specimens import specimens  # noqa: E402

prepare_vouchers = build.prepare_vouchers
SCHEMA = """
create table sequence (id blob, region int, number int, open_ends int, primary key (id, region, number)) without rowid;
create table record (number integer primary key, id text unique, facts text);
create table link (region int, number int, record int, primary key (region, number, record)) without rowid;
create index link_record on link (record);
create table about (facts text);
"""
MIXED = "[^ACGT]"
SHORTEST = 40  # a partial ITS1 or ITS2 of fewer bases says nothing
INAT = re.compile(r"\binat(?:uralist)?(?:\.org/observations/|[\s:#_-]*(?:observation|obs\.?|no\.?)?[\s:#_-]*)(\d{4,10})\b", re.I)
MO = re.compile(r"\b(?:MO|Mushroom ?Observer)(?:\.org/(?:obs/|observations/)?|[\s:#_-]*(?:observation|obs\.?|no\.?)?[\s:#_-]*)([1-9]\d{3,6})\b")
SAYS = ("specimen_voucher", "isolate", "strain", "clone", "culture_collection", "note")


def observation(source):
    """The iNaturalist or Mushroom Observer observation that a record names."""
    said = [v for k in SAYS for v in source.get(k, ())]
    for site, pattern in ("inat", INAT), ("mo", MO):
        for v in said:
            if m := pattern.search(v):
                return f"{site}:{int(m[1])}"


def kind(organism, lineage, source):
    if "environmental_sample" in source or "metagenom" in organism or "environmental samples" in lineage or organism.lower().startswith("uncultured"):
        return "environmental"
    if "specimen_voucher" in source:
        return "specimen"
    return "culture" if "strain" in source or "culture_collection" in source else "unsaid"


def paper(p):
    """The paper as the record gives it. Many never appeared, or appeared later without a word to GenBank."""
    if not p or not p.get("title"):
        return None
    journal = re.sub(r"\s+", " ", p["journal"])
    year = re.search(r"\((\d{4})\)", journal)
    return {k: v for k, v in {"title": p["title"], "journal": "" if journal == "Unpublished" else journal, "year": year and year[1], "pubmed": p.get("pubmed"), "doi": p.get("doi"),
                              "authors": p["authors"][:3], "author_count": len(p["authors"])}.items() if v}


def first(source, name):
    return next(iter(source.get(name, ())), None)


def facts(accession, organism, lineage, title, created, updated, source, said):
    """What the site shows of a record, without coordinates: they can be of a place that its finder keeps private elsewhere."""
    source = json.loads(source)
    row = {"id": accession, "name": organism, "url": f"https://www.ncbi.nlm.nih.gov/nuccore/{accession}", "kind": kind(organism, lineage or "", source),
           "voucher": first(source, "specimen_voucher"), "isolate": first(source, "isolate"), "strain": first(source, "strain"), "clone": first(source, "clone"),
           "culture": first(source, "culture_collection"), "type": first(source, "type_material"), "country": first(source, "geo_loc_name") or first(source, "country"),
           "collected": first(source, "collection_date"), "host": first(source, "host"), "from": first(source, "isolation_source"),
           "paper": paper(json.loads(said or "null")), "created": created, "updated": updated, "flags": "unverified" if title.startswith("UNVERIFIED") else None}
    return {k: v for k, v in row.items() if v}, observation(source)


def cut(con, work, flanks):
    """Makes `pieces` (record, region, open_ends, bases) of WORK/raw.tsv, by the list that also cuts the reads. Bases it can't place have no piece."""
    names = "{'record': 'varchar', 'status': 'varchar', 'region': 'varchar', 'left_edge': 'varchar', 'right_edge': 'varchar', 'bases': 'varchar'}"
    done = prepare_vouchers.cut(f"{work}/raw.tsv", flanks, f"{work}/cut.tsv")
    con.execute(f"""create or replace table pieces as select record, region, {prepare_vouchers.OPEN} as open_ends, bases
        from read_csv({done}, auto_detect=false, delim='\t', header=false, quote='', columns={names})
       where region in ('ITS1', 'ITS2') and 'missed' not in (left_edge, right_edge) and ('open' not in (left_edge, right_edge) or length(bases) >= {SHORTEST})""")
    for part in done + [f"{work}/raw.tsv.{i:02}" for i in range(len(done))]:
        os.remove(part)


def numbered(con, db, work, out, name):
    """Writes the search files and the table `sequence`, and makes `numbers`: region, number, open_ends, id. As in the specimens' files, the same bases have
    one number where they are whole and another where a record stops inside the region, so that only whole ones make links."""
    con.execute("""create or replace table wanted as select region, bases, sha256(bases) as id, open_ends from pieces group by all;
        create or replace table numbers (region int, number bigint, open_ends int, id varchar)""")
    for region, r in build.REGIONS.items():
        con.execute(f"copy (select id, open_ends, bases from wanted where region = '{region}' order by id, open_ends) to '{work}/{region}.tsv' (header false, delimiter '\t', quote '')")
        build.segments(f"{work}/{region}.tsv", f"{out}/{name}.{region}.seg", f"{work}/{region}.numbers")
        con.execute(f"insert into numbers select {r}, number, open_ends, id from {build.LISTED.format(f'{work}/{region}.numbers', dict(id='varchar', open_ends='int', number='bigint'))}")
        os.remove(f"{work}/{region}.tsv")
    build.copy(con, db, "sequence", "select unhex(id), region, number, open_ends from numbers order by all")


def counts(con, listed):
    """Counts of the numbered sequences, which are never added to another source's."""
    whole = "open_ends = 0"
    said = {"sequences": dict(con.execute(f"select 'ITS' || region, count(*) from numbers where {whole} group by all order by 1").fetchall()),
            "partial": dict(con.execute(f"""select 'ITS' || region, count(distinct id) from numbers n where not {whole}
                and not exists (from numbers w where w.region = n.region and w.id = n.id and w.{whole}) group by all order by 1""").fetchall())}
    if listed:
        con.execute(f"""create or replace table known as select region, id, samples from (select distinct region, id, substr(id, 1, 32)::uuid as key from numbers where {whole}) n
            join (select right(region, 1)::int as region, key, samples from read_parquet('{listed}/*.parquet') where region in ('ITS1', 'ITS2')) l using (region, key)""")
        said["in_samples"] = dict(con.execute("select 'ITS' || region, count(*) from known group by all order by 1").fetchall())
        said["not_in_samples"] = {region: n - said["in_samples"].get(region, 0) for region, n in said["sequences"].items()}
    return said


def database(path):
    if os.path.exists(path):
        os.remove(path)
    db = sqlite3.connect(path)
    db.executescript("pragma journal_mode = off; pragma synchronous = off;" + SCHEMA)
    return db


def finish(db, about):
    db.execute("insert into about values (?)", (build.text(about),))
    db.commit()
    db.execute("analyze")
    db.close()


def records(con, path, vouchers, work, out, listed_in):
    source = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    with open(f"{work}/raw.tsv", "w") as f, open(f"{work}/listed.tsv", "w") as g:
        for number, (accession, bases) in enumerate(source.execute("select accession, sequence from record order by accession")):
            f.write(f"{accession}\t{bases}\n")
            g.write(f"{accession}\t{number}\n")
    con.execute(f"create or replace table listed as from read_csv('{work}/listed.tsv', auto_detect=false, delim='\t', header=false, columns={{'record': 'varchar', 'number': 'bigint'}})")
    cut(con, work, build.FLANKS)
    db = database(f"{out}/genbank.sqlite")
    numbered(con, db, work, out, "genbank")
    specimens(con, vouchers)
    ours = dict(con.execute(f"""select split_part(trim(genbank_accession), '.', 1), min(specimen) from '{vouchers}/voucher_sequences.parquet' join specimens on id = mm_id
        where genbank_accession <> '' group by 1""").fetchall())
    genera = {}
    for s, genus in con.execute(f"select distinct specimen, genus from '{vouchers}/voucher_sequences.parquet' join specimens on id = mm_id").fetchall():
        genera.setdefault(s, set()).add(genus)
    twins = {f"mo:{mo}": f"inat:{inat}" for inat, mo in con.execute(f"select min(inat), mo from read_csv('{vouchers}/linked_observations.csv') group by mo").fetchall()}
    kinds, joined, of = {}, {"accession": 0, "observation": 0}, set()
    asked = source.execute("select accession, organism, lineage, title, created, updated, source, paper from record order by accession")
    for number, row in enumerate(asked):
        r, seen = facts(*row)
        specimen = ours.get(r["id"])
        joined["accession"] += specimen is not None
        if not specimen and seen:
            sure = seen.startswith("inat:")
            specimen = next((s for s in (twins.get(seen), seen) if s in genera and (sure or r["name"].split()[0] in genera[s])), None)
            joined["observation"] += specimen is not None
            if sure or specimen:
                r["observation"] = seen
        if specimen:
            r["specimen"] = specimen
            of.add(specimen)
        kinds[r["kind"]] = kinds.get(r["kind"], 0) + 1
        db.execute("insert into record values (?, ?, ?)", (number, r["id"], build.text(r)))
    build.copy(con, db, "link", """select distinct n.region, n.number, l.number from pieces p join listed l using (record)
        join numbers n on n.region = right(p.region, 1)::int and n.id = sha256(p.bases) and n.open_ends = p.open_ends order by all""")
    pairs = """(select a.record, a.bases as first, b.bases as second from pieces a join pieces b using (record)
        where a.region = 'ITS1' and b.region = 'ITS2' and a.open_ends = 0 and b.open_ends = 0)"""
    n, both, links, clean = con.execute(f"""select (select count(*) from listed), count(distinct record), count(distinct (first, second)),
        count(distinct (first, second)) filter (not regexp_matches(first || second, '{MIXED}')) from {pairs}""").fetchone()
    about = {"records": n, "kinds": kinds, "placed": con.execute("select count(distinct record) from pieces").fetchone()[0], "with_both": both, "links": links, "links_without_mixed_letters": clean,
             "also_on_mycomap": {"records": sum(joined.values()), "specimens": len(of), "by": joined}, **counts(con, listed_in)}
    if on := source.execute("select value from said where name = 'full_on'").fetchone():
        about["as_of"] = on[0]
    finish(db, about)
    return about


def sets(con, folder, work, out, listed_in):
    with open(f"{folder}/sets.json") as f:
        listed = [s for _, s in sorted(json.load(f).items()) if os.path.exists(f"{folder}/{s['accession']}.tsv.gz")]
    with open(f"{work}/raw.tsv", "w") as f:
        for s in listed:
            with gzip.open(f"{folder}/{s['accession']}.tsv.gz", "rt") as g:
                f.writelines(line for line in g if line.partition("\t")[2].strip())
    cut(con, work, build.FLANKS)
    db = database(f"{out}/genbank-sets.sqlite")
    numbered(con, db, work, out, "genbank-sets")
    for number, s in enumerate(listed):
        r, _ = facts(*(s[k] for k in ("accession", "organism", "lineage", "title", "created", "updated")), json.dumps(s["source"]), json.dumps(s["paper"]))
        db.execute("insert into record values (?, ?, ?)", (number, s["accession"], build.text(r | {"kind": "set", "sequences": s["sequences"], "project": s["project"]})))
    con.execute("create or replace table listed (record varchar, number int)")
    con.executemany("insert into listed values (?, ?)", [(s["accession"], i) for i, s in enumerate(listed)])
    build.copy(con, db, "link", """select distinct n.region, n.number, l.number from pieces p join listed l on regexp_extract(l.record, '^[A-Z]+') = regexp_extract(p.record, '^[A-Z]+')
        join numbers n on n.region = right(p.region, 1)::int and n.id = sha256(p.bases) and n.open_ends = p.open_ends order by all""")
    about = {"sets": len(listed), "projects": len({s["project"] for s in listed}), "listed": sum(s["sequences"] for s in listed),
             "placed": con.execute("select count(distinct record) from pieces").fetchone()[0], **counts(con, listed_in)}
    finish(db, about)
    return about


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="action", required=True)
    for action, folders in ("records", ("records", "vouchers", "out")), ("sets", ("sets", "out")):
        a = sub.add_parser(action)
        for x in folders:
            a.add_argument(x)
        a.add_argument("--listed")
        a.add_argument("--memory", default="6GB")
    a = p.parse_args()
    work = f"{a.out}/work-{a.action}"
    os.makedirs(work, exist_ok=True)
    con = duckdb.connect(f"{work}/genbank.duckdb")
    con.execute(f"set memory_limit = '{a.memory}'; set preserve_insertion_order = false")
    about = records(con, a.records, a.vouchers, work, a.out, a.listed) if a.action == "records" else sets(con, a.sets, work, a.out, a.listed)
    con.close()
    shutil.rmtree(work)
    print(json.dumps(about, indent=1))


if __name__ == "__main__":
    main()
