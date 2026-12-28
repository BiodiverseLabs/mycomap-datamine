"""GenBank as a source of its own: every fungal record of ITS, 18S and 28S, beside the public samples and MycoMap's specimens.

    python from_genbank.py records RECORDS VOUCHERS OUT [--genes GENES] [--listed LISTED]
    python from_genbank.py sets SETS OUT [--listed LISTED]
    python from_genbank.py add OUT EDITION TARGET

RECORDS is records.sqlite from ../../genbank/fetch.py, and GENES its copy of the records of 18S and 28S that don't mention ITS (--of genes). SETS is the
folder of ../../genbank/fetch_sets.py and VOUCHERS an edition's folder vouchers/. LISTED is the folder with every sequence of the public samples, those
read once included, from ../../uploads/listed.py: with it, the counts say how many sequences of ITS no public sample has. OUT gets, for the records, and for the sets under genbank-sets:

    genbank.sqlite     sequence, record and link, as in specimens.sqlite, and `about`: the counts that the pages show, as JSON. `held` counts the
                       records of each sequence, and `pair` those that hold a whole ITS1 and a whole ITS2 together.
                       `name` has each submitted name as synonymy.key writes it, and `named` its records
    genbank.ITS1.seg   the search file of each region. 18S and 28S are cut into the windows that the reads are cut into (../../sequences/windows.py)
    genbank-records.tsv.gz, genbank-its1-its2.tsv.gz    the same to download

`add` makes the edition TARGET out of EDITION, with these files in it in place of any it had.

A record counts as one record, never as a sample, a study or reads. Its name is what its submitter wrote: it names no sequence and changes no name.
`kind` says what the record is of: a specimen (it names a voucher), a culture (a strain or a culture collection), environmental (DNA from soil, roots or
another mix, as "uncultured fungus"), or unsaid. Where a record is of a specimen that MycoMap has, by accession or by an iNaturalist or Mushroom
Observer number, `specimen` is that specimen's key, so that both count once. MO is also the herbarium of the Missouri Botanical Garden, so a Mushroom
Observer number counts only if the genus is the same too. `mycomap` is then a MycoMap number of that specimen, by which the site finds its name of today.
Records are numbered in the order they are listed in: types, specimens, cultures, unsaid, environmental. Environmental ones are counted apart everywhere.
A record that is cut inside ITS1 or ITS2 has a partial one there (open_ends), which makes no link.

Counts of 18S and 28S stand apart, under `genes`: a window is never added to another or to ITS. A record of ITS can hold windows too, and one of 18S or 28S
an ITS that it doesn't mention. Both are found, because every record is cut by both lists.

A set (Targeted Locus Study) is a list of the different sequences that one study reports, without samples or reads. It has one record here for all of them.
"""
import argparse
import contextlib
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
import catalog  # noqa: E402
import synonymy  # noqa: E402
from layout import write_manifest  # noqa: E402
from refresh import fetch, link  # noqa: E402
from regions import ITS, NUMBERS, number_of  # noqa: E402
from specimens import specimens  # noqa: E402

prepare_vouchers = build.prepare_vouchers
SCHEMA = """
create table sequence (id blob, region int, number int, open_ends int, primary key (id, region, number)) without rowid;
create table record (number integer primary key, id text unique, facts text);
create table link (region int, number int, record int, primary key (region, number, record)) without rowid;
create index link_record on link (record);
create table held (region int, number int, records int, environmental int, records_with_both int, environmental_with_both int,
    finds_with_both int, specimens_with_both int, types_with_both int, primary key (region, number)) without rowid;
create table pair (one int, two int, records int, environmental int, on_mycomap int, finds int, specimens int, types int, primary key (one, two)) without rowid;
create index pair_two on pair (two, one);
create table name (number integer primary key, name text unique, records int, environmental int);
create table named (name int, record int, primary key (name, record)) without rowid;
create table about (facts text);
"""
KINDS = ("specimen", "culture", "unsaid", "environmental")
STEMS = ("genbank", "genbank-sets")
FILES = tuple(f"{stem}.{end}" for stem in STEMS for end in ("sqlite", *(f"{region}.seg" for region in ITS)))
# An edition can lack these: a window of 18S or 28S has a file when a record or a set holds one.
WINDOW_FILES = tuple(f"{stem}.{region}.seg" for stem in STEMS for region in NUMBERS if region not in ITS)
LISTS = ("genbank-records.tsv.gz", "genbank-its1-its2.tsv.gz")
COLUMNS = ("accession", "url", "name_on_record", "kind", "voucher", "isolate", "strain", "clone", "culture", "type", "country", "collected", "host", "from", "paper", "journal", "year",
           "pubmed", "doi", "created", "updated", "flags", "observation", "mycomap_specimen", "current_name_on_mycomap")
