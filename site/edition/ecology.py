"""Where each public sequence is found more often than usual, and the lifestyle predicted from its closest relatives.

    python ecology.py make FOLDER ecology.sqlite      # once, from the tables below
    python ecology.py add EDITION ecology.sqlite NEW  # a new edition with it, in the folder NEW

The new edition shares every other file with the old one, which does not change, and those made from it later (refresh.py, update_specimens.py) keep
the ecology. The file
names sequences by their IDs, so it doesn't depend on how an edition numbers them. Without it the sequence page shows "Where it turns up most".

FOLDER holds, for sequences found by at least five studies:

ITS1_ecology.parquet, ITS2_ecology.parquet   one row a sequence. For each kind (material, habitat) and class (such as leaf):
    "material: leaf"        how many studies found it there
    "material log2: leaf"   log2 of (found + 1) / (usual + 1), where usual is what a sequence found by as many studies would have
    material_within, material_across_only, material_mixed   the classes where it stands out, by how that held up inside single studies
  and may_not_be_a_fungus, match_identity, genus, lifestyle, fungaltraits_primary, fungaltraits_secondary, funguild, lifestyle_from
sampled.csv   region, kind, class, studies: how many studies sampled each class

They have to be counted from the same runs as the edition, or the page would show two different numbers of studies: `add` refuses them if so.
What was measured and what was predicted are never joined into one label.
"""
import json
import os
import shutil
import sqlite3
import sys
import tempfile

import duckdb

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)  # python -I leaves it out
from layout import write_manifest  # noqa: E402
from refresh import link  # noqa: E402

SCHEMA = """
create table ecology (region int, id blob, facts text, primary key (region, id)) without rowid;
-- The classes in the order that `facts` lists them, and how many studies sampled each.
create table ecology_sampled (region int, kind text, position int, class text, studies int, primary key (region, kind, position)) without rowid;
"""
KINDS = ("material", "habitat")
TESTS = ("within", "across_only", "mixed")
SAMPLES = 1
COMPARED = 2000  # sequences whose numbers of studies `add` compares
# The non-fungal reference collections name one group in several ways.
GROUPS = {"Viridiplantae": "green plant", "Chlorophyta": "green alga", "Rhizaria": "rhizarian", "Alveolata": "alveolate", "Metazoa": "animal", "Stramenopiles": "stramenopile"}


def predicted(r):
    """What the reference databases say, or None when nobody looked. A lifestyle without a genus is one that several near genera share."""
    if not r["lifestyle_from"] or r["lifestyle_from"] == "not searched":
        return None
    said = {"identity": r["match_identity"] or None, "through_group": r["lifestyle_from"] != "this sequence", "genus": r["genus"] or None, "lifestyle": r["lifestyle"] or None}
    if said["lifestyle"]:
        said |= {"fungaltraits": [x for x in (r["fungaltraits_primary"], r["fungaltraits_secondary"]) if x], "funguild": [x for x in (r["funguild"] or "").split("+") if x and x != "other"]}
    return said


def facts(r, classes):
    said = {"studies": r["study_groups"]}
    for kind in KINDS:
        found = [r[f"{kind}: {c}"] for c in classes[kind]]
        # No study that found it said what kind of place or material it was.
        said[kind] = None if all(n is None for n in found) else [
            [n or 0, round(max(0, ((n or 0) + 1) / 2 ** (r[f"{kind} log2: {c}"] or 0) - 1), 1)] for c, n in zip(classes[kind], found)]
    said["stands_out"] = {c: test for kind in KINDS for test in TESTS for c in (r[f"{kind}_{test}"] or "").split("; ") if c}
    if r["may_not_be_a_fungus"]:
        said["may_not_be_a_fungus"] = GROUPS.get(r["may_not_be_a_fungus"], r["may_not_be_a_fungus"].replace("_", " "))
    said["predicted"] = predicted(r)
    return said


