"""The sequences read twice or more in one sample and found in no other, for the search and the pages of sequences.

    python one_sample.py make EDITION FOLDER --counted DIR RUNS.csv [--counted DIR RUNS.csv] [--fungal DIR] [--likely-errors FILE] [--memory 8GB]
    python one_sample.py add  EDITION FOLDER NEW

An edition is built from the sequences in two or more samples (public.py). This adds the others that something repeats, so that only true singletons,
one read in one sample, are left out. `make` can run anywhere and takes a while. `add` makes a new edition in the folder NEW, which shares every other
file with the old one; the old one does not change, and its sequences keep their numbers.

--counted    what `public.py --one-sample` made, and the list of runs it was made from. ITS comes first; 18S and 28S, if any, second
--fungal     the marks of the sequences of 18S and 28S (sequences/fungal_marks.py). Needed if the edition has such marks
--likely-errors   the table of sequences/likely_errors.py, as for build.py

FOLDER gets samples.ITS1.10.seg and so on, whose numbers follow the last ones of the edition, one_sample.sqlite, and one_sample.json, which says which
datamine.sqlite they go with. Editions made from the new one later (update_specimens.py, refresh.py) keep them. When an edition is built anew, or loci.py
or pack.py has made another one from it, this has to be made again as the last step.

Lists of a study's sequences (study_lists.py) and names by place don't have these sequences.
"""
import argparse
import glob
import json
import os
import re
import shutil
import sqlite3
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)  # python -I leaves it out
import build  # noqa: E402
import public  # noqa: E402
from layout import write_manifest  # noqa: E402
from refresh import link  # noqa: E402
from regions import NUMBERS  # noqa: E402

FILE = "one_sample.sqlite"
SCHEMA = """
create table one_sequence (id blob, region int, number int, open_ends int, primary key (id, region, number)) without rowid;
create table single (region int, number int, sample int, reads int, negatives int, mocks int, primary key (region, number)) without rowid;
create table one_likely_error (region int, number int, copies int, neighbour blob, neighbour_copies int, primary key (region, number)) without rowid;
create table one_fungal (region int, number int, mark int, primary key (region, number)) without rowid;
"""
INDEX = "create index single_sample on single (sample, region);"
COMPARED = 2000  # sequences looked up in the edition, which must not have them


def manifest_of(edition):
    with open(f"{edition}/manifest.json") as f:
        return json.load(f)


def sample_numbers(con, db, counted):
    """Table numbers (part, was, number): the edition's number of each sample that was counted. An edition knows a sample by its first run. One that was
    read for ITS and for another gene goes by its name in the list of runs of ITS (loci.py). The study in samples.parquet can't tell them apart: a
    sample with runs in two studies has either of them."""
    con.execute("create table had (number int, run varchar)")
    # A run that the two lists give to samples of different names is in the edition twice. ITS has the lower number.
    con.execute("insert into had select unnest(?::int[]), unnest(?::varchar[])", [list(c) for c in zip(*db.execute("select min(number), run from sample group by run").fetchall())])
    con.execute("create table numbers (part int, was int, number int)")
    role = "coalesce(nullif(control_role, ''), 'sample') = 'sample'"
    for part, (folder, runs) in enumerate(counted):
        con.execute(f"""create or replace temp table named as
            with a as (select distinct sample, study, min(run) over (partition by sample) as run from read_csv('{runs}', all_varchar = true) where {role}),
            b as (select distinct sample, study, min(run) over (partition by sample) as run from read_csv('{counted[0][1]}', all_varchar = true) where {role})
            select distinct a.run, b.run as first from a join b using (sample, study)""")
        con.execute(f"""insert into numbers select {part}, s.number, coalesce(h.number, o.number) from '{folder}/samples.parquet' s
            left join named n on n.run = s.run left join had h on h.run = n.first left join had o on o.run = s.run""")
        lost = con.execute(f"select count(*) from (select distinct sample from '{folder}/found/*.parquet') f left join numbers n on n.part = {part} and n.was = f.sample where n.number is null").fetchone()[0]
        if lost or con.execute(f"select count(number) - count(distinct number) from numbers where part = {part}").fetchone()[0]:
            sys.exit(f"{folder} was not counted from the runs of this edition: {lost} of its samples are not in it")