MIXED = "[^ACGT]"
SHORTEST = 40  # a partial ITS1 or ITS2 of fewer bases says nothing
SHORTEST_WINDOW = 50  # as in loci.py. Many ITS records begin with the last 40 to 45 bases of 18S_V9, which most fungi share
# The most bases of a window that a record cuts short, a little more than nearly all whole ones have. A longer piece runs on past an end that wasn't recognised.
LONGEST = {"18S_V2": 280, "18S_V4": 170, "18S_V5": 240, "18S_V5S": 95, "18S_V7V8": 320, "18S_V9": 115, "28S_D1": 215, "28S_D2": 400, "28S_AGF": 330}
WINDOWS = os.path.join(build.REPO, "sequences", "windows-2026-12-23b.tsv")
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


def one_of(r):
    """What a record is of, so that several records of one specimen or culture count as one find: MycoMap's specimen, or else the number of its voucher, culture
    or strain, with the genus, because two people can both have a number 12. A record that gives no such number stands for itself."""
    if r.get("specimen"):
        return r["specimen"]
    if r["kind"] != "environmental":
        for said in (r.get(k) or "" for k in ("voucher", "culture", "strain")):
            if re.search(r"\d", said):
                return re.sub(r"[^a-z0-9.]", "", said.lower()).strip(".") + " " + r["name"].split()[0].lower()
    return r["id"]


def names_specimen(r):
    """Whether it names a voucher or an observation or is of type material, and whether it is of type material. Type cultures are types too."""
    if r["kind"] == "environmental":
        return False, False
    return r["kind"] == "specimen" or any(k in r for k in ("type", "observation", "specimen")), "type" in r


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
           "culture": first(source, "culture_collection"), "type": next((t for t in source.get("type_material", ()) if not t.startswith("reference")), None), "country": first(source, "geo_loc_name") or first(source, "country"),
           "collected": first(source, "collection_date"), "host": first(source, "host"), "from": first(source, "isolation_source"),
           "paper": paper(json.loads(said or "null")), "created": created, "updated": updated, "flags": "organism unverified" if title.startswith("UNVERIFIED_ORG") else "unverified" if title.startswith("UNVERIFIED") else None}
    return {k: v for k, v in row.items() if v}, observation(source)


def cut(con, work):
    """Makes `pieces` (record, region, open_ends, bases) of WORK/raw.tsv, by the two lists that also cut the reads: ITS, and the windows of 18S and 28S.
    One record can hold both. Bases that neither can place have no piece."""
    con.execute("create or replace table pieces (record varchar, region int, open_ends int, bases varchar)")
    names = "{'record': 'varchar', 'status': 'varchar', 'region': 'varchar', 'left_edge': 'varchar', 'right_edge': 'varchar', 'bases': 'varchar'}"
    whole = "'open' not in (left_edge, right_edge)"
    windows = " ".join(f"when '{w}' then length(bases) between {SHORTEST_WINDOW} and {n}" for w, n in LONGEST.items())
    for flanks, long_enough in (build.FLANKS, f"length(bases) >= {SHORTEST}"), (WINDOWS, f"case region {windows} end"):
        done = prepare_vouchers.cut(f"{work}/raw.tsv", flanks, f"{work}/cut.tsv")
        con.execute(f"""insert into pieces select record, {number_of('region')}, {prepare_vouchers.OPEN}, bases
            from read_csv({done}, auto_detect=false, delim='\t', header=false, quote='', columns={names})
           where region is not null and 'missed' not in (left_edge, right_edge) and ({whole} or {long_enough})""")
        for part in done + [f"{work}/raw.tsv.{i:02}" for i in range(len(done))]:
            os.remove(part)


