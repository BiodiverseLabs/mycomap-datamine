"""Adds 18S and 28S to a finished edition of ITS, as a new edition. What the old one says of ITS stays as it is.

    python loci.py EDITION NEW --counted DIR --runs runs.csv --its-runs runs.csv --catalog DIR --its-catalog DIR --windows windows.tsv
                        [--fungal DIR] [--papers DIR] [--memory 8GB]

--counted    what public.py made from the windows of 18S and 28S (sequences/windows.py)
--runs       the list of runs it was made from, and --its-runs the one the edition's ITS was made from (sequences/run_list.py)
--catalog    runs.parquet, studies.parquet and sample_units.parquet from loci/details.py, and sample_terms.parquet and run_roles.parquet made from them (terms/clean.py)
--its-catalog   the same five tables of ITS, as a weekly catalog release has them, for the Studies and Places pages and the totals
--windows    where the windows begin and end, the list the reads were cut with
--fungal     marks/ from sequences/fungal_marks.py: which of the sequences are nearest to a named fungus
--papers     papers.parquet and study_papers.parquet, if someone looked for the papers of these studies

A sample read for ITS and for another gene is one sample: it keeps its number, and its facts gain the reads of the other regions. It is the same one if
both lists of runs give it the same name in the same study. New samples are numbered on from the old ones. Samples with no read of any window are left
out, as are regions nested in another from every sum (regions.py).

The new edition has a datamine.sqlite of its own, which needs as much room as the old one, and shares every other file. It keeps the tables of
--catalog in loci/, so that the weekly refresh.py can list these studies too. The site never serves that folder.
"""
import argparse
import json
import os
import shutil
import sqlite3
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)  # python -I leaves it out
import build  # noqa: E402
import catalog  # noqa: E402
import places  # noqa: E402
import public  # noqa: E402
from layout import place_catalog, write_manifest  # noqa: E402
from refresh import link  # noqa: E402
from regions import ITS, NUMBERS, REGIONS  # noqa: E402

WINDOWS = [r for r in REGIONS if r not in ITS]
TABLES = ("runs", "studies", "sample_units", "sample_terms", "run_roles")
MARKS = ("fungal", "unclear", "not_fungal")  # 1, 2 and 3 in sequences/fungal_marks.py
FUNGAL = "create table fungal (region int, number int, mark int, primary key (region, number)) without rowid;"
SAMPLE_ROLES = "coalesce(nullif(control_role, ''), 'sample') = 'sample'"


SHORTEST = 50  # bases, what a search on the site takes (SHORTEST in server/src/edition.rs)


def same_samples(con, db, counted, runs, its_runs):
    """Table samples: those read for a window, each with its number in the new edition. `old` says whether the edition had it already."""
    con.execute("create table had (number int, id varchar, run varchar, study varchar, study_group varchar)")
    listed = db.execute("select number, id, run, study, coalesce(json_extract(facts, '$.study_group'), study) from sample").fetchall()
    con.execute("insert into had select unnest(?::int[]), unnest(?::varchar[]), unnest(?::varchar[]), unnest(?::varchar[]), unnest(?::varchar[])", [list(c) for c in zip(*listed)])
    con.execute(f"create table counted_runs as select * from '{counted}/runs.parquet'")
    con.execute(f"create table reads_of as select sample, region, sum(reads)::bigint as reads from '{counted}/totals.parquet' join counted_runs using (run) where role = 'sample' group by all")
    # An edition knows a sample by its first run, and the list of runs gives that run's sample its name.
    con.execute(f"""create table matched as
        with a as (select sample, study, min(run) as run from read_csv('{runs}', all_varchar = true) where {SAMPLE_ROLES} group by all),
        b as (select sample, study, min(run) as run from read_csv('{its_runs}', all_varchar = true) where {SAMPLE_ROLES} group by all)
        select s.number as was, h.number from '{counted}/samples.parquet' s join a on a.run = s.run join b on b.sample = a.sample and b.study = a.study join had h on h.run = b.run and h.study = b.study""")
    if con.execute("select count(*) - count(distinct was), count(*) - count(distinct number) from matched").fetchone() != (0, 0):
        sys.exit("one sample matches several: the lists of runs do not fit the edition")
    con.execute(f"""create table samples as
        with s as (select s.* from '{counted}/samples.parquet' s where number in (select sample from reads_of)),
        fresh as (select number as was, (select max(number) from had) + row_number() over (order by id) as number from s where number not in (select was from matched))
        select coalesce(m.number, f.number)::int as number, m.number is not null as old, s.number as was,
               case when s.id in (select id from had) then s.run else s.id end as id, s.run, s.study, coalesce(g.study_group, s.study_group) as study_group, s.biosample
          from s left join matched m on m.was = s.number left join fresh f on f.was = s.number left join (select distinct study, study_group from had) g on g.study = s.study""")
    con.execute("create table totals as select s.number as sample, region, reads from reads_of r join samples s on s.was = r.sample")