def make(edition, out, counted, fungal=None, likely_errors=None, memory=None, most=build.SEGMENT):
    edition = os.path.realpath(edition)
    if os.path.exists(out):
        sys.exit(f"{out} exists")
    manifest, names = manifest_of(edition), {n: r for r, n in NUMBERS.items()}
    if FILE in manifest["files"]:
        sys.exit("that edition has them already: use the one it was made from")
    db = sqlite3.connect(f"file:{edition}/datamine.sqlite?immutable=1", uri=True)
    tables = {t for (t,) in db.execute("select name from sqlite_master where type = 'table'")}
    if "likely_error" in tables and not likely_errors:
        sys.exit("the edition says which sequences are likely errors: give --likely-errors, or these would all pass as fine")
    if "fungal" in tables and len(counted) > 1 and not fungal:
        sys.exit("the edition says which sequences of 18S and 28S are fungal: give --fungal")
    os.makedirs(f"{out}/work")
    con, made = public.connect(f"{out}/work/one.duckdb", memory), sqlite3.connect(f"{out}/{FILE}")
    made.executescript("pragma journal_mode = off; pragma synchronous = off;" + SCHEMA)
    sample_numbers(con, db, counted)
    con.execute("create table keyed (part int, key bigint, id blob, region int, number bigint, open_ends int)")
    for part, (folder, _) in enumerate(counted):
        for (r,) in con.execute(f"select distinct region from '{folder}/sequences/*.parquet' order by 1").fetchall():
            region, pieces = names[r], f"{out}/work/{names[r]}.tsv"
            first = sum(re.fullmatch(rf"samples\.{region}(\.\d+)?\.seg", f) is not None for f in manifest["files"])
            if not first:
                sys.exit(f"the edition has no {region}")
            con.execute(f"""copy (select lower(hex(id)), open_ends, sequence from '{folder}/sequences/*.parquet' where region = {r} order by 1) to '{pieces}'
                (header false, delimiter '\t', quote '')""")
            build.segments(pieces, f"{out}/work/{region}.seg", f"{pieces}.numbers", most)
            for i in range(len(glob.glob(f"{out}/work/{region}*.seg"))):
                os.rename(f"{out}/work/{region}{f'.{i}' if i else ''}.seg", f"{out}/samples.{region}.{first + i}.seg")
            listed = build.LISTED.format(f"{pieces}.numbers", "{'id': 'varchar', 'open_ends': 'int', 'number': 'bigint'}")
            con.execute(f"""insert into keyed select {part}, k.key, k.id, {r}, l.number + {first * build.PART}, l.open_ends
                from {listed} l join (select key, id from '{folder}/sequences/*.parquet' where region = {r}) k on k.id = unhex(l.id)""")
            os.remove(pieces)
            os.remove(f"{pieces}.numbers")
            print(region, con.execute(f"select count(*) from keyed where region = {r}").fetchone()[0], "sequences", flush=True)
    for sid, region in con.execute(f"select id, region from keyed order by id limit {COMPARED}").fetchall():
        if db.execute(f"select 1 from sequence where id = ? and region = ? and collection = {build.SAMPLES}", (sid, region)).fetchone():
            sys.exit(f"the edition has {sid.hex()} already: these were counted from other runs")
    build.copy(con, made, "one_sequence", "select id, region, number, open_ends from keyed order by id, region, number")
    found = " union all ".join(f"""select k.region, k.number, n.number as sample, f.reads, coalesce(c.negatives, 0), coalesce(c.mocks, 0) from '{folder}/found/*.parquet' f
        join keyed k on k.part = {part} and k.key = f.key join numbers n on n.part = {part} and n.was = f.sample left join '{folder}/controls/*.parquet' c on c.key = f.key"""
                             for part, (folder, _) in enumerate(counted))
    build.copy(con, made, "single", f"select * from ({found}) order by region, number")
    if likely_errors:
        # The same 128 bits stand for a sequence in sequences/ and at the start of its ID here.
        build.copy(con, made, "one_likely_error", f"""select k.region, k.number, e.copies, unhex(replace(e.neighbour_key::varchar, '-', '')), e.neighbour_copies
            from read_parquet('{likely_errors}') e join keyed k on k.region = right(e.region::varchar, 1)::int and substr(hex(k.id), 1, 32)::uuid = e.sequence_key
            where k.part = 0 and k.open_ends = 0 order by k.region, k.number""")
    if fungal:
        build.copy(con, made, "one_fungal", f"select k.region, k.number, m.mark from read_parquet('{fungal}/*.parquet') m join keyed k on k.part = 1 and k.key = m.key order by 1, 2")
        if made.execute("select count(*) from one_fungal").fetchone() != con.execute("select count(*) from keyed where part = 1 and open_ends = 0").fetchone():
            sys.exit(f"{fungal} does not mark every whole sequence: it was made from other counts, or is not finished")
    made.executescript(INDEX)
    made.commit()
    made.execute("analyze")
    single = made.execute("select count(*) from single").fetchone()[0]
    if single != con.execute("select count(*) from keyed").fetchone()[0]:
        sys.exit("some sequences have no sample, or several")
    said = {"of": manifest["files"]["datamine.sqlite"]["sha256"], "single": single, "likely_errors": made.execute("select count(*) from one_likely_error").fetchone()[0],
            "regions": {names[r]: n for r, n in con.execute("select region, count(*) from keyed group by 1 order by 1").fetchall()}}
    made.close()
    con.close()
    shutil.rmtree(f"{out}/work")
    with open(f"{out}/one_sample.json", "w") as f:
        json.dump(said, f, indent=1)
    print(json.dumps(said))


