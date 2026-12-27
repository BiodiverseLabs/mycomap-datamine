"""MycoMap's public specimens as a source of their own, beside the archives: its counts, and two files to download. Used by update_specimens.py.

pages/mycomap.json                      the counts
downloads/mycomap-sequences.tsv.gz      each sequence, by its MycoMap number, with the DM numbers of its ITS1 and ITS2
downloads/mycomap-its1-its2.tsv.gz      each ITS1 and ITS2 read in one consensus, with how many specimens have them. The server works out the same
                                        for the pages (site/server/src/edition/linked.rs)

A DM number is counted here if it was read from end to end. It is "nowhere else" if it is not among the public sequences of the edition,
which leave out those with a single read, and on none of GenBank's records: all of them if the edition has them (from_genbank.py), or else its types.
Links are of validated specimens, without what is flagged as non-target or as on the wrong specimen. They are never chained.
"""
import contextlib
import itertools
import json
import os
import sqlite3
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))  # python -I leaves it out
import build  # noqa: E402
import catalog  # noqa: E402
from voucher_files import SOMETHING_ELSE  # noqa: E402

MADE = ("downloads/mycomap-sequences.tsv.gz", "downloads/mycomap-its1-its2.tsv.gz")
ROWS = 50_000


def same_samples(old, new):
    return all(os.path.exists(f"{old}/{n}") == os.path.exists(f"{new}/{n}") and (not os.path.exists(f"{old}/{n}") or os.path.samefile(f"{old}/{n}", f"{new}/{n}")) for n in ("datamine.sqlite", "one_sample.sqlite"))


def in_public(con, samples, own, old=None):
    """The table in_samples: for each whole DM number of MycoMap's, whether a public sample has it. It is kept in specimens.sqlite (`own`), because
    looking up a quarter of a million sequences in a file far larger than the memory takes minutes: the next day only the new ones are looked up,
    unless the samples changed (`old` is the edition before, if its samples are the same)."""
    con.execute("create table in_samples (id blob, region int, found bool)")
    if old and os.path.exists(f"{old}/specimens.sqlite"):
        before = sqlite3.connect(f"file:{old}/specimens.sqlite?immutable=1", uri=True)
        if before.execute("select 1 from sqlite_master where name = 'in_samples'").fetchone():
            rows = before.execute("select id, region, found from in_samples")
            while some := rows.fetchmany(ROWS):
                con.execute("insert into in_samples select unnest(?::blob[]), unnest(?::int[]), unnest(?::bool[])", [list(x) for x in zip(*some)])
        before.close()
        con.execute("delete from in_samples where (id, region) not in (select (id, region) from mycomap_whole)")
    new = con.execute("select distinct id, region from mycomap_whole where (id, region) not in (select (id, region) from in_samples) order by 1, 2").fetchall()
    has = lambda sid, region: samples.execute(f"select 1 from sequence where id = ? and region = ? and collection = {build.SAMPLES} limit 1", (sid, region)).fetchone() is not None
    looked_up = ((sid, region, has(sid, region)) for sid, region in new)
    while some := list(itertools.islice(looked_up, ROWS)):
        con.execute("insert into in_samples select unnest(?::blob[]), unnest(?::int[]), unnest(?::bool[])", [list(x) for x in zip(*some)])
    own.execute("create table in_samples (id blob, region int, found int, primary key (id, region)) without rowid")
    build.copy(con, own, "in_samples", "select id, region, found::int from in_samples order by 1, 2")


