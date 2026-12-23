"""Build an edition: every file the website reads, in one folder that never changes once it is made.

    python build.py --out OUT --name 2026-12-22 --catalog DIR --terms DIR --papers DIR --vouchers DIR --leave-out FILE
                    --observations observations.parquet --pilot-runs pilot_runs.csv --places DIR [--controls DIR]

--catalog    runs.parquet, studies.parquet and sample_units.parquet (catalog/, or a weekly release)
--terms      sample_terms.parquet (terms/)
--papers     papers.parquet and study_papers.parquet (papers/)
--vouchers   voucher_sequences.parquet and type_sequences.parquet, made from https://mycomap.org/data-downloads
--leave-out  voucher records to leave out, one ID a line: suspected chimeras and reads on the wrong specimen
--places     places.json, genera.json and accumulation.json, the data behind the Places page
--controls   control_samples.parquet and control_sequences.parquet (controls/). Then --terms needs run_roles.parquet too
--memory     how much memory DuckDB may use, such as 8GB (else most of the machine's). What does not fit waits in OUT.work, which is deleted at the end
--segment-size   the most sequences in one search file. Building one takes about 600 bytes of memory for each, 10 GB for the usual 16.8 million

The public sequences are never all in memory at once, so there can be more of them than fit.

Needs `cargo build --release` in search/ first. OUT gets:

    manifest.json                    what the edition holds, checksums, and the questions it must answer before it is switched on
    flanks.tsv, vouchers.ITS1.seg, vouchers.ITS2.seg, samples.ITS1.seg, samples.ITS2.seg      the search
                                     (and samples.ITS2.1.seg and so on, when one file cannot hold them all)
    datamine.sqlite                  what is known about each sequence, sample, study and voucher
    pages/*.json, downloads/*        what the pages load, and the files people download

No voucher coordinates are copied: the pages need only the state or country.
"""
import argparse
import itertools
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys

import catalog
import controls
from geo import BOTTOM, LEFT, RIGHT, TOP, xy
from layout import place_catalog, write_manifest
from names import center

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, os.path.join(REPO, "search"))
import prepare_studies  # noqa: E402
import prepare_vouchers  # noqa: E402

FLANKS = os.path.join(REPO, "sequences", "flanks-2026-12-22.tsv")
REGIONS = {"ITS1": 1, "ITS2": 2}
VOUCHERS, SAMPLES = 0, 1
PART = 1 << 26  # the most sequences one segment can hold (MAX_SEQUENCES in search/src/segment.rs)
SEGMENT = 1 << 24  # the most this script puts in one
# NAMED marks the records whose names the site counts: validated, unflagged and named to a genus (`pilot_core` in the voucher files).
VALIDATED, TYPE, FUNGARIUM, NAMED = 1, 2, 4, 8
BINS = [(1, 1), (2, 2), (3, 5), (6, 10), (11, 20), (21, 50), (51, None)]
MAPPED = "('submitter''s coordinates', 'recovered coordinates')"

# A record's page. MycoMap's download gives one for iNaturalist and Mushroom Observer; the others follow from the record's key, as on MycoMap.org.
RECORD_URL = r"""case when observation_url <> '' then observation_url
    when regexp_full_match(observation, 'mp:\d+') then 'https://www.mycoportal.org/portal/collections/individual/index.php?occid=' || substr(observation, 4)
    when regexp_full_match(observation, 'gb:[A-Z0-9_.]+') then 'https://www.ncbi.nlm.nih.gov/nuccore/' || substr(observation, 4)
    when regexp_full_match(observation, 'seq:\d+') then 'https://mycomap.org/sequences/' || substr(observation, 5)
    when regexp_full_match(mm_id, 'MM\d+') then 'https://mycomap.org/sequences/' || substr(mm_id, 3) end"""

SCHEMA = """
create table sequence (id blob, region int, collection int, number int, open_ends int, primary key (id, region, collection, number)) without rowid;
create table summary (region int, number int, samples int, studies int, reads int, negatives int, mocks int, primary key (region, number)) without rowid;
create table found (region int, number int, sample int, reads int, primary key (region, number, sample)) without rowid;
-- Each study's sequences, those with the most reads there first. A study is named by the number of its first sample.
create table studied (study int, reads int, region int, number int, samples int, primary key (study, reads desc, region, number)) without rowid;
create table sample (number integer primary key, id text unique, run text, study text, facts text);
create table study (id text primary key, facts text) without rowid;
create table record (number integer primary key, id text unique, facts text);
create table marks (region int, number int, marks int, primary key (region, number)) without rowid;
create table link (region int, number int, record int, primary key (region, number, record)) without rowid;
create index link_record on link (record);
"""