def numbered(con, db, work, out, name):
    """Writes the search files and the table `sequence`, and makes `numbers`: region, number, open_ends, id. As in the specimens' files, the same bases have
    one number where they are whole and another where a record stops inside the region, so that only whole ones make links."""
    con.execute("""create or replace table wanted as select region, bases, sha256(bases) as id, open_ends from pieces group by all;
        create or replace table numbers (region int, number bigint, open_ends int, id varchar)""")
    held = {r for r, in con.execute("select distinct region from wanted").fetchall()}
    for region, r in NUMBERS.items():
        if region not in ITS and r not in held:
            continue
        con.execute(f"copy (select id, open_ends, bases from wanted where region = {r} order by id, open_ends) to '{work}/{region}.tsv' (header false, delimiter '\t', quote '')")
        build.segments(f"{work}/{region}.tsv", f"{out}/{name}.{region}.seg", f"{work}/{region}.numbers")
        if os.path.exists(f"{out}/{name}.{region}.1.seg"):
            sys.exit(f"{name}.{region} needs more than one search file, and the site reads one")
        con.execute(f"insert into numbers select {r}, number, open_ends, id from {build.LISTED.format(f'{work}/{region}.numbers', dict(id='varchar', open_ends='int', number='bigint'))}")
        os.remove(f"{work}/{region}.tsv")
    build.copy(con, db, "sequence", "select unhex(id), region, number, open_ends from numbers order by all")


def counts(con, listed=None, regions=ITS):
    """Counts of the numbered sequences, which are never added to another source's, nor those of one region to another's."""
    whole, these = "open_ends = 0", {NUMBERS[r]: r for r in regions}
    by_region = lambda sql: {these[r]: n for r, n in con.execute(f"select region, count(distinct id) from {sql} group by 1 order by 1").fetchall() if r in these}
    said = {"sequences": by_region(f"numbers where {whole}"),
            "partial": by_region(f"numbers n where not {whole} and not exists (from numbers w where w.region = n.region and w.id = n.id and w.{whole})")}
    if listed:
        con.execute(f"""create or replace table known as select region, id, samples from (select distinct region, id, substr(id, 1, 32)::uuid as key from numbers where {whole}) n
            join (select {number_of('region')} as region, key, samples from read_parquet('{listed}/*.parquet') where region in {tuple(regions)}) l using (region, key)""")
        said["in_samples"] = by_region("known")
        said["not_in_samples"] = {region: n - said["in_samples"].get(region, 0) for region, n in said["sequences"].items()}
    return said


def windows_held(con):
    """What the records or sets hold of 18S and 28S, whichever search found them."""
    windows = [r for r in NUMBERS if r not in ITS]
    placed = {gene: con.execute(f"select count(distinct record) from pieces where region in ({', '.join(str(NUMBERS[w]) for w in windows if w.startswith(gene))})").fetchone()[0] for gene in ("18S", "28S")}
    return {"placed": placed, **counts(con, regions=windows)}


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


def order_of(organism, lineage, source):
    """Where a record stands among the others with its bases: types first, environmental ones last."""
    source = json.loads(source)
    k = KINDS.index(kind(organism, lineage or "", source))
    return 0 if any(not t.startswith("reference") for t in source.get("type_material", ())) and k < 3 else k + 1


