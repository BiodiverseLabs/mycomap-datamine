"""Build an edition: every file the website reads, in one folder that never changes once it is made.

    python build.py --out OUT --name 2026-12-22 --catalog DIR --terms DIR --papers DIR --vouchers DIR --leave-out FILE
                    --observations 'OBS/*.parquet' --runs runs.csv --places DIR [--controls DIR]

--catalog    runs.parquet, studies.parquet and sample_units.parquet (catalog/, or a weekly release)
--terms      sample_terms.parquet (terms/)
--papers     papers.parquet and study_papers.parquet (papers/)
--vouchers   voucher_sequences.parquet and type_sequences.parquet, made from https://mycomap.org/data-downloads, and linked_observations.csv,
             from linked_observations.py
--leave-out  voucher records to leave out, one ID a line: suspected chimeras and reads on the wrong specimen
--observations, --runs   the runs whose sequences have been counted (sequences/, and its run_list.py). List only runs that were read
--places     places.json, genera.json and accumulation.json, the data behind the Places page, and leads.json with lead-studies.json if there are any
--counted    instead of --observations and --runs: a folder that public.py made from them
--controls   control_samples.parquet and control_sequences.parquet (controls/). Then --terms needs run_roles.parquet too
--likely-errors   the table from sequences/likely_errors.py, made from the same runs. Then every whole sequence says whether it is
             probably a one-base machine error, and the pages show a second count without those
--memory     how much memory DuckDB may use, such as 8GB (else most of the machine's). What does not fit waits in OUT.work, which is deleted at the end
--segment-size   the most sequences in one search file. Building one takes about 600 bytes of memory for each, 10 GB for the usual 16.8 million

The public sequences are never all in memory at once, so there can be more of them than fit.

Needs `cargo build --release` in search/ first. OUT gets:

    manifest.json                    what the edition holds, checksums, and the questions it must answer before it is switched on
    flanks.tsv, vouchers.ITS1.seg, vouchers.ITS2.seg, samples.ITS1.seg, samples.ITS2.seg      the search
                                     (and samples.ITS2.1.seg and so on, when one file cannot hold them all)
    vouchers/                        the specimen files it was made from, for the daily update_specimens.py. Never served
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
import public
from geo import BOTTOM, COUNTRIES, HUMAN_ELSEWHERE, LEFT, RIGHT, TOP, xy
from layout import place_catalog, write_manifest
from names import center
from regions import NUMBERS
from specimens import specimens

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
# On the server the program's folder holds a copy of search/ beside this one (deploy.sh).
SEARCH = next((p for p in (os.path.join(os.path.dirname(HERE), "search"), os.path.join(REPO, "search")) if os.path.exists(p)))
sys.path.insert(0, SEARCH)
import prepare_vouchers  # noqa: E402

FLANKS = os.path.join(REPO, "sequences", "flanks-2026-12-30.tsv")
PREVIEW = [os.path.join(REPO, "preview", name) for name in ("README.md", "repeated_sequences.parquet", "repeated_counts.parquet", "runs.csv", "credits.csv")]
VOUCHER_FILES = ("voucher_sequences.parquet", "type_sequences.parquet", "linked_observations.csv")
REGIONS = {"ITS1": 1, "ITS2": 2}
VOUCHERS, SAMPLES = 0, 1
LISTED = "read_csv('{}', auto_detect = false, header = false, delim = '\t', quote = '', columns = {})"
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
create table studied (study int, reads int, region int, number int, samples int, likely_error int, primary key (study, reads desc, region, number)) without rowid;
create table sample (number integer primary key, id text unique, run text, study text, facts text);
create table study (id text primary key, facts text) without rowid;
create table record (number integer primary key, id text unique, facts text);
create table marks (region int, number int, marks int, primary key (region, number)) without rowid;
create table link (region int, number int, record int, primary key (region, number, record)) without rowid;
create index link_record on link (record);
"""