def make(folder, out):
    if os.path.exists(out):
        sys.exit(f"{out} exists")
    con, db = duckdb.connect(), sqlite3.connect(out)
    db.executescript("pragma journal_mode = off; pragma synchronous = off;" + SCHEMA)
    for region in (1, 2):
        classes = {}
        for kind in KINDS:
            listed = con.execute(f"select class, studies from read_csv('{folder}/sampled.csv') where region = ? and kind = ? order by class", [f"ITS{region}", kind]).fetchall()
            classes[kind] = [c for c, _ in listed]
            db.executemany("insert into ecology_sampled values (?, ?, ?, ?, ?)", ((region, kind, i, c, n) for i, (c, n) in enumerate(listed)))
        # These 128 bits are the start of the sequence's ID.
        found = con.execute(f"select * from read_parquet('{folder}/ITS{region}_ecology.parquet') order by replace(sequence_id128::varchar, '-', '')")
        names = [d[0] for d in found.description]
        while some := found.fetchmany(20_000):
            rows = ((r["sequence_id128"].bytes, facts(r, classes)) for r in (dict(zip(names, row)) for row in some))
            # With neither, the page would draw two empty charts. Without a row it shows where the sequence turns up most.
            db.executemany("insert into ecology values (?, ?, ?)", ((region, key, json.dumps(f, separators=(",", ":"))) for key, f in rows if f["material"] or f["habitat"]))
    db.commit()
    db.close()


def fits(edition, file):
    """How many of some sequences the edition holds, and how many of those it found in at least nine tenths as many studies as the file says."""
    db = sqlite3.connect(f"file:{file}?mode=ro", uri=True)
    db.execute("attach ? as e", [f"file:{edition}/datamine.sqlite?mode=ro"])
    held = enough = 0
    for region in (1, 2):
        # IDs are checksums, so any stretch of them is a random sample.
        for key, said in db.execute("select id, facts from ecology where region = ? limit ?", [region, COMPARED // 2]).fetchall():
            found = db.execute("""select s.studies from e.sequence q join e.summary s using (region, number) where q.id between ? and ? and q.region = ? and q.collection = ?
                and q.open_ends = 0""", [key + b"\0" * 16, key + b"\xff" * 16, region, SAMPLES]).fetchone()
            held += found is not None
            enough += found is not None and found[0] >= 0.9 * json.loads(said)["studies"]
    return held, enough


def add(edition, file, target):
    """Makes the new edition in the folder `target`, whose name is the edition's. It shares every other file with the old one."""
    if os.path.exists(target):
        sys.exit(f"{target} exists")
    edition, target = os.path.realpath(edition), os.path.abspath(target)
    held, enough = fits(edition, file)
    if not held or enough < 0.95 * held:
        sys.exit(f"of {held} sequences compared, only {enough} are in as many studies here: the file was counted from other runs; nothing changed")
    with open(f"{edition}/manifest.json") as f:
        old = json.load(f)
    with tempfile.TemporaryDirectory(dir=os.path.dirname(target), prefix=".ecology-") as work:
        made = f"{work}/edition"
        link(edition, made)
        if os.path.exists(f"{made}/ecology.sqlite"):
            os.remove(f"{made}/ecology.sqlite")  # a hard link to the old edition's
        shutil.copyfile(file, f"{made}/ecology.sqlite")
        os.chmod(f"{made}/ecology.sqlite", 0o644)
        write_manifest(made, os.path.basename(target), old["counts"], old["checks"], old.get("catalog", old["edition"]), old.get("specimens"), old.get("changes_after"), edition)
        os.rename(made, target)
    print(f"made {target}; {enough} of {held} sequences compared fit")


if __name__ == "__main__":
    if len(sys.argv) == 4 and sys.argv[1] == "make":
        make(*sys.argv[2:])
    elif len(sys.argv) == 5 and sys.argv[1] == "add":
        add(*sys.argv[2:])
    else:
        sys.exit(__doc__)