def add(edition, folder, target):
    if os.path.exists(target):
        sys.exit(f"{target} exists")
    edition, target = os.path.realpath(edition), os.path.abspath(target)
    old = manifest_of(edition)
    with open(f"{folder}/one_sample.json") as f:
        said = json.load(f)
    if said["of"] != old["files"]["datamine.sqlite"]["sha256"]:
        sys.exit("these were made for an edition with other samples; nothing changed")
    files = [FILE, *sorted(os.path.basename(p) for p in glob.glob(f"{folder}/*.seg"))]
    if taken := [n for n in files if n in old["files"]]:
        sys.exit(f"the edition has {', '.join(taken)} already; nothing changed")
    with tempfile.TemporaryDirectory(dir=os.path.dirname(target), prefix=".add-") as work:
        made = f"{work}/edition"
        link(edition, made)
        for name in files:
            shutil.copyfile(f"{folder}/{name}", f"{made}/{name}")
            os.chmod(f"{made}/{name}", 0o644)
        write_manifest(made, os.path.basename(target), old["counts"] | {"single": said["single"]}, old["checks"], old.get("catalog", old["edition"]), old.get("specimens"), old.get("changes_after"), edition)
        os.rename(made, target)
    print(f"made {target} with {said['single']:,} sequences more")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    steps = p.add_subparsers(dest="step", required=True)
    m = steps.add_parser("make")
    m.add_argument("edition")
    m.add_argument("folder")
    m.add_argument("--counted", nargs=2, action="append", required=True)
    for x in ("fungal", "likely-errors", "memory"):
        m.add_argument(f"--{x}")
    m.add_argument("--segment-size", type=int, default=build.SEGMENT)
    n = steps.add_parser("add")
    for x in ("edition", "folder", "new"):
        n.add_argument(x)
    a = p.parse_args()
    if a.step == "make":
        make(a.edition, a.folder, a.counted, a.fungal, a.likely_errors, a.memory, a.segment_size)
    else:
        add(a.edition, a.folder, a.new)