def rows(con, query, *args):
    """Query results as dictionaries, without the empty fields."""
    found = con.execute(query, *args)
    names = [d[0] for d in found.description]
    for row in found.fetchall():
        yield {k: v for k, v in zip(names, row) if v not in (None, "") and v == v}


def text(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), default=str)


def segments(pieces, path, numbers, most=SEGMENT):
    """Builds indexed segments from lines of ID, open ends and bases, as many as it takes: x.seg, x.1.seg, x.2.seg.

    Writes ID, open ends and number to the file `numbers`. A number counts on by PART from one segment to the next."""
    stem = path.removesuffix(".seg")
    with open(pieces) as i, open(numbers, "w") as o:
        for part in itertools.count():
            some = f"{pieces}.part"
            with open(some, "w") as f:
                f.writelines(itertools.islice(i, most))
            if part and not os.path.getsize(some):
                break
            with open(some) as f, open(f"{some}.numbers", "w") as n:
                subprocess.run([prepare_vouchers.TOOL, "build", f"{stem}.{part}.seg" if part else path], stdin=f, stdout=n, check=True)
            with open(some) as f, open(f"{some}.numbers") as n:
                for line, made in zip(f, n, strict=True):
                    (key, open_ends, _), (same, number) = line.split("\t"), made.split("\t")
                    assert key == same
                    o.write(f"{key}\t{open_ends}\t{part * PART + int(number)}\n")
            os.remove(f"{some}.numbers")
    os.remove(some)


def copy(con, db, table, query, *args):
    """Copies the rows of a DuckDB query into a table of the edition, some at a time. Rows in the order of the table's key go in fastest."""
    found = con.execute(query, *args)
    values = ", ".join("?" * len(found.description))
    while some := found.fetchmany(100_000):
        db.executemany(f"insert into {table} values ({values})", some)


def sequences(con, db, a, work):
    """The two collections: voucher and type records, and the sequences found in two or more public samples."""
    prepare_vouchers.main(a.vouchers, FLANKS, f"{work}/v", a.leave_out)
    prepare_studies.main(a.observations, a.pilot_runs, f"{a.catalog}/runs.parquet", f"{a.terms}/sample_terms.parquet", f"{a.catalog}/studies.parquet", f"{work}/s", a.memory)
    con.execute(f"create table links as select * from '{work}/v/links.parquet'")
    con.execute("create table numbered (id blob, region int, collection int, number bigint, open_ends int)")
    listed = "read_csv('{}', header = false, delim = '\t', quote = '', columns = {})"
    for region, r in REGIONS.items():
        shutil.copy(f"{work}/v/{region}.seg", f"{a.out}/vouchers.{region}.seg")
        pieces = listed.format(f"{work}/v/work/{region}.pieces.tsv", "{'record': 'varchar', 'open_ends': 'int', 'bases': 'varchar'}")
        con.execute(f"""insert into numbered select distinct unhex(sha256(bases)), {r}, {VOUCHERS}, l.number, p.open_ends
            from {pieces} p join links l on l.record = p.record and l.region = '{region}'""")
        segments(f"{work}/s/{region}.pieces.tsv", f"{a.out}/samples.{region}.seg", f"{work}/s/{region}.numbers.tsv", a.segment_size)
        numbers = listed.format(f"{work}/s/{region}.numbers.tsv", "{'id': 'varchar', 'open_ends': 'int', 'number': 'bigint'}")
        con.execute(f"insert into numbered select unhex(id), {r}, {SAMPLES}, number, open_ends from {numbers}")
    copy(con, db, "sequence", "select id, region, collection, number, open_ends from numbered order by all")