def sequences(con, db, counted, out, work, most):
    """The search files of the windows, and the sequences and what counts them in the edition's tables."""
    con.execute("create table numbered (id blob, region int, number bigint, open_ends int)")
    held = [r for (r,) in con.execute(f"select distinct region from '{counted}/sequences/*.parquet' order by 1").fetchall()]
    names = {NUMBERS[r]: r for r in WINDOWS}
    if not set(held) <= set(names):
        sys.exit(f"{counted} holds regions that are not windows of 18S or 28S")
    for r in held:
        pieces = f"{work}/{names[r]}.tsv"
        con.execute(f"""copy (select lower(hex(id)), open_ends, sequence from '{counted}/sequences/*.parquet' where region = {r} order by 1) to '{pieces}'
            (header false, delimiter '\t', quote '')""")
        build.segments(pieces, f"{out}/samples.{names[r]}.seg", f"{pieces}.numbers", most)
        numbers = build.LISTED.format(f"{pieces}.numbers", "{'id': 'varchar', 'open_ends': 'int', 'number': 'bigint'}")
        con.execute(f"insert into numbered select unhex(id), {r}, number, open_ends from {numbers}")
        os.remove(pieces)
        os.remove(f"{pieces}.numbers")
    build.copy(con, db, "sequence", f"select id, region, {build.SAMPLES}, number, open_ends from numbered order by id, region")
    con.execute(f"create table keyed as select key, n.region, n.number from '{counted}/sequences/*.parquet' k join numbered n using (id, region)")
    con.execute(f"""create table found as select n.region, n.number, s.number as sample, s.study, s.study_group, f.reads
        from '{counted}/found/*.parquet' f join samples s on s.was = f.sample join keyed n using (key)""")
    build.copy(con, db, "found", "select region, number, sample, reads from found order by region, number, sample")
    con.execute("create table by_study as select region, number, study, any_value(study_group) as study_group, count(*) as samples, sum(reads)::bigint as reads from found group by all")
    # A study goes by the number of its first sample, which it keeps if the edition had it.
    build.copy(con, db, "studied", """select f.first, reads, region, b.number, samples, 0 from by_study b
        join (select study, min(number) as first from (select study, number from had union all select study, number from samples) group by study) f using (study)
        order by f.first, reads desc, region, b.number""")
    con.execute("""create table summary as
        select region, number, sum(samples)::bigint as samples, count(distinct study_group) as studies, sum(reads)::bigint as reads from by_study group by all""")
    con.execute(f"create table in_controls as select region, number, negatives, mocks from '{counted}/controls/*.parquet' join keyed using (key)")
    build.copy(con, db, "summary", """select region, number, samples, studies, reads, coalesce(negatives, 0), coalesce(mocks, 0)
        from summary left join in_controls using (region, number) order by region, number""")
    return [names[r] for r in held]


def marks(con, db, counted, folder):
    """Says of each whole sequence whether it is nearest to a fungus. Every one has to have been looked at."""
    con.execute(f"create table fungal as select k.region, k.number, m.mark from read_parquet('{folder}/*.parquet') m join keyed k using (key)")
    whole, marked = con.execute("select (select count(*) from numbered where open_ends = 0), (select count(*) from fungal semi join (from numbered where open_ends = 0) using (region, number))").fetchone()
    if whole != marked:
        sys.exit(f"{folder} marks {marked:,} of {whole:,} whole sequences: it was made from other counts, or is not finished")
    db.execute(FUNGAL)
    build.copy(con, db, "fungal", "select region, number, mark from fungal order by region, number")


