"""What each NEON sample holds, so that the page /neon can count by site, plot, soil layer, season and year.

    python neon.py make --counted DIR --catalog DIR --names DIR --genera FILE --likely-errors FILE OUT [--leave-out FILE] [--memory 40GB]
    python neon.py add EDITION OUT NEW             # a new edition with it, in the folder NEW

--counted        what public.py made: samples, runs and totals (parquet), sequences/ and found/
--catalog        runs.parquet of the same edition, whose sample names and dates say where and when each sample was taken
--names          what sequences/closest_names.py made: named, other, groups and group_sample (parquet)
--genera         genera.json, the species on MycoMap's specimens (the same file build.py takes)
--likely-errors  the table from sequences/likely_errors.py
--leave-out      a list of names (JSON) that rest on wrong reference records

A sample's name says the rest: SITE_plot-M or -O (mineral or organic layer) for soil, and the surface for stream beds. The site is taken from the place that
NEON gave, because two names carry another site's code.

OUT gets index.json, and for "names" and "sequences" three columns (server/src/edition/neon.rs reads them):

    names.at.u32        where each sample's rows start, and where the last one's end
    names.what.u32      which name, by its place in index.json
    names.share.u8      2 if it has 1% of the sample's ITS reads or more, 1 if 0.1% or more, 0 below that

Names follow the rules of the Places page (place_names.py): 99.2% alike or more, one name is one species, and a tie between names counts once. The sequences are
those that are no likely one-base error and have 0.1% of the reads or more in at least three samples (COMMON); a list of all of them would mostly hold
sequences of one or two samples, which say nothing about a season or a layer.
"""
import argparse
import json
import os
import shutil
import sqlite3
import sys
import tempfile
from collections import defaultdict

import duckdb
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)  # python -I leaves it out
import place_names  # noqa: E402
from catalog import SURFACES  # noqa: E402
from geo import xy  # noqa: E402
from layout import write_manifest  # noqa: E402
from names import plain  # noqa: E402
from refresh import link  # noqa: E402

KINDS = {"NEON-DP1.10108.001": "soil", "NEON-DP1.20280.001": "bed", "NEON-DP1.20282.001": "water"}
LAYERS = {"M": "mineral", "O": "organic"}
COMMON = 3
SHARE = "case when f.reads >= 0.01 * n.reads then 2 when f.reads >= 0.001 * n.reads then 1 else 0 end"


def samples(con, counted, catalog):
    """The table `neon`: each NEON sample with a place in the list from 0, and what its name says."""
    con.execute(f"""create table neon as
        with reads as (select u.sample as number, sum(t.reads)::bigint as reads from '{counted}/totals.parquet' t join '{counted}/runs.parquet' u using (run) where u.sample is not null group by 1)
        select (row_number() over (order by s.number) - 1)::int as i, s.number, s.id, s.study, coalesce(d.reads, 0) as reads, r.sample_name as name, r.collection_date[:10] as collected,
               regexp_extract(r.geo_text, '^NEON site ([A-Z]{{4}})$', 1) as site, regexp_extract(r.sample_name, '^[A-Z]{{4}}_([0-9]+)-[MO]-', 1) as plot, regexp_extract(r.sample_name, '^[A-Z]{{4}}_[0-9]+-([MO])-', 1) as layer,
               regexp_extract(r.sample_name, '[.]({"|".join(SURFACES)})[.]', 1) as surface, regexp_extract(r.sample_name, '^[A-Z]{{4}}[.]([A-Z][A-Z0-9])[.]', 1) as spot
          from '{counted}/samples.parquet' s join '{catalog}/runs.parquet' r using (run) left join reads d using (number) where s.study like 'NEON-%'""")
    known = json.load(open(f"{HERE}/neon_sites.json"))
    listed, used = [], set()
    for sid, study, reads, collected, site, plot, layer, surface, spot in con.execute("select id, study, reads, collected, site, plot, layer, surface, spot from neon order by i").fetchall():
        if study not in KINDS or site not in known or not collected:
            sys.exit(f"{sid} of {study} has no known kind, site or date")
        used.add(site)
        listed.append([sid, KINDS[study], site, plot, LAYERS.get(layer, ""), SURFACES.get(surface, ""), spot if study.endswith("20282.001") else "", collected, reads])
    return {s: [*known[s], *xy(known[s][3], known[s][2])] for s in sorted(used)}, listed  # name, state, latitude, longitude, and its place on the maps


