"""Each study's sequences in columns, with the names they are closest to, so that a study page can filter and sort millions of them.

    python study_lists.py make EDITION OUT [NAMES ...]    # the files, in the folder OUT
    python study_lists.py add EDITION FOLDER NEW [WHY]    # a new edition with them, in the folder NEW, and with WHY from not_searched.py

NAMES  folders that sequences/closest_names.py wrote. named.parquet has the sequences that are 99.2% like a named reference or more; other.parquet, if it is
       there, those with a nearest relative farther away. No sequence may be in two folders.

`make` needs a third of a gigabyte of memory for every 25 million sequences, and reads the whole datamine.sqlite, so run it on a machine of its own and not
beside the site. The files go only with that very datamine.sqlite, and `add` refuses them for another one. The new edition shares every other file with
the old one, which does not change, and those made from it later (refresh.py, update_specimens.py) keep the lists. Without them a study page filters by
region and likely errors only. server/src/edition/lists.rs says what the files hold.
"""
import json
import os
import shutil
import struct
import subprocess
import sys
import tempfile

import duckdb

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)  # python -I leaves it out
from layout import write_manifest  # noqa: E402
from names import plain  # noqa: E402
from refresh import link  # noqa: E402

# On the server the program lies beside this folder (deploy.sh).
SERVER = next((p for p in (os.path.join(os.path.dirname(HERE), "datamine-server"), os.path.join(os.path.dirname(HERE), "server/target/release/datamine-server")) if os.path.exists(p)), None)
SOURCES = {"M": "mycomap", "T": "genbank", "U": "unite"}
RECORD = struct.Struct("<16sBHI")  # the first half of the ID, region, tenths of a percent, place in names.json from 1; NAMED in lists.rs


def names(folders, out):
    """Writes names.json and named.bin from what closest_names.py found."""
    con = duckdb.connect()
    # Whole tenths of a percent, never rounded up: 100 is only for no difference at all.
    con.execute("create table hit (k uuid, region tinyint, alike int, source varchar, names varchar[])")
    for folder in folders:
        source = "case tier " + " ".join(f"when '{t}' then '{s}'" for t, s in SOURCES.items()) + " end"
        con.execute(f"insert into hit select k, region, 1000 - ceil(1000.0 * edits / scored)::int, {source}, names from '{folder}/named.parquet' where not nonfungal")
        if os.path.exists(f"{folder}/other.parquet"):
            con.execute(f"insert into hit select k, region, 1000 - ceil(1000.0 * edits / scored)::int, 'nearest', [name] from '{folder}/other.parquet'")
    twice = con.execute("select count(*) - count(distinct (k, region)) from hit").fetchone()[0]
    if twice:
        sys.exit(f"{twice} sequences have two names: the folders overlap")
    raw = [r for r, in con.execute("select distinct unnest(names) from hit").fetchall()]
    con.execute("create table called as select unnest(?::varchar[]) as raw, unnest(?::varchar[]) as name", [raw, [plain(r) for r in raw]])  # a DuckDB function in Python would need numpy
    con.execute("""create table spelled as select names, list_sort(list(distinct name)) as plain from (select names, unnest(names) as raw from (select distinct names from hit)) join called using (raw) group by names""")
    con.execute("""create table grp as select row_number() over (order by lower(plain[1]), plain, source) as n, source, plain from (select distinct source, plain from hit join spelled using (names))""")
    with open(f"{out}/names.json", "w") as f:
        json.dump(con.execute("select source, plain from grp order by n").fetchall(), f, ensure_ascii=False, separators=(",", ":"))
    found = con.execute("select k, region, alike, n from hit join spelled using (names) join grp using (source, plain) order by k, region")
    with open(f"{out}/named.bin", "wb") as f:
        while some := found.fetchmany(500_000):
            f.write(b"".join(RECORD.pack(k.bytes, *rest) for k, *rest in some))


def make(edition, out, *folders):
    if os.path.exists(out):
        sys.exit(f"{out} exists")
    with tempfile.TemporaryDirectory(dir=os.path.dirname(os.path.abspath(out)), prefix=".study-lists-") as work:
        if folders:
            os.mkdir(f"{work}/names")
            names(folders, f"{work}/names")
        subprocess.run([SERVER, "lists", edition, f"{work}/made", *([f"{work}/names"] if folders else [])], check=True)
        os.rename(f"{work}/made", out)


def add(edition, folder, target, why=None):
    """Makes the new edition in the folder `target`, whose name is the edition's."""
    if os.path.exists(target):
        sys.exit(f"{target} exists")
    edition, target = os.path.realpath(edition), os.path.abspath(target)
    with open(f"{edition}/manifest.json") as f:
        old = json.load(f)
    with open(f"{folder}/index.json") as f:
        if json.load(f)["of"] != old["files"]["datamine.sqlite"]["sha256"]:
            sys.exit("the lists were made from another edition's datamine.sqlite; nothing changed")
    with tempfile.TemporaryDirectory(dir=os.path.dirname(target), prefix=".study-lists-") as work:
        new = f"{work}/edition"
        link(edition, new)
        # Hard links to the old edition's files: take them away, never write into them.
        shutil.rmtree(f"{new}/studied", ignore_errors=True)
        shutil.copytree(folder, f"{new}/studied", copy_function=shutil.copyfile)
        if why:
            if os.path.exists(f"{new}/pages/not-searched.json"):
                os.remove(f"{new}/pages/not-searched.json")
            shutil.copyfile(why, f"{new}/pages/not-searched.json")
        write_manifest(new, os.path.basename(target), old["counts"], old["checks"], old.get("catalog", old["edition"]), old.get("specimens"), old.get("changes_after"), edition)
        os.rename(new, target)
    print(f"made {target}")


if __name__ == "__main__":
    if len(sys.argv) >= 4 and sys.argv[1] == "make":
        make(*sys.argv[2:])
    elif len(sys.argv) in (5, 6) and sys.argv[1] == "add":
        add(*sys.argv[2:])
    else:
        sys.exit(__doc__)