def as_row(r, current):
    """A record for the table to download. What a submitter wrote can hold anything."""
    said = r | r.get("paper", {}) | {"accession": r["id"], "name_on_record": r["name"], "paper": r.get("paper", {}).get("title"), "mycomap_specimen": r.get("specimen"), "current_name_on_mycomap": " or ".join(current)}
    return "\t".join(re.sub(r"\s+", " ", str(said.get(c) or "")) for c in COLUMNS) + "\n"


def lists(con, work, out):
    """The two tables to download. DM numbers of one record are in the same order as what says whether they are whole."""
    form = "(format csv, delimiter '\t', header true, quote '', escape '', compression gzip)"
    dm = lambda column: f"'DM' || substr({column}, 1, 12)"
    piece = lambda name, n: f"""string_agg({dm('id')}, ' ' order by id) filter (region = {n}) as "{name}", string_agg(case open_ends when 0 then 'yes' else 'no' end, ' ' order by id) filter (region = {n}) as "{name}_whole\""""
    pieces = ", ".join(piece(*x) for x in NUMBERS.items())
    names = ", ".join(f"'{c}': 'varchar'" for c in COLUMNS)
    con.execute(f"""copy (select r.*, p.* exclude (accession) from read_csv('{work}/records.tsv', auto_detect=false, delim='\t', header=false, quote='', columns={{{names}}}) r
        left join (select l.record as accession, {pieces} from linked join numbers using (region, number) join listed l on l.number = linked.record group by 1) p using (accession)
        order by accession) to '{out}/{LISTS[0]}' {form}""")
    con.execute(f"""copy (select {dm('a.id')} as "ITS1", {dm('b.id')} as "ITS2", p.records, p.environmental as environmental_records, p.on_mycomap as records_of_mycomap_specimens, p.specimens as specimens_and_types, p.types,
            x.records_with_both as "records_with_ITS1", y.records_with_both as "records_with_ITS2", p.accessions from pairs p join numbers a on a.region = 1 and a.number = one join numbers b on b.region = 2 and b.number = two
        join held x on x.region = 1 and x.number = one join held y on y.region = 2 and y.number = two order by p.records desc, p.environmental desc, 1, 2) to '{out}/{LISTS[1]}' {form}""")


def links(con):
    """Makes `pairs` and `held` from `linked` (region, number, record) and `said` (record, environmental, joined, find, named, typed): one record is one molecule or one
    clone. Finds are counted beside the records, because one specimen can have several, and so are those that name a specimen or a type."""
    con.execute("""create or replace table listing as select region, number, open_ends, record, environmental, joined, find, named, typed from linked join numbers using (region, number) join said using (record);
        create or replace table together as select a.number as one, b.number as two, record, a.environmental, a.joined, a.find, a.named, a.typed from listing a join listing b using (record) where a.region = 1 and b.region = 2 and a.open_ends = 0 and b.open_ends = 0;
        create or replace table pairs as select one, two, count(*) filter (not environmental) as records, count(*) filter (environmental) as environmental, count(*) filter (joined) as on_mycomap,
            count(distinct find) filter (not environmental) as finds, count(distinct find) filter (named) as specimens, count(distinct find) filter (typed) as types,
            string_agg(l.record, ' ' order by l.number) as accessions from together join listed l on l.number = together.record group by all;
        create or replace table held as select w.region, w.number, count(*) filter (not environmental) as records, count(*) filter (environmental) as environmental,
            count(*) filter (not environmental and open_ends = 0 and w.region <= 2 and b.record is not null) as records_with_both, count(*) filter (environmental and open_ends = 0 and w.region <= 2 and b.record is not null) as environmental_with_both,
            count(distinct w.find) filter (not environmental and open_ends = 0 and w.region <= 2 and b.record is not null) as finds_with_both,
            count(distinct w.find) filter (named and open_ends = 0 and w.region <= 2 and b.record is not null) as specimens_with_both,
            count(distinct w.find) filter (typed and open_ends = 0 and w.region <= 2 and b.record is not null) as types_with_both
            from listing w left join (select distinct record from together) b using (record) group by all""")