# Only in an edition made with --likely-errors: the sequences that are probably one-base machine errors, and the commoner one each is a base from.
LIKELY_ERRORS = """
create table likely_error (region int, number int, copies int, neighbour blob, neighbour_copies int, primary key (region, number)) without rowid;
"""


def rows(con, query, *args):
    """Query results as dictionaries, without the empty fields."""
    found = con.execute(query, *args)
    names = [d[0] for d in found.description]
    for row in some_at_a_time(found):
        yield {k: v for k, v in zip(names, row) if v not in (None, "") and v == v}


def some_at_a_time(found):
    """The rows of a query. All of them at once as Python's objects take many times the memory that DuckDB needs for them.
    The connection can't be asked anything else until they are all read."""
    while some := found.fetchmany(10_000):
        yield from some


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


def voucher_numbers(con, work):
    """Makes `links` and the voucher half of `numbered` from what prepare_vouchers.py left in a folder."""
    con.execute(f"create table links as select * from '{work}/links.parquet'")
    con.execute("create table numbered (id blob, region int, collection int, number bigint, open_ends int)")
    for region, r in REGIONS.items():
        pieces = LISTED.format(f"{work}/work/{region}.pieces.tsv", "{'record': 'varchar', 'open_ends': 'int', 'bases': 'varchar'}")
        con.execute(f"""insert into numbered select distinct unhex(sha256(bases)), {r}, {VOUCHERS}, l.number, p.open_ends
            from {pieces} p join links l on l.record = p.record and l.region = '{region}'""")


def sequences(con, db, a, work):
    """The two collections: voucher and type records, and the sequences found in two or more public samples."""
    prepare_vouchers.main(a.vouchers, FLANKS, f"{work}/v", a.leave_out)
    if not a.counted:
        public.main(a.observations, a.runs, f"{work}/s", a.memory)
    voucher_numbers(con, f"{work}/v")
    counted = a.counted or f"{work}/s"
    for region, r in REGIONS.items():
        shutil.copy(f"{work}/v/{region}.seg", f"{a.out}/vouchers.{region}.seg")
        con.execute(f"""copy (select lower(hex(id)), open_ends, sequence from '{counted}/sequences/*.parquet' where region = {r} order by 1)
            to '{work}/s/{region}.pieces.tsv' (header false, delimiter '\t', quote '')""")
        segments(f"{work}/s/{region}.pieces.tsv", f"{a.out}/samples.{region}.seg", f"{work}/s/{region}.numbers.tsv", a.segment_size)
        numbers = LISTED.format(f"{work}/s/{region}.numbers.tsv", "{'id': 'varchar', 'open_ends': 'int', 'number': 'bigint'}")
        con.execute(f"insert into numbered select unhex(id), {r}, {SAMPLES}, number, open_ends from {numbers}")
        os.remove(f"{work}/s/{region}.pieces.tsv")
    copy(con, db, "sequence", "select id, region, collection, number, open_ends from numbered order by all")


def reads_field(region):
    """The field of a sample's facts with its reads of a region."""
    return f"{region.lower()}_reads"


def described(con, catalog, terms, samples, regions):
    """What is known of each sample of a table, with its reads of each region from the table `totals`, in the order of their numbers."""
    reads = ", ".join(f'(select reads from totals t where t.sample = s.number and t.region = {NUMBERS[r]}) as "{reads_field(r)}"' for r in regions)
    listed = list(rows(con, f"""
        select s.number, s.id, s.run, s.study, nullif(s.study_group, s.study) as study_group, k.instrument, t.country, t.state, t.material, t.material_group, t.material_basis, t.habitat, t.habitat_basis, t.setting,
               t.host, t.host_common_name, t.host_relation, t.collected_from, t.collected_to, t.collected_precision, t.ecoregion, left(t.material_original, 110) as submitted_words,
               case when t.location_quality in {MAPPED} then t.lat end as latitude, case when t.location_quality in {MAPPED} then t.lon end as longitude,
               k.region_group, {reads}
          from {samples} s join '{catalog}/runs.parquet' k using (run) left join '{terms}/sample_terms.parquet' t on t.sample = s.biosample order by s.number"""))
    for s in listed:
        if s.pop("region_group", None) != HUMAN_ELSEWHERE and "latitude" in s:
            s["map"] = xy(s["longitude"], s["latitude"])
    return listed