def column(path, values, kind):
    np.asarray(values, dtype=kind).tofile(path)


def write(con, out, kind, table, how_many):
    """Writes the columns of a table (i, what, share)."""
    got = con.execute(f"select i, what, share from {table} order by i, what").fetchnumpy()
    column(f"{out}/{kind}.at.u32", np.concatenate([[0], np.cumsum(np.bincount(got["i"], minlength=how_many))]), "<u4")
    column(f"{out}/{kind}.what.u32", got["what"], "<u4")
    column(f"{out}/{kind}.share.u8", got["share"], "u1")


def species(con, matched, genera, out, how_many, wrong):
    """The names found in NEON's samples. Returns [name, source, samples that may hold another species instead, the ID and region of its commonest sequence]."""
    base = place_names.merged(json.load(open(genera)))
    specimens = defaultdict(int)
    for genus, of in base["genera"].items():
        for name, held in of.items():
            specimens[f"{genus} {name}"] += sum(n for _, n in held)
    con.execute(f"create table held as select g, n.i, f.reads from '{matched}/group_sample.parquet' f join neon n on n.number = f.sample")
    names, sources = {}, {}
    for g, tier, called in con.execute(f"select g, tier, names from '{matched}/groups.parquet' where g in (select g from held)").fetchall():
        names[g] = sorted({f"{n.split(' ')[0]} {plain(n.partition(' ')[2])}" for n in called})
        sources[g] = place_names.SOURCES.index(tier)
    got = con.execute("select g, i from held order by g, i").fetchnumpy()
    numbers, starts = np.unique(got["g"], return_index=True)
    groups = {int(g): (names[g], held) for g, held in zip(numbers, np.split(np.asarray(got["i"]), starts[1:]))}
    given = {g: name for g, name in place_names.share_out(groups, specimens).items() if name not in wrong}
    of = defaultdict(list)
    for g, name in given.items():
        of[name].append(g)
    order = sorted(of)
    con.execute("create table called (g int, what int)")
    con.executemany("insert into called values (?, ?)", [(g, w) for w, name in enumerate(order) for g in of[name]])
    con.execute(f"""create table names as select f.i, f.what, {SHARE} as share from (select i, what, sum(reads) as reads from held join called using (g) group by all) f join neon n using (i)""")
    write(con, out, "names", "names", how_many)
    top = {w: (k.hex, region) for w, k, region in con.execute(f"""select what, arg_max(k, samples), arg_max(region, samples)
        from '{matched}/named.parquet' join '{matched}/groups.parquet' using (tier, names) join called using (g) where not nonfungal group by what""").fetchall()}
    listed = []
    for w, name in enumerate(order):
        sure = place_names.union([groups[g][1] for g in of[name] if len(groups[g][0]) == 1])
        unsure = np.setdiff1d(place_names.union([groups[g][1] for g in of[name]]), sure, assume_unique=True)
        listed.append([name, min(sources[g] for g in of[name]), len(unsure), *top[w]])
    return listed


def sequences(con, counted, matched, likely_errors, out, how_many, wrong):
    """The sequences that are common in some samples. Returns [ID, region, name, identity to it in percent, source or 3 for a nearest relative that is too far]."""
    con.execute(f"create table found as select f.key, n.i, f.reads from '{counted}/found/*.parquet' f join neon n on n.number = f.sample")
    con.execute(f"create table common as select key from found f join neon n using (i) where f.reads >= 0.001 * n.reads group by key having count(*) >= {COMMON}")
    con.execute(f"create table picked as select key, region, id, left(lower(hex(id)), 32)::uuid as k from '{counted}/sequences/*.parquet' where key in (from common) and open_ends = 0")
    con.execute(f"create table bad as select sequence_key as k, substr(region::varchar, 4)::int as region from '{likely_errors}' where sequence_key in (select k from picked)")
    con.execute("create table kept as select (row_number() over (order by id, region) - 1)::int as what, key, region, id from picked anti join bad using (k, region)")
    con.execute(f"create table sequences as select f.i, k.what, {SHARE} as share from found f join kept k using (key) join neon n using (i)")
    write(con, out, "sequences", "sequences", how_many)
    percent = "floor(1000 - 1000.0 * edits / scored) / 10"
    known = f"select key, names, {percent} as alike, tier from '{matched}/named.parquet' where not nonfungal and key in (select key from kept)"
    if os.path.exists(f"{matched}/other.parquet"):
        known += f" union all select key, [name], {percent}, 'N' from '{matched}/other.parquet' where key in (select key from kept)"
    listed = []
    for sid, region, names, alike, tier in con.execute(f"select id, region, names, alike, tier from kept left join ({known}) using (key) order by what").fetchall():
        names = sorted({f"{n.split(' ')[0]} {plain(n.partition(' ')[2])}".strip() for n in names or []} - wrong)
        listed.append([sid.hex()[:32], region, *([names, alike, "MTUN".index(tier)] if names else [[], None, None])])
    return listed


