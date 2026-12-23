"""Where each public sequence is found more often than usual, and the lifestyle predicted from its closest relatives. build.py calls this.

FOLDER holds, for sequences found by at least five studies:

ITS1_ecology.parquet, ITS2_ecology.parquet   one row a sequence. For each kind (material, habitat) and class (such as leaf):
    "material: leaf"        how many studies found it there
    "material log2: leaf"   log2 of (found + 1) / (usual + 1), where usual is what a sequence found by as many studies would have
    material_within, material_across_only, material_mixed   the classes where it stands out, by how that held up inside single studies
  and may_not_be_a_fungus, match_identity, genus, lifestyle, fungaltraits_primary, fungaltraits_secondary, funguild, lifestyle_from
sampled.csv   region, kind, class, studies: how many studies sampled each class

They have to be counted from the same runs as the edition, or the page will show two different numbers of studies.
What was measured and what was predicted are never joined into one label.
"""
import json

SCHEMA = """
create table ecology (region int, number int, facts text, primary key (region, number)) without rowid;
-- The classes in the order that `facts` lists them, and how many studies sampled each.
create table ecology_sampled (region int, kind text, position int, class text, studies int, primary key (region, kind, position)) without rowid;
"""
KINDS = ("material", "habitat")
TESTS = ("within", "across_only", "mixed")
SAMPLES = 1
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


def add(con, db, folder):
    """Adds the tables to an edition. `con` has build.py's table `numbered`."""
    db.executescript(SCHEMA)
    for region in (1, 2):
        classes = {}
        for kind in KINDS:
            listed = con.execute(f"select class, studies from read_csv('{folder}/sampled.csv') where region = ? and kind = ? order by class", [f"ITS{region}", kind]).fetchall()
            classes[kind] = [c for c, _ in listed]
            db.executemany("insert into ecology_sampled values (?, ?, ?, ?, ?)", ((region, kind, i, c, n) for i, (c, n) in enumerate(listed)))
        # The same 128 bits stand for a sequence there and at the start of its ID here.
        found = con.execute(f"""select n.number, e.* from read_parquet('{folder}/ITS{region}_ecology.parquet') e
            join numbered n on n.region = {region} and substr(hex(n.id), 1, 32)::uuid = e.sequence_id128 where n.collection = {SAMPLES} and n.open_ends = 0 order by n.number""")
        names = [d[0] for d in found.description]
        while some := found.fetchmany(20_000):
            rows = (dict(zip(names, row)) for row in some)
            db.executemany("insert into ecology values (?, ?, ?)", ((region, r["number"], json.dumps(facts(r, classes), separators=(",", ":"))) for r in rows))