def main(con, edition, work, samples, own, old=None):
    """`con` holds the tables links, numbered and records, as build.py left them there, and `work` what prepare_vouchers.py wrote. `samples` answers for the public sequences."""
    con.execute(f"""create table mycomap_pieces as select distinct r.id as record, n.region, n.id, l.open_ends, r.specimen
        from links l join (select * replace (coalesce(specimen, nullif(observation, ''), id) as specimen) from records where source = 'mycomap') r on r.id = l.record
        join numbered n on n.collection = {build.VOUCHERS} and l.region = 'ITS' || n.region and n.number = l.number and n.open_ends = l.open_ends""")
    con.execute("create view mycomap_whole as select * from mycomap_pieces where open_ends = 0")
    in_public(con, samples, own, old if old and same_samples(old, edition) else None)
    con.execute(f"""create table counted as select id as record, coalesce(specimen, nullif(observation, ''), id) as specimen, coalesce(flags, '') as flags,
        marks & {build.VALIDATED} > 0 and not regexp_matches(lower(coalesce(flags, '')), '{SOMETHING_ELSE}') as counts from records where source = 'mycomap'""")
    con.execute("""create table linked as select a.id as its1, b.id as its2, record, a.specimen from mycomap_whole a join mycomap_whole b using (record) join counted using (record)
        where a.region = 1 and b.region = 2 and counts""")

    os.makedirs(f"{edition}/downloads", exist_ok=True)
    for name in MADE:
        if os.path.exists(f"{edition}/{name}"):
            os.remove(f"{edition}/{name}")  # it may be a hard link to the old edition's
    dm = lambda column: f"'DM' || lower(substr(hex({column}), 1, 12))"
    piece = lambda n: f"""string_agg({dm('p.id')}, ' ' order by p.id) filter (p.region = {n}) as "ITS{n}", string_agg(case p.open_ends when 0 then 'yes' else 'no' end, ' ' order by p.id) filter (p.region = {n}) as "ITS{n}_whole\""""
    form = "(format csv, delimiter '\t', header true, quote '', escape '', compression gzip)"
    plain = lambda column: f"regexp_replace({column}, '[\\t\\r\\n]+', ' ', 'g')"
    con.execute(f"""copy (select r.id as mm_id, 'https://mycomap.org/sequences/' || substr(r.id, 3) as mycomap_url, any_value(c.specimen) as specimen, any_value({plain('r.url')}) as specimen_url,
            any_value({plain('r.name')}) as name, case when any_value(r.marks) & {build.VALIDATED} > 0 then 'yes' else 'no' end as validated, any_value({plain('c.flags')}) as flags, {piece(1)}, {piece(2)}
          from records r join counted c on c.record = r.id join mycomap_pieces p on p.record = r.id group by r.id order by substr(r.id, 3)::bigint) to '{edition}/{MADE[0]}' {form}""")
    con.execute(f"""copy (with one as (select its1, count(distinct specimen) as n from linked group by 1), two as (select its2, count(distinct specimen) as n from linked group by 1)
          select {dm('its1')} as "ITS1", {dm('its2')} as "ITS2", count(distinct specimen) as specimens, any_value(one.n) as specimens_with_ITS1, any_value(two.n) as specimens_with_ITS2,
                 count(distinct record) as sequences, string_agg(distinct record, ' ' order by record) as mm_ids
            from linked join one using (its1) join two using (its2) group by its1, its2 order by specimens desc, its1, its2) to '{edition}/{MADE[1]}' {form}""")
    # Consensus sequences with letters such as R or Y are not one real copy, so their links are also counted apart.
    con.execute("create table mixed (id blob)")
    for region in build.REGIONS:
        pieces = build.LISTED.format(f"{work}/work/{region}.pieces.tsv", "{'record': 'varchar', 'open_ends': 'int', 'bases': 'varchar'}")
        con.execute(f"insert into mixed select distinct unhex(sha256(bases)) from {pieces} where regexp_matches(bases, '[^ACGT]')")
    con.execute("create table on_genbank (id blob, region int)")
    if os.path.exists(f"{edition}/genbank.sqlite"):
        with contextlib.closing(sqlite3.connect(f"file:{edition}/genbank.sqlite?immutable=1", uri=True)) as gb:
            asked = con.execute("select id, region from in_samples where not found order by 1, 2").fetchall()
            has = [(sid, region) for sid, region in asked if gb.execute("select 1 from sequence where id = ? and region = ? and open_ends = 0", (sid, region)).fetchone()]
        if has:
            con.execute("insert into on_genbank select unnest(?::blob[]), unnest(?::int[])", [list(x) for x in zip(*has)])
    one = lambda query: con.execute(query).fetchone()
    regions = {region: dict(zip(("sequences", "nowhere_else"), one(f"""select count(*), count(*) filter (not found and id not in (select id from on_genbank where region = {r}) and id not in (
            select n.id from links l join numbered n on n.region = {r} and n.collection = {build.VOUCHERS} and l.region = '{region}' and n.number = l.number join records t on t.id = l.record where t.source = 'genbank' and l.open_ends = 0))
          from in_samples where region = {r}"""))) for region, r in build.REGIONS.items()}
    made = {
        "sequences": one("select count(distinct record) from mycomap_pieces")[0], "specimens": one("select count(distinct specimen) from mycomap_pieces")[0],
        "validated_specimens": one("select count(distinct specimen) from mycomap_pieces join counted using (record, specimen) where counts")[0], "regions": regions,
        "links": dict(zip(("pairs", "unmixed_pairs", "specimens"), one("""select count(distinct (its1, its2)), count(distinct (its1, its2)) filter (its1 not in (from mixed) and its2 not in (from mixed)),
            count(distinct specimen) from linked"""))),
    }
    if os.path.exists(f"{edition}/genbank.sqlite"):
        made["all_of_genbank"] = True
    return made


def write(edition, made):
    path = f"{edition}/pages/mycomap.json"
    if os.path.exists(path):
        os.remove(path)
    catalog.dump(path, made)
    return json.dumps(made)