def records(con, path, vouchers, work, out, listed_in, genes=None):
    """`genes` is the copy of the records of 18S and 28S that don't mention ITS (fetch.py --of genes). One that has come to mention it is in both for a
    while, and counts once, as a record of ITS."""
    source = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    columns = "accession, organism, lineage, title, created, updated, source, paper, sequence"
    every = f"select {columns}, 0 as other from record"
    if genes:
        source.execute("attach ? as genes", [f"file:{genes}?mode=ro"])
        every += f" union all select {columns}, 1 from genes.record g where not exists (select 1 from main.record r where r.accession = g.accession)"
    with open(f"{work}/raw.tsv", "w") as f, open(f"{work}/listed.tsv", "w") as g:
        for accession, bases, *said in source.execute(f"select accession, sequence, organism, lineage, source from ({every}) order by accession"):
            f.write(f"{accession}\t{bases}\n")
            g.write(f"{accession}\t{order_of(*said)}\n")
    con.execute(f"""create or replace table listed as select record, row_number() over (order by place, record) - 1 as number
        from read_csv('{work}/listed.tsv', auto_detect=false, delim='\t', header=false, columns={{'record': 'varchar', 'place': 'int'}})""")
    cut(con, work)
    db = database(f"{out}/genbank.sqlite")
    numbered(con, db, work, out, "genbank")
    specimens(con, vouchers, types=False)  # GitHub makes these files every week without the types, and every type is a record here anyway
    ours = {a: s for a, *s in con.execute(f"""select split_part(trim(genbank_accession), '.', 1), min_by(specimen, mm_id), min(mm_id) from '{vouchers}/voucher_sequences.parquet' join specimens on id = mm_id
        where genbank_accession <> '' group by 1""").fetchall()}
    genera, first_mm = {}, {}
    for s, genus, mm in con.execute(f"select specimen, genus, min(mm_id) from '{vouchers}/voucher_sequences.parquet' join specimens on id = mm_id group by all order by all").fetchall():
        genera.setdefault(s, set()).add(genus)
        first_mm.setdefault(s, mm)
    twins = {f"mo:{mo}": f"inat:{inat}" for inat, mo in con.execute(f"select min(inat), mo from read_csv('{vouchers}/linked_observations.csv') group by mo").fetchall()}
    named = dict(con.execute(f"select mm_id, name from '{vouchers}/voucher_sequences.parquet' where pilot_core").fetchall())
    current = {}
    if os.path.exists(f"{vouchers}/../{synonymy.PAGE}"):
        with open(f"{vouchers}/../{synonymy.PAGE}") as f:
            current = json.load(f)["names"]
    kinds, joined, of = ({}, {}), {"accession": 0, "observation": 0}, set()
    numbers = con.cursor().execute("select record, number from listed order by record")
    asked = source.execute(f"select accession, organism, lineage, title, created, updated, source, paper, other from ({every}) order by accession")
    with open(f"{work}/said.tsv", "w") as f, open(f"{work}/records.tsv", "w") as g:
        for *row, other in asked:
            accession, number = numbers.fetchone()
            assert accession == row[0], "both are in the order of their accessions"
            r, seen = facts(*row)
            specimen, mm = ours.get(r["id"], (None, None))
            by = "accession" if specimen else "observation"
            if not specimen and seen:
                sure = seen.startswith("inat:")
                specimen = next((s for s in (twins.get(seen), seen) if s in genera and (sure or r["name"].split()[0] in genera[s])), None)
                if sure or specimen:
                    r["observation"] = seen
            if specimen:
                r["specimen"], r["mycomap"] = specimen, mm or first_mm[specimen]
                if not other:
                    joined[by] += 1
                    of.add(specimen)
            kinds[other][r["kind"]] = kinds[other].get(r["kind"], 0) + 1
            named_one, typed = names_specimen(r)
            f.write(f"{number}\t{r['kind'] == 'environmental'}\t{specimen is not None}\t{synonymy.key(r['name'])}\t{one_of(r)}\t{named_one}\t{typed}\n")
            now = [named[r["mycomap"]]] if r.get("mycomap") in named else current.get(synonymy.key(r["name"]), [])
            g.write(as_row(r, [n for n in now if synonymy.key(n) != synonymy.key(r["name"])]))
            db.execute("insert into record values (?, ?, ?)", (number, r["id"], build.text(r)))
    con.execute(f"create or replace table said as from read_csv('{work}/said.tsv', auto_detect=false, delim='\t', header=false, quote='', columns={{'record': 'bigint', 'environmental': 'bool', 'joined': 'bool', 'name': 'varchar', 'find': 'varchar', 'named': 'bool', 'typed': 'bool'}})")
    con.execute("""create or replace table linked as select distinct n.region, n.number, l.number as record from pieces p join listed l using (record)
        join numbers n on n.region = p.region and n.id = sha256(p.bases) and n.open_ends = p.open_ends""")
    build.copy(con, db, "link", "from linked order by all")
    links(con)
    build.copy(con, db, "held", "from held order by region, number")
    build.copy(con, db, "pair", "select * exclude (accessions) from pairs order by one, two")
    con.execute("create or replace table names as select row_number() over (order by name) - 1 as number, name, count(*) as records, count(*) filter (environmental) as environmental from said group by name")
    build.copy(con, db, "name", "from names order by number")
    build.copy(con, db, "named", "select number, record from said join names using (name) order by all")
    lists(con, work, out)
    con.execute(f"create or replace table mixed as select n.region, n.number from wanted w join numbers n on n.id = w.id and n.open_ends = w.open_ends and n.region = w.region where regexp_matches(bases, '{MIXED}')")
    both, pairs, named_pairs, clean = con.execute("""select (select count(distinct record) from together), count(*), count(*) filter (specimens > 0),
        count(*) filter ((1, one) not in (from (select (region, number) from mixed)) and (2, two) not in (from (select (region, number) from mixed))) from pairs""").fetchone()
    about = {"records": sum(kinds[0].values()), "kinds": kinds[0], "placed": con.execute("select count(distinct record) from pieces where region <= 2").fetchone()[0], "with_both": both, "links": pairs, "links_of_specimens": named_pairs, "links_without_mixed_letters": clean,
             "also_on_mycomap": {"records": sum(joined.values()), "specimens": len(of), "by": joined}, **counts(con, listed_in)}
    if on := source.execute("select value from said where name = 'full_on'").fetchone():
        about["as_of"] = on[0]
    if genes:
        about["genes"] = {"records": sum(kinds[1].values()), "kinds": kinds[1], **windows_held(con)}
    finish(db, about)
    return about