def describe(con, db, tables, papers):
    """Writes the new samples and studies, and adds the reads of the windows to the facts of the samples there already."""
    listed = build.described(con, tables, tables, "samples", WINDOWS)
    if len(listed) != (n := con.execute("select count(*) from samples").fetchone()[0]):
        sys.exit(f"{tables} describes {len(listed):,} of {n:,} samples")
    old = {n for (n,) in con.execute("select number from samples where old").fetchall()}
    fields = [build.reads_field(r) for r in WINDOWS]
    for s in listed:
        if s["number"] in old:
            facts = json.loads(db.execute("select facts from sample where number = ?", [s["number"]]).fetchone()[0])
            facts |= {f: s[f] for f in fields if f in s}
            db.execute("update sample set facts = ? where number = ?", (build.text(facts), s["number"]))
        else:
            db.execute("insert into sample values (?, ?, ?, ?, ?)", build.sample_row(s))
    con.execute("create table new_studies as select distinct study from samples where study not in (select study from had)")
    build.studies(con, db, papers, tables, "new_studies")
    return listed


def totals(con, counted, before, held, listed, fungal, tables):
    """pages/pilot.json with the windows beside ITS1 and ITS2. Its lists of regions say nothing of ITS that they did not say before."""
    with open(f"{counted}/bins.json") as f:
        bins = json.load(f)
    said = json.loads(json.dumps(before))
    number = {r: NUMBERS[r] for r in held}
    for region, r in number.items():
        counts = {int(k): n for k, n in bins[str(r)].items()}
        said["bins"][region] = [[lo, hi, sum(n for k, n in counts.items() if lo <= k and (hi is None or k <= hi))] for lo, hi in build.BINS]
        said["repeated"][region] = con.execute("select count(*) from summary where region = ?", [r]).fetchone()[0]
        said.setdefault("complete", {})[region] = con.execute("select count(*) from numbered where region = ? and open_ends = 0", [r]).fetchone()[0]
        said.setdefault("controls", {})[region] = dict(zip(("negatives", "mocks"), con.execute(f"""select count(distinct run) filter (role = 'negative'), count(distinct run) filter (role = 'mock')
            from counted_runs join '{counted}/totals.parquet' using (run) where region = ?""", [r]).fetchone()))
        if fungal:
            said.setdefault("fungal", {})[region] = dict(zip(MARKS, con.execute(f"select {', '.join(f'count(*) filter (mark = {m})' for m in (1, 2, 3))} from fungal where region = ?", [r]).fetchone()))
    # Of the windows, the sources count only what is likely fungal, as the home page does. An edition made before 2026-12-25 doesn't count ITS by source.
    if fungal and "sources" in before:
        for source, found in build.by_source(con, tables, held, "open_ends = 0", fungal=True).items():
            said["sources"].setdefault(source, {}).update(found)
    new = [s for s in listed if s["number"] >= len(before["samples"])]
    said["samples"] += [[*s.get("map", [None, None]), s.get("material_group"), s.get("habitat"), 0, 0] for s in new]
    said["runs"] = len(said["samples"])
    groups = {g for (g,) in con.execute("select study_group from had union select study_group from samples").fetchall()}
    said["studies"] = len(groups)
    said["its"] = {"samples": before["runs"], "studies": before["studies"]}
    return said