def sample_row(s):
    """A sample as the table `sample` holds it."""
    return s["number"], s["id"], s["run"], s["study"], text({k: v for k, v in s.items() if k != "number"})


def studies(con, db, papers_of, catalog, samples):
    """Writes the studies of a table of samples. `papers_of` is the folder from papers/, or None when nobody has looked for their papers."""
    said = json.load(open(f"{HERE}/study_places.json"))
    papers = {}
    for p in papers_of and rows(con, f"""select l.study, l.confidence, p.title, p.authors, p.journal, p.published, p.doi, p.library_id, p.full_text_read as read
            from '{papers_of}/study_papers.parquet' l join '{papers_of}/papers.parquet' p using (paper_key)
           where p.doi is not null and l.relation in ('made the data', 'probably made the data') and l.study in (select study from {samples})
           order by l.study, case l.confidence when 'high' then 0 when 'medium' then 1 else 2 end, p.published""") or ():
        papers.setdefault(p.pop("study"), []).append(paper(p))
    for s in rows(con, f"select study as id, title, center_name as center, bioproject from '{catalog}/studies.parquet' where study in (select study from {samples}) order by 1"):
        if "center" in s:
            s["center"] = center(s["center"])
        s["papers"] = papers.get(s["id"], [])
        # Written by hand in our own words. The sentences publishers wrote are never copied here.
        s["sample_places"] = said.get(s["id"], [])
        db.execute("insert into study values (?, ?)", (s["id"], text(s)))


# Only the studies in several groups are added up again, because by_study has hundreds of millions of rows.
EACH_STUDY = """(select region, number, study, samples, reads from by_study where study not in (select study from several)
    union all select region, number, study, sum(samples)::bigint as samples, sum(reads)::bigint as reads from by_study where study in (select study from several) group by all)"""
SLICES = 32  # the sequences are counted in that many groups, one after the other, so that a group fits in memory


def count_studies(con):
    """The tables by_study and summary, from `found`. Studies of one study_group count as one, and a study whose samples are in several groups, as NEON's
    are in one for each site, counts once for each. So by_study can have several rows for a study, which EACH_STUDY joins."""
    by_study = "select region, number, study, study_group, count(*) as samples, sum(reads)::bigint as reads from found where number % {} = {} group by all"
    summary = """select region, number, sum(samples)::bigint as samples, count(distinct study_group) as studies, sum(reads)::bigint as reads
        from by_study where number % {} = {} group by all"""
    for name, query in ("by_study", by_study), ("summary", summary):
        con.execute(f"create table {name} as {query.format(1, -1)}")
        for i in range(SLICES):
            con.execute(f"insert into {name} {query.format(SLICES, i)}")
    con.execute("create table several as select study from (select distinct study, study_group from by_study) group by study having count(*) > 1")