def sets(con, folder, work, out, listed_in):
    with open(f"{folder}/sets.json") as f:
        listed = [s for _, s in sorted(json.load(f).items()) if os.path.exists(f"{folder}/{s['accession']}.tsv.gz")]
    with open(f"{work}/raw.tsv", "w") as f:
        for s in listed:
            with gzip.open(f"{folder}/{s['accession']}.tsv.gz", "rt") as g:
                f.writelines(line for line in g if line.partition("\t")[2].strip())
    cut(con, work)
    db = database(f"{out}/genbank-sets.sqlite")
    numbered(con, db, work, out, "genbank-sets")
    for number, s in enumerate(listed):
        r, _ = facts(*(s[k] for k in ("accession", "organism", "lineage", "title", "created", "updated")), json.dumps(s["source"]), json.dumps(s["paper"]))
        db.execute("insert into record values (?, ?, ?)", (number, s["accession"], build.text(r | {"kind": "set", "sequences": s["sequences"], "project": s["project"]})))
    con.execute("create or replace table listed (record varchar, number int)")
    con.executemany("insert into listed values (?, ?)", [(s["accession"], i) for i, s in enumerate(listed)])
    build.copy(con, db, "link", """select distinct n.region, n.number, l.number from pieces p join listed l on regexp_extract(l.record, '^[A-Z]+') = regexp_extract(p.record, '^[A-Z]+')
        join numbers n on n.region = p.region and n.id = sha256(p.bases) and n.open_ends = p.open_ends order by all""")
    of = lambda what: [s for s in listed if s.get("of", "its") == what]
    held = lambda some: {"sets": len(some), "projects": len({s["project"] for s in some}), "listed": sum(s["sequences"] for s in some)}
    about = {**held(of("its")), "placed": con.execute("select count(distinct record) from pieces where region <= 2").fetchone()[0], **counts(con, listed_in)}
    if of("genes"):
        about["genes"] = {**held(of("genes")), **windows_held(con)}
    finish(db, about)
    return about