def samples_and_studies(con, db, a, work):
    con.execute(f"create table runs as select * from read_csv('{a.pilot_runs}')")
    con.execute(f"create view observed as select run, region, sequence, left_edge = 'closed' and right_edge = 'closed' as whole, copies from '{a.observations}' where region in ('ITS1', 'ITS2')")
    con.execute(f"""create table samples as
        select row_number() over (order by sample) - 1 as number, s.sample as id, any_value(r.run) as run, any_value(r.study) as study from '{work}/s/samples.parquet' s
          join '{a.catalog}/runs.parquet' k on coalesce(nullif(k.biosample, ''), k.run) = s.sample join runs r on r.run = k.run and r.role = 'sample' group by s.sample""")
    con.execute("create table totals as select run, region, sum(copies)::int as reads from observed group by all")
    listed = list(rows(con, f"""
        select s.number, s.id, s.run, s.study, k.instrument, t.country, t.state, t.material, t.material_group, t.material_basis, t.habitat, t.habitat_basis, t.setting,
               t.host, t.host_common_name, t.host_relation, t.collected_from, t.collected_to, t.collected_precision, t.ecoregion, left(t.material_original, 110) as submitted_words,
               case when t.location_quality in {MAPPED} then t.lat end as latitude, case when t.location_quality in {MAPPED} then t.lon end as longitude,
               (select reads from totals x where x.run = s.run and x.region = 'ITS1') as its1_reads, (select reads from totals x where x.run = s.run and x.region = 'ITS2') as its2_reads
          from samples s join '{a.catalog}/runs.parquet' k using (run) left join '{a.terms}/sample_terms.parquet' t on t.sample = s.id order by s.number"""))
    for s in listed:
        if "latitude" in s:
            s["map"] = xy(s["longitude"], s["latitude"])
        number, sid = s.pop("number"), s["id"]
        db.execute("insert into sample values (?, ?, ?, ?, ?)", (number, sid, s["run"], s["study"], text(s)))
        s["number"] = number

    con.execute(f"""create table found as select n.region, n.number, s.number as sample, s.study, f.copies as reads
        from '{work}/s/found.parquet' f join samples s on s.id = f.sample
        join numbered n on n.id = unhex(sha256(f.sequence)) and n.region = right(f.region, 1)::int and n.collection = {SAMPLES}""")
    copy(con, db, "found", "select region, number, sample, reads from found order by region, number, sample")
    con.execute("create table by_study as select region, number, study, count(*) as samples, sum(reads)::bigint as reads from found group by all")
    copy(con, db, "studied", """select f.first, reads, region, number, samples from by_study
        join (select study, min(number) as first from samples group by study) f using (study) order by f.first, reads desc, region, number""")
    con.execute("""create table summary as
        select region, number, sum(samples)::bigint as samples, count(*) as studies, sum(reads)::bigint as reads from by_study group by all""")
    con.execute(f"""create table in_controls as
        with c as (select region, sequence, count(distinct run) filter (role = 'negative') as negatives, count(distinct run) filter (role = 'mock') as mocks
                     from observed join runs using (run) where role in ('negative', 'mock') group by all)
        select n.region, n.number, negatives, mocks from c
          join numbered n on n.id = unhex(sha256(c.sequence)) and n.region = right(c.region, 1)::int and n.collection = {SAMPLES}""")
    copy(con, db, "summary", """select region, number, samples, studies, reads, coalesce(negatives, 0), coalesce(mocks, 0)
        from summary left join in_controls using (region, number) order by region, number""")

    said = json.load(open(f"{HERE}/study_places.json"))
    papers = {}
    for p in rows(con, f"""select l.study, l.confidence, p.title, p.authors, p.journal, p.published, p.doi, p.library_id, p.full_text_read as read
            from '{a.papers}/study_papers.parquet' l join '{a.papers}/papers.parquet' p using (paper_key)
           where p.doi is not null and l.relation in ('made the data', 'probably made the data') and l.study in (select study from samples)
           order by l.study, case l.confidence when 'high' then 0 when 'medium' then 1 else 2 end, p.published"""):
        papers.setdefault(p.pop("study"), []).append(paper(p))
    for s in rows(con, f"select study as id, title, center_name as center, bioproject from '{a.catalog}/studies.parquet' where study in (select study from samples) order by 1"):
        if "center" in s:
            s["center"] = center(s["center"])
        s["papers"] = papers.get(s["id"], [])
        # Written by hand in our own words. The sentences publishers wrote are never copied here.
        s["sample_places"] = said.get(s["id"], [])
        db.execute("insert into study values (?, ?)", (s["id"], text(s)))
    return listed


def paper(p):
    authors = [x.strip().rstrip(".") for x in p.get("authors", "").split(",") if x.strip()]
    journal = re.sub(r"\s*\(.*\)$", "", p.get("journal", "")).rstrip(".")
    if p["doi"].startswith(("10.64898/", "10.1101/")):
        journal = "bioRxiv preprint"
    if p["doi"].startswith("10.21203/"):
        journal = "Research Square preprint"
    return {"title": re.sub(r"<[^>]+>|\s+", " ", p.get("title", p["doi"])).strip().rstrip("."), "authors": authors[:3], "author_count": len(authors),
            "journal": journal, "year": str(p.get("published", ""))[:4], "doi": p["doi"], "confirmed": p["confidence"] != "low",
            "read": bool(p.get("read")), "library_id": p.get("library_id")}