def samples_and_studies(con, db, a, work):
    counted = a.counted or f"{work}/s"
    con.execute(f"create table samples as select * from '{counted}/samples.parquet'")
    con.execute(f"create table runs as select * from '{counted}/runs.parquet'")
    con.execute(f"create table totals as select sample, region, sum(reads)::bigint as reads from '{counted}/totals.parquet' join runs using (run) where role = 'sample' group by all")
    listed = described(con, a.catalog, a.terms, "samples", ("ITS1", "ITS2"))
    for s in listed:
        db.execute("insert into sample values (?, ?, ?, ?, ?)", sample_row(s))

    con.execute(f"""create table keyed as select key, n.region, n.number from '{counted}/sequences/*.parquet' k join numbered n using (id, region) where n.collection = {SAMPLES}""")
    con.execute(f"""create table found as select n.region, n.number, f.sample, s.study, s.study_group, f.reads
        from '{counted}/found/*.parquet' f join samples s on s.number = f.sample join keyed n using (key)""")
    copy(con, db, "found", "select region, number, sample, reads from found order by region, number, sample")
    count_studies(con)
    con.execute("create table likely_error (region int, number int, copies bigint, neighbour blob, neighbour_copies bigint)")
    if a.likely_errors:
        # The same 128 bits stand for a sequence in sequences/ and at the start of its ID here.
        con.execute(f"""insert into likely_error select n.region, n.number, e.copies, unhex(replace(e.neighbour_key::varchar, '-', '')), e.neighbour_copies
            from read_parquet('{a.likely_errors}') e join numbered n on n.region = right(e.region::varchar, 1)::int and substr(hex(n.id), 1, 32)::uuid = e.sequence_key
            where n.collection = {SAMPLES} and n.open_ends = 0""")
        db.executescript(LIKELY_ERRORS)
        copy(con, db, "likely_error", "select * from likely_error order by region, number")
    copy(con, db, "studied", f"""select f.first, b.reads, region, number, b.samples, (e.copies is not null)::int from {EACH_STUDY} b left join likely_error e using (region, number)
        join (select study, min(number) as first from samples group by study) f using (study) order by f.first, b.reads desc, region, number""")
    con.execute(f"""create table in_controls as
        select region, number, negatives, mocks from '{counted}/controls/*.parquet' join keyed using (key)""")
    copy(con, db, "summary", """select region, number, samples, studies, reads, coalesce(negatives, 0), coalesce(mocks, 0)
        from summary left join in_controls using (region, number) order by region, number""")

    studies(con, db, a.papers, a.catalog, "samples")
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

    `approximate` marks a spot whose source keeps the true one private. Specimens from countries the site doesn't cover,
    and those whose coordinates fall off the map, have no spot."""
    lon, lat, approximate = record.pop("longitude", None), record.pop("latitude", None), record.pop("approximate", False)
    if lon is not None and lat is not None and record.get("country") in COUNTRIES and (lat <= -60) == (record["country"] == "AQ"):  # or a mistyped latitude moves it to Antarctica
        x, y = xy(lon, lat)
        if LEFT <= x <= RIGHT and TOP <= y <= BOTTOM:
            record["map"] = [x, y]
            if approximate:
                record["approximate"] = True
    return record


def records(con, db, vouchers):
    specimens(con, vouchers)
    con.execute(f"""create table records as
        select row_number() over (order by id) - 1 as number, * replace (nullif(specimen, coalesce(nullif(observation, ''), id)) as specimen) from (
        select mm_id as id, 'mycomap' as source, name, genus, family, "order", state, country, observation, specimen, {RECORD_URL} as url, record_number, observed_on as collected,
               genbank_accession as genbank, flags, latitude, longitude, coordinates_obscured = 'yes' as approximate, {VALIDATED} * validated::int + {TYPE} * is_type::int + {FUNGARIUM} * coalesce(fungarium_specimen = 'yes', false)::int + {NAMED} * pilot_core::int as marks
          from '{vouchers}/voucher_sequences.parquet' join specimens s on s.id = mm_id where mm_id in (select record from links)
        union all by name
        select accession as id, 'genbank' as source, specimen, organism as name, split_part(organism, ' ', 1) as genus, country_and_place as country, genbank_url as url,
               collection_date as collected, type_status, type_category, specimen_voucher, {TYPE} * (specimen_type_decision = 'Yes')::int as marks
          from '{vouchers}/type_sequences.parquet' join specimens s on s.id = accession where accession in (select record from links))""")
    for r in rows(con, "select * from records order by number"):
        db.execute("insert into record values (?, ?, ?)", (r.pop("number"), r["id"], text(on_map(r))))
    db.executemany("insert into link values (?, ?, ?)", ((REGIONS[g], n, r) for g, n, r in some_at_a_time(con.execute(
        "select distinct region, l.number, r.number from links l join records r on r.id = l.record"))))
    # Which voucher sequences have a named or a type record at all, so that a search for the nearest need not open every record.
    db.executemany("insert into marks values (?, ?, ?)", ((REGIONS[g], n, m) for g, n, m in some_at_a_time(con.execute(
        "select region, l.number, bit_or(marks) from links l join records r on r.id = l.record group by all"))))


def keep_vouchers(out, vouchers, leave_out):
    """Puts the specimen files in the edition, for update_specimens.py to start from. The site never serves this folder."""
    os.makedirs(f"{out}/vouchers")
    for name in VOUCHER_FILES:
        shutil.copyfile(f"{vouchers}/{name}", f"{out}/vouchers/{name}")
    shutil.copyfile(leave_out, f"{out}/vouchers/leave_out.txt")


def home_genera(con, place_genera, listed):
    """Species on vouchers by genus and place, from the one file every page counts from, and the public sequences identical to a genus's vouchers.
    `listed` gives the samples in the order of their numbers, one at a time if it likes."""
    base = json.load(open(place_genera))
    country = {"US": "USA", "CA": "Canada", "MX": "Mexico"}  # any other country is one place, whatever state its samples name
    places = {name: i for i, (_, name, *_) in enumerate(base["places"])}
    names, voucher = {}, {}
    for genus, species in base["genera"].items():
        voucher[genus] = {names.setdefault(f"{genus} {n}", len(names)): [x for pair in v for x in pair] for n, v in species.items()}
    con.execute(f"""create table same as select p.region, p.number, p.id, any_value(r.genus) as genus
        from numbered p join numbered v on v.id = p.id and v.region = p.region and v.collection = {VOUCHERS} and v.open_ends = 0
        join links l on l.region = 'ITS' || v.region and l.number = v.number join records r on r.id = l.record
       where p.collection = {SAMPLES} and r.marks & {NAMED} > 0 group by all having count(distinct r.genus) = 1""")
    # Samples from the same spot are one entry, with how many there are: thousands of samples share a few hundred spots.
    spots, held, numbers, at = {}, {}, [], []
    for s in listed:
        spot = (*s.get("map", (None, None)), places.get(s.get("state"), places.get(s.get("country"), -1)))
        held[spot] = held.get(spot, 0) + 1
        numbers.append(s["number"])
        at.append(spots.setdefault(spot, len(spots)))
    con.execute("create table spots (sample int, spot int)")
    con.execute("insert into spots select unnest(?::int[]), unnest(?::int[])", [numbers, at])
    public = {}
    for genus, region, sid, studies, found in con.execute("""select genus, 'ITS' || region, lower(substr(hex(id), 1, 32)), count(distinct study_group), list_sort(list(distinct spot))
            from same join found using (region, number) join spots using (sample) group by genus, region, id order by 4 desc, 3""").fetchall():
        public.setdefault(genus, []).append([sid, region, studies, found])
    return {"places": [[p[1], country.get(p[0], p[1])] for p in base["places"]], "names": list(names),
            "samples": [[*spot, held[spot]] for spot in spots],
            "genera": {g: [voucher.get(g, {}), public.get(g, [])] for g in sorted(set(voucher) | set(public))}}


def by_source(con, tables, regions, whole, fungal=False):
    """{source: {region: whole sequences in two or more samples that some sample of the source has}}, for the regions of the table by_study. Sequences that
    two sources share count under both, so these don't add up to the total. `whole` picks the whole ones
    from the table numbered. With `fungal`, only those marked as likely fungal."""
    names = {NUMBERS[r]: r for r in regions}
    said = {}
    for source, region, n in con.execute(f"""select source, region, count(*) from (
            select distinct s.source, b.region, b.number from by_study b
              join (select study, any_value({catalog.source_of(con, f"{tables}/runs.parquet")}) as source from '{tables}/runs.parquet' r group by 1) s using (study)
              semi join (from numbered where {whole}) w on w.region = b.region and w.number = b.number
              {"semi join (from fungal where mark = 1) f on f.region = b.region and f.number = b.number" if fungal else ""}) group by all order by all""").fetchall():
        said.setdefault(source, {})[names[region]] = n
    return said


def studies_in(pairs):
    """How many studies some (study, study_group) hold, for the totals: those of one group are one, and a study in several groups, as NEON's are, is one too,
    although each of its groups counts when a sequence is looked for in several studies."""
    groups = {}
    for study, group in pairs:
        groups.setdefault(study, set()).add(group)
    return len({min(g) if len(g) == 1 else (study,) for study, g in groups.items()})


def pilot_facts(con, listed, examples, counted, likely_errors=None):
    """The samples whose sequences have been counted, for the maps and for "found in n of N"."""
    def binned(counts):
        return [[lo, hi, sum(n for k, n in counts.items() if lo <= k and (hi is None or k <= hi))] for lo, hi in BINS]

    bins, unflagged = {}, {}
    with open(f"{counted}/bins.json") as f:
        found = json.load(f)
    held = f"select count(*) from runs where role = ? and run in (select run from '{counted}/totals.parquet')"
    for region in REGIONS:
        counts = {int(k): n for k, n in found[str(REGIONS[region])].items()}
        bins[region] = binned(counts)
        if likely_errors:
            flagged = dict(con.execute("select studies, count(*) from summary join likely_error using (region, number) where region = ? group by 1", [REGIONS[region]]).fetchall())
            # A flagged sequence that is not in the edition was found in one sample, so in one study.
            everywhere = con.execute(f"select count(*) from read_parquet('{likely_errors}') where region::varchar = ?", [region]).fetchone()[0]
            flagged[1] = flagged.get(1, 0) + everywhere - sum(flagged.values())
            unflagged[region] = binned({k: n - flagged.get(k, 0) for k, n in counts.items()})
    # Never add up counts of samples or reads across the regions; these are two lists of different sequences. `complete` leaves out those that were
    # never read from end to end, as `bins` does.
    repeated = {region: con.execute("select count(*) from summary where region = ?", [r]).fetchone()[0] for region, r in REGIONS.items()}
    complete = {region: con.execute(f"""select count(*) from summary s semi join (from numbered where collection = {SAMPLES} and open_ends = 0) n
        on n.region = s.region and n.number = s.number where s.region = ?""", [r]).fetchone()[0] for region, r in REGIONS.items()}
    return {"runs": len(listed), "repeated": repeated, "complete": complete, "samples": [[*s.get("map", [None, None]), s.get("material_group"), s.get("habitat"), s.get("its1_reads", 0), s.get("its2_reads", 0)] for s in listed],
            "studies": studies_in((s["study"], s.get("study_group", s["study"])) for s in listed), "bins": bins, **({"unflagged": unflagged} if unflagged else {}), "examples": examples,
            "negatives": con.execute(held, ["negative"]).fetchone()[0],
            "mocks": con.execute(held, ["mock"]).fetchone()[0]}


def of_example(db, x):
    """How many samples and studies an example of examples.json was found in, or None."""
    first, last = (bytes.fromhex(x["id"] + end * 32) for end in "0f")
    return db.execute("select samples, studies from sequence join summary using (region, number) where id between ? and ? and collection = ?", (first, last, SAMPLES)).fetchone()


def main(a):
    if os.path.exists(a.out):
        sys.exit(f"{a.out} exists. An edition is never changed: choose a new folder.")
    # What the last steps read, looked for before hours of work.
    read = [FLANKS, *PREVIEW, a.leave_out, *(f"{a.places}/{n}.json" for n in ("places", "genera", "accumulation")), *(f"{a.catalog}/{n}.parquet" for n in ("runs", "studies", "sample_units")),
            *(f"{a.terms}/{n}.parquet" for n in ("sample_terms", "run_roles")), *(f"{a.vouchers}/{n}" for n in VOUCHER_FILES)]
    if missing := [f for f in read if not os.path.exists(f)]:
        sys.exit(f"missing: {', '.join(missing)}")
    work = a.out + ".work"
    shutil.rmtree(work, ignore_errors=True)
    for d in ("v", "s", "t"):
        os.makedirs(f"{work}/{d}")
    for d in ("pages", "downloads"):
        os.makedirs(f"{a.out}/{d}")
    shutil.copy(FLANKS, f"{a.out}/flanks.tsv")
    con, db = public.connect(f"{work}/build.duckdb", a.memory), sqlite3.connect(f"{a.out}/datamine.sqlite")
    db.executescript("pragma journal_mode = off; pragma synchronous = off;" + SCHEMA)
    sequences(con, db, a, work)
    listed = samples_and_studies(con, db, a, work)
    records(con, db, a.vouchers)
    examples = json.load(open(f"{HERE}/examples.json"))
    for x in examples:
        if not of_example(db, x):
            sys.exit(f"example {x['id']} is not in this edition: choose another in examples.json")
    pages = f"{a.out}/pages"
    catalog.dump(f"{pages}/pilot.json", pilot_facts(con, listed, examples, a.counted or f"{work}/s", a.likely_errors)
                 | {"sources": by_source(con, a.catalog, REGIONS, f"collection = {SAMPLES} and open_ends = 0")})
    catalog.dump(f"{pages}/names.json", home_genera(con, f"{a.places}/genera.json", listed))
    shutil.copy(f"{HERE}/land.json", pages)
    for source, target in (("places.json", "places.json"), ("genera.json", "place-genera.json"), ("accumulation.json", "accumulation.json")):
        shutil.copy(f"{a.places}/{source}", f"{pages}/{target}")
    for name in ("leads.json", "lead-studies.json"):
        if os.path.exists(f"{a.places}/{name}"):
            shutil.copy(f"{a.places}/{name}", f"{pages}/{name}")
    for name, folder in (("runs", a.catalog), ("studies", a.catalog), ("sample_units", a.catalog), ("sample_terms", a.terms)):
        os.symlink(os.path.abspath(f"{folder}/{name}.parquet"), f"{work}/t/{name}.parquet")
    catalog.main(f"{work}/t", f"{work}/c")
    place_catalog(f"{work}/c", a.out)
    for path in PREVIEW:
        shutil.copy(path, f"{a.out}/downloads/preview-{os.path.basename(path)}")
    db.commit()
    db.execute("analyze")
    counts = {t: db.execute(f"select count(*) from {t}").fetchone()[0] for t in ("sequence", "summary", "found", "studied", "sample", "study", "record", "link")}
    checks = [{"id": x["id"], **dict(zip(("samples", "studies"), of_example(db, x)))} for x in examples]
    db.close()
    if a.controls:
        controls.controls(a.out, f"{work}/t", f"{a.terms}/run_roles.parquet", a.controls)
    keep_vouchers(a.out, a.vouchers, a.leave_out)
    write_manifest(a.out, a.name, counts, checks)
    shutil.rmtree(work)
    print(json.dumps(counts))


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    for x in ("out", "name", "catalog", "terms", "papers", "vouchers", "leave-out", "places"):
        p.add_argument(f"--{x}", required=True)
    p.add_argument("--observations")
    p.add_argument("--runs")
    p.add_argument("--counted")
    p.add_argument("--controls")
    p.add_argument("--likely-errors")
    p.add_argument("--memory")
    p.add_argument("--segment-size", type=int, default=SEGMENT)
    a = p.parse_args()
    if not a.counted and not (a.observations and a.runs):
        p.error("give --observations and --runs, or --counted")
    main(a)