def make(a):
    con = duckdb.connect(f"{a.out}.duckdb")
    con.execute(f"set temp_directory = '{a.out}.tmp'; set preserve_insertion_order = false")
    if a.memory:
        con.execute(f"set memory_limit = '{a.memory}'")
    os.makedirs(a.out)
    sites, listed = samples(con, a.counted, a.catalog)
    wrong = set(json.load(open(a.leave_out))) if a.leave_out else set()
    index = {"format": 1, "sites": sites, "samples": listed, "names": species(con, a.names, a.genera, a.out, len(listed), wrong),
             "sequences": sequences(con, a.counted, a.names, a.likely_errors, a.out, len(listed), wrong)}
    with open(f"{a.out}/index.json", "w") as f:
        json.dump(index, f, ensure_ascii=False, separators=(",", ":"))
    con.close()
    os.remove(f"{a.out}.duckdb")
    print(f"{len(listed):,} samples of {len(sites)} sites, {len(index['names']):,} names, {len(index['sequences']):,} sequences")


def add(edition, made, target):
    """Makes the new edition in the folder `target`, whose name is the edition's."""
    if os.path.exists(target):
        sys.exit(f"{target} exists")
    edition, target = os.path.realpath(edition), os.path.abspath(target)
    with open(f"{made}/index.json") as f:
        index = json.load(f)
    db = sqlite3.connect(f"file:{edition}/datamine.sqlite?immutable=1", uri=True)
    lost = sum(db.execute("select 1 from sample where id = ?", [s[0]]).fetchone() is None for s in index["samples"])
    held = db.execute("select count(*) from sample where study like 'NEON-%'").fetchone()[0]
    ids = [(k := bytes.fromhex(s[0]), s[1]) and (k + b"\0" * 16, k + b"\xff" * 16, s[1]) for s in index["sequences"][:place_names.COMPARED]]
    gone = sum(db.execute("select 1 from sequence where id between ? and ? and region = ?", x).fetchone() is None for x in ids)
    if lost or gone or held != len(index["samples"]):
        sys.exit(f"the edition has {held} NEON samples and this {len(index['samples'])}, of which it lacks {lost}; it also lacks {gone} of {len(ids)} sequences: they were counted from other runs; nothing changed")
    with open(f"{edition}/manifest.json") as f:
        old = json.load(f)
    with tempfile.TemporaryDirectory(dir=os.path.dirname(target), prefix=".neon-") as work:
        new = f"{work}/edition"
        link(edition, new)
        shutil.rmtree(f"{new}/neon", ignore_errors=True)  # hard links to the old edition's files: never write into them
        shutil.copytree(made, f"{new}/neon", copy_function=shutil.copyfile)
        write_manifest(new, os.path.basename(target), old["counts"], old["checks"], old.get("catalog", old["edition"]), old.get("specimens"), old.get("changes_after"), edition)
        os.rename(new, target)
    print(f"made {target}")


if __name__ == "__main__":
    if len(sys.argv) == 5 and sys.argv[1] == "add":
        add(*sys.argv[2:])
    else:
        p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
        p.add_argument("command", choices=["make"])
        for x in ("counted", "catalog", "names", "genera", "likely-errors"):
            p.add_argument(f"--{x}", required=True)
        p.add_argument("--leave-out")
        p.add_argument("--memory")
        p.add_argument("out")
        make(p.parse_args())