def on_map(record):
    """A specimen's record with its spot on the map in place of its coordinates, which are the ones its source shows the public.

    `approximate` marks a spot whose source keeps the true one private. Specimens from outside the map's three countries,
    and those whose coordinates fall off the map, have no spot."""
    lon, lat, approximate = record.pop("longitude", None), record.pop("latitude", None), record.pop("approximate", False)
    if lon is not None and lat is not None and record.get("country") in ("US", "CA", "MX"):
        x, y = xy(lon, lat)
        if LEFT <= x <= RIGHT and TOP <= y <= BOTTOM:
            record["map"] = [x, y]
            if approximate:
                record["approximate"] = True
    return record


def records(con, db, a):
    con.execute(f"""create table records as
        select row_number() over (order by id) - 1 as number, * from (
        select mm_id as id, 'mycomap' as source, name, genus, family, "order", state, country, observation, {RECORD_URL} as url, record_number, observed_on as collected,
               genbank_accession as genbank, flags, latitude, longitude, coordinates_obscured = 'yes' as approximate, {VALIDATED} * (on_validated_record = 'yes')::int + {TYPE} * is_type::int + {FUNGARIUM} * coalesce(fungarium_specimen = 'yes', false)::int + {NAMED} * pilot_core::int as marks
          from '{a.vouchers}/voucher_sequences.parquet' where mm_id in (select record from links)
        union all by name
        select accession as id, 'genbank' as source, organism as name, split_part(organism, ' ', 1) as genus, country_and_place as country, genbank_url as url,
               collection_date as collected, type_status, type_category, specimen_voucher, {TYPE} * (specimen_type_decision = 'Yes')::int as marks
          from '{a.vouchers}/type_sequences.parquet' where accession in (select record from links))""")
    for r in rows(con, "select * from records order by number"):
        db.execute("insert into record values (?, ?, ?)", (r.pop("number"), r["id"], text(on_map(r))))
    db.executemany("insert into link values (?, ?, ?)", ((REGIONS[g], n, r) for g, n, r in con.execute(
        "select distinct region, l.number, r.number from links l join records r on r.id = l.record").fetchall()))
    # Which voucher sequences have a named or a type record at all, so that a search for the nearest need not open every record.
    db.executemany("insert into marks values (?, ?, ?)", ((REGIONS[g], n, m) for g, n, m in con.execute(
        "select region, l.number, bit_or(marks) from links l join records r on r.id = l.record group by all").fetchall()))


def home_genera(con, a, listed):
    """Species on vouchers by genus and place, from the one file every page counts from, and the public sequences identical to a genus's vouchers."""
    base = json.load(open(f"{a.places}/genera.json"))
    country = {"US": "USA", "CA": "Canada", "MX": "Mexico"}
    places = {name: i for i, (_, name, *_) in enumerate(base["places"])}
    names, voucher = {}, {}
    for genus, species in base["genera"].items():
        voucher[genus] = {names.setdefault(f"{genus} {n}", len(names)): [x for pair in v for x in pair] for n, v in species.items()}
    con.execute(f"""create table same as select p.region, p.number, p.id, any_value(r.genus) as genus
        from numbered p join numbered v on v.id = p.id and v.region = p.region and v.collection = {VOUCHERS} and v.open_ends = 0
        join links l on l.region = 'ITS' || v.region and l.number = v.number join records r on r.id = l.record
       where p.collection = {SAMPLES} and r.marks & {NAMED} > 0 group by all having count(distinct r.genus) = 1""")
    public = {}
    for genus, region, sid, studies, found in con.execute("""select genus, 'ITS' || region, lower(substr(hex(id), 1, 32)), count(distinct study), list_sort(list(sample))
            from same join found using (region, number) group by genus, region, id order by 4 desc, 3""").fetchall():
        public.setdefault(genus, []).append([sid, region, studies, found])
    state = {s["number"]: places.get(s.get("state"), -1) for s in listed}
    return {"places": [[p[1], country[p[0]]] for p in base["places"]], "names": list(names),
            "samples": [[*s.get("map", [None, None]), state[s["number"]]] for s in listed],
            "genera": {g: [voucher.get(g, {}), public.get(g, [])] for g in sorted(set(voucher) | set(public))}}