def add(edition, target, a):
    """Makes the new edition in the folder `target`, whose name is the edition's."""
    if os.path.exists(target):
        sys.exit(f"{target} exists. An edition is never changed: choose a new folder.")
    edition, target = os.path.realpath(edition), os.path.abspath(target)
    with open(f"{edition}/manifest.json") as f:
        old = json.load(f)
    if os.path.exists(f"{edition}/windows.tsv"):
        sys.exit("that edition has 18S and 28S already: add them to the one it was made from")
    with tempfile.TemporaryDirectory(dir=os.path.dirname(target), prefix=".loci-") as work:
        made = f"{work}/edition"
        link(edition, made)
        for name in ("datamine.sqlite", "pages/pilot.json"):  # hard links to the old edition's
            os.remove(f"{made}/{name}")
        shutil.rmtree(f"{made}/studied", ignore_errors=True)  # they belong to the old datamine.sqlite: make them again with study_lists.py
        shutil.copyfile(f"{edition}/datamine.sqlite", f"{made}/datamine.sqlite")
        shutil.copyfile(a.windows, f"{made}/windows.tsv")
        os.mkdir(f"{made}/loci")
        for name in TABLES:
            shutil.copyfile(f"{a.catalog}/{name}.parquet", f"{made}/loci/{name}.parquet")
        con, db = public.connect(f"{work}/loci.duckdb", a.memory), sqlite3.connect(f"{made}/datamine.sqlite")
        db.executescript("pragma journal_mode = off; pragma synchronous = off; pragma cache_size = -2000000;")
        same_samples(con, db, a.counted, a.runs, a.its_runs)
        held = sequences(con, db, a.counted, made, work, a.segment_size)
        if a.fungal:
            marks(con, db, a.counted, a.fungal)
        listed = describe(con, db, a.catalog, a.papers)
        with open(f"{edition}/pages/pilot.json") as f:
            before = json.load(f)
        catalog.dump(f"{made}/pages/pilot.json", totals(con, a.counted, before, held, listed, a.fungal, a.catalog))
        catalog.main(a.its_catalog, f"{work}/catalog", f"{made}/loci")
        place_catalog(f"{work}/catalog", made)
        map_places(con, made, a.its_catalog, a.its_runs)
        db.commit()
        db.execute("analyze")
        counts = {t: n if t == "record" or t == "link" else db.execute(f"select count(*) from {t}").fetchone()[0] for t, n in old["counts"].items()}
        if os.path.exists(f"{made}/specimens.sqlite"):  # the specimens' sequences are counted there
            counts["sequence"] = old["counts"]["sequence"] + con.execute("select count(*) from numbered").fetchone()[0]
        checks = old["checks"] + questions(con, held, a.counted)
        db.close()
        con.close()
        write_manifest(made, os.path.basename(target), counts, checks, old.get("catalog", old["edition"]), old.get("specimens"), old.get("changes_after"), edition)
        os.rename(made, target)
    print(json.dumps(counts))


def map_places(con, made, its, its_runs):
    """The Places page's sites and states, with the samples of the other loci among them. An edition made without that page stays without it."""
    path = f"{made}/pages/places.json"
    if not os.path.exists(path):
        return
    with open(path) as f:
        old = json.load(f)
    if "sites" not in old:
        return
    with open(f"{made}/pages/studies.json") as f:
        titles = {s["id"]: s["title"] for s in json.load(f)}
    os.remove(path)  # a hard link to the old edition's
    catalog.dump(path, places.places(con, old, its, f"{made}/loci", titles, its_runs))


def questions(con, held, counted):
    """The whole sequence of each region that the most studies found: the edition has to find it before it is switched on."""
    found = []
    for r in held:
        con.execute("""create or replace temp table top as select id, samples, studies from summary join numbered using (region, number)
            where region = ? and open_ends = 0 order by studies desc, samples desc, id limit 1000""", [NUMBERS[r]])
        best = con.execute(f"""select lower(hex(id))[1:32], samples, studies from top join '{counted}/sequences/*.parquet' s using (id)
            where s.region = ? and length(sequence) >= {SHORTEST} order by studies desc, samples desc, id limit 1""", [NUMBERS[r]]).fetchone()
        if best:
            found.append(dict(zip(("id", "samples", "studies"), best)))
    return found


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("edition")
    p.add_argument("new")
    for x in ("counted", "runs", "its-runs", "catalog", "its-catalog", "windows"):
        p.add_argument(f"--{x}", required=True)
    for x in ("fungal", "papers", "memory"):
        p.add_argument(f"--{x}")
    p.add_argument("--segment-size", type=int, default=build.SEGMENT)
    a = p.parse_args()
    add(a.edition, a.new, a)