def counts_in(path):
    with contextlib.closing(sqlite3.connect(f"file:{path}?mode=ro", uri=True)) as db:
        return json.loads(db.execute("select facts from about").fetchone()[0])


def add(made, edition, target, names=None):
    """The edition with GenBank in it, beside the old one. Everything else is shared with it."""
    target = target.rstrip("/")
    if os.path.exists(target):
        sys.exit(f"{target} exists")
    with open(f"{edition}/manifest.json") as f:
        old = json.load(f)
    work = f"{target}.work"
    link(edition, work)
    try:
        page = {"records": counts_in(f"{made}/genbank.sqlite")}
        if os.path.exists(f"{made}/genbank-sets.sqlite"):
            page["sets"] = counts_in(f"{made}/genbank-sets.sqlite")
        os.makedirs(f"{work}/downloads", exist_ok=True)
        for name, place in [(n, n) for n in FILES + WINDOW_FILES] + [(n, f"downloads/{n}") for n in LISTS]:
            if os.path.exists(f"{work}/{place}"):
                os.remove(f"{work}/{place}")  # a hard link to the old edition's
            if os.path.exists(f"{made}/{name}"):
                shutil.copyfile(f"{made}/{name}", f"{work}/{place}")
        if os.path.exists(f"{work}/pages/genbank.json"):
            os.remove(f"{work}/pages/genbank.json")
        catalog.dump(f"{work}/pages/genbank.json", page)
        if names and not os.path.exists(f"{work}/{synonymy.PAGE}"):
            synonymy.update(work, fetch, names)
        write_manifest(work, os.path.basename(target), old["counts"], old["checks"], old.get("catalog", old["edition"]), old.get("specimens"), old.get("changes_after"), edition)
        os.rename(work, target)
    finally:
        shutil.rmtree(work, ignore_errors=True)


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="action", required=True)
    for action, folders in ("records", ("records", "vouchers", "out")), ("sets", ("sets", "out")):
        a = sub.add_parser(action)
        for x in folders:
            a.add_argument(x)
        a.add_argument("--listed")
        if action == "records":
            a.add_argument("--genes")
        a.add_argument("--memory", default="6GB")
    a = sub.add_parser("add")
    for x in ("made", "edition", "target"):
        a.add_argument(x)
    a = p.parse_args()
    if a.action == "add":
        return add(a.made, a.edition, a.target, synonymy.ADDRESS)
    work = f"{a.out}/work-{a.action}"
    os.makedirs(work, exist_ok=True)
    con = duckdb.connect(f"{work}/genbank.duckdb")
    con.execute(f"set memory_limit = '{a.memory}'; set preserve_insertion_order = false")
    about = records(con, a.records, a.vouchers, work, a.out, a.listed, a.genes) if a.action == "records" else sets(con, a.sets, work, a.out, a.listed)
    con.close()
    shutil.rmtree(work)
    print(json.dumps(about, indent=1))


if __name__ == "__main__":
    main()