def pilot_facts(con, listed, examples):
    """The samples whose sequences have been counted, for the maps and for "found in n of N"."""
    bins = {}
    for region in REGIONS:
        counts = dict(con.execute("""select studies, count(*) from (select sequence, count(distinct r.study) as studies from observed o join runs r using (run)
            where r.role = 'sample' and o.region = ? group by sequence having bool_or(whole)) group by 1""", [region]).fetchall())
        bins[region] = [[lo, hi, sum(n for k, n in counts.items() if lo <= k and (hi is None or k <= hi))] for lo, hi in BINS]
    # Never add up counts of samples or reads across the regions; these are two lists of different sequences.
    repeated = {region: con.execute("select count(*) from summary where region = ?", [r]).fetchone()[0] for region, r in REGIONS.items()}
    return {"runs": len(listed), "repeated": repeated, "samples": [[*s.get("map", [None, None]), s.get("material_group"), s.get("habitat"), s.get("its1_reads", 0), s.get("its2_reads", 0)] for s in listed],
            "studies": len({s["study"] for s in listed}), "bins": bins, "examples": examples,
            "negatives": con.execute("select count(*) from runs where role = 'negative' and run in (select run from totals)").fetchone()[0],
            "mocks": con.execute("select count(*) from runs where role = 'mock' and run in (select run from totals)").fetchone()[0]}


def of_example(db, x):
    """How many samples and studies an example of examples.json was found in, or None."""
    first, last = (bytes.fromhex(x["id"] + end * 32) for end in "0f")
    return db.execute("select samples, studies from sequence join summary using (region, number) where id between ? and ? and collection = ?", (first, last, SAMPLES)).fetchone()


def main(a):
    if os.path.exists(a.out):
        sys.exit(f"{a.out} exists. An edition is never changed: choose a new folder.")
    work = a.out + ".work"
    shutil.rmtree(work, ignore_errors=True)
    for d in ("v", "s", "t"):
        os.makedirs(f"{work}/{d}")
    for d in ("pages", "downloads"):
        os.makedirs(f"{a.out}/{d}")
    shutil.copy(FLANKS, f"{a.out}/flanks.tsv")
    con, db = prepare_studies.connect(f"{work}/build.duckdb", a.memory), sqlite3.connect(f"{a.out}/datamine.sqlite")
    db.executescript("pragma journal_mode = off; pragma synchronous = off;" + SCHEMA)
    sequences(con, db, a, work)
    listed = samples_and_studies(con, db, a, work)
    records(con, db, a)
    examples = json.load(open(f"{HERE}/examples.json"))
    for x in examples:
        if not of_example(db, x):
            sys.exit(f"example {x['id']} is not in this edition: choose another in examples.json")
    pages = f"{a.out}/pages"
    catalog.dump(f"{pages}/pilot.json", pilot_facts(con, listed, examples))
    catalog.dump(f"{pages}/names.json", home_genera(con, a, listed))
    shutil.copy(f"{HERE}/land.json", pages)
    for source, target in (("places.json", "places.json"), ("genera.json", "place-genera.json"), ("accumulation.json", "accumulation.json")):
        shutil.copy(f"{a.places}/{source}", f"{pages}/{target}")
    for name, folder in (("runs", a.catalog), ("studies", a.catalog), ("sample_units", a.catalog), ("sample_terms", a.terms)):
        os.symlink(os.path.abspath(f"{folder}/{name}.parquet"), f"{work}/t/{name}.parquet")
    catalog.main(f"{work}/t", f"{work}/c")
    place_catalog(f"{work}/c", a.out)
    for name in ("README.md", "repeated_sequences.parquet", "repeated_counts.parquet", "runs.csv", "credits.csv"):
        shutil.copy(f"{REPO}/preview/{name}", f"{a.out}/downloads/preview-{name}")
    db.commit()
    db.execute("analyze")
    counts = {t: db.execute(f"select count(*) from {t}").fetchone()[0] for t in ("sequence", "summary", "found", "studied", "sample", "study", "record", "link")}
    checks = [{"id": x["id"], **dict(zip(("samples", "studies"), of_example(db, x)))} for x in examples]
    db.close()
    if a.controls:
        controls.controls(a.out, f"{work}/t", f"{a.terms}/run_roles.parquet", a.controls)
    write_manifest(a.out, a.name, counts, checks)
    shutil.rmtree(work)
    print(json.dumps(counts))


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    for x in ("out", "name", "catalog", "terms", "papers", "vouchers", "leave-out", "observations", "pilot-runs", "places"):
        p.add_argument(f"--{x}", required=True)
    p.add_argument("--controls")
    p.add_argument("--memory")
    p.add_argument("--segment-size", type=int, default=SEGMENT)
    main(p.parse_args())
