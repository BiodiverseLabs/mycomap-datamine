"""Which public sequences of ITS are likely fungi, and which are likely plants, nematodes, other animals, algae or other life.

    python groups.py references NAMING OUT --search ITS_SEARCH                   # once, from the naming references of ../../uploads (names.py says what they are)
    python groups.py add EDITION REFERENCES NEW --group GROUP [--catalog DIR]     # a new edition with the groups, in the folder NEW

The primers for ITS are made for fungi, but in samples with much plant they copy plants too, and some animals and algae. DataMine keeps all of them, each
with its DM number. A group is a prediction. It never changes a sequence, its number or its counts.

GROUP is search/src/bin/group.rs, which says how a group is chosen. The new edition has a file samples.ITS1.seg.groups for each file samples.ITS1.seg, with
a byte for each of its sequences, and pages/likely-groups.json with the names of the groups. pages/pilot.json gets, for each region under "groups", how many whole
sequences in two or more samples are of each group, and under "fungal" how many are fungal, unclear and not. With --catalog, "sources" counts only the likely
fungal ones of each source, as loci.py does for 18S and 28S.
The new edition shares every other file with the old one, which does not change. Add the groups after loci.py and before one_sample.py,
and run the same command again after one_sample.py: it then gives groups to the files that one_sample.py added.
"""
import argparse
import json
import os
import sqlite3
import subprocess
import sys
import tempfile

import duckdb
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)  # python -I leaves it out
import build  # noqa: E402
import catalog  # noqa: E402
from layout import write_manifest  # noqa: E402
from refresh import link  # noqa: E402

UNCLEAR, FUNGUS = "unclear", "fungus"
# What the archive's lineage says, and the group that the pages show. The first that fits.
GROUPS = (("phylum = 'Nematoda'", "nematode"), ("kingdom = 'Metazoa'", "other animal"), ("phylum in ('Rhodophyta', 'Chlorophyta')", "alga"), ("kingdom = 'Viridiplantae'", "plant"),
          ("true", "other organism"))
SURE = ("M", "T")  # MycoMap's specimens and GenBank's types. UNITE and the plants, animals and algae of GenBank hold records under the wrong organism


def references(naming, out, search):
    """OUT/ITS1.tsv and ITS2.tsv: group, genus, "sure" or nothing, bases."""
    os.makedirs(out)
    con = duckdb.connect()
    for region in build.REGIONS:
        with open(f"{out}/{region}.tsv", "w") as f:
            for source in "MTU":
                genus = {}
                with open(f"{naming}/{source}.{region}.names.tsv") as names:
                    for line in names:
                        number, _, of, *_ = line.split("\t")
                        genus.setdefault(number, of)
                listed = subprocess.run([search, "list", f"{naming}/{source}.{region}.seg"], check=True, capture_output=True, text=True).stdout
                for line in listed.splitlines():
                    number, _, bases = line.split("\t")
                    f.write(f"{FUNGUS}\t{genus.get(number, '?')}\t{'sure' if source in SURE else ''}\t{bases}\n")
            case = " ".join(f"when {test} then '{name}'" for test, name in GROUPS)
            for group, genus, bases in con.execute(f"""select distinct case {case} end as g, coalesce(nullif(genus, ''), '?'), sequence
                    from '{naming}/P.{region}.names.parquet' order by all""").fetchall():
                f.write(f"{group}\t{genus}\t\t{bases}\n")


def files_of(manifest, region):
    """The files with a region's sequences, in the order of the numbers in them."""
    return [f for i in range(len(manifest["files"])) if (f := f"samples.{region}{f'.{i}' if i else ''}.seg") in manifest["files"]]


def whole_in(path):
    """How many sequences of a search file are whole. They come first in it (search/src/segment.rs)."""
    with open(path, "rb") as f:
        return int(np.frombuffer(f.read(24), dtype="<u8")[2])


def by_source(db, tables, likely, held):
    """{source: {region: whole, likely fungal sequences that some sample of the source has}}, as build.by_source counts them. `likely` holds for each
    region and file which sequences those are."""
    con = duckdb.connect()
    sources = dict(con.execute(f"select study, any_value({catalog.source_of(con, f'{tables}/runs.parquet')}) from '{tables}/runs.parquet' r group by 1").fetchall())
    studies = {}
    for (number, study) in db.execute("select number, study from sample where number in (select distinct study from studied)").fetchall():
        studies.setdefault(sources.get(study), []).append(number)
    said = {}
    for source, numbers in sorted((s, n) for s, n in studies.items() if s):
        for region in held:
            seen = [np.zeros(len(x), dtype=bool) for x in likely[region]]
            for study in numbers:
                rows = db.execute("select number from studied where study = ? and region = ?", (study, build.REGIONS[region]))
                while some := rows.fetchmany(1 << 20):
                    at = np.fromiter((n for (n,) in some), dtype="int64", count=len(some))
                    for part, x in enumerate(seen):
                        x[at[at // build.PART == part] % build.PART] = True
            said.setdefault(source, {})[region] = int(sum((x & y).sum() for x, y in zip(seen, likely[region])))
    return said


def add(edition, folder, target, tool, tables=None):
    """Makes the new edition in the folder `target`, whose name is the edition's. It shares every other file with the old one."""
    if os.path.exists(target):
        sys.exit(f"{target} exists. An edition is never changed: choose a new folder.")
    edition, target = os.path.realpath(edition), os.path.abspath(target)
    with open(f"{edition}/manifest.json") as f:
        old = json.load(f)
    if "one_sample.sqlite" in old["files"]:
        return add_rest(edition, folder, target, tool, old)
    held = {region: files_of(old, region) for region in build.REGIONS}
    with tempfile.TemporaryDirectory(dir=os.path.dirname(target), prefix=".groups-") as work:
        made, said = f"{work}/edition", set()
        link(edition, made)
        for region, files in held.items():
            for file in files:
                if os.path.exists(f"{made}/{file}.groups"):
                    os.remove(f"{made}/{file}.groups")  # a hard link to the old edition's
            listed = subprocess.run([tool, f"{folder}/{region}.tsv", *(x for file in files for x in (f"{made}/{file}", f"{made}/{file}.groups"))], check=True, capture_output=True, text=True).stdout
            said.add(tuple(listed.split("\n")[:-1]))
        if len(said) != 1:
            sys.exit("the references of ITS1 and ITS2 have different groups")
        # The groups go by the alphabet, but a fungus is always 1, so that the site can ask for fungi without looking the number up.
        names = list(said.pop())
        order = [FUNGUS, *(n for n in names if n != FUNGUS)]
        table = np.array([0, *(order.index(n) + 1 for n in names)], dtype=np.uint8)
        for files in held.values():
            for file in files:
                table[np.fromfile(f"{made}/{file}.groups", dtype=np.uint8)].tofile(f"{made}/{file}.groups")
        found, likely = {}, {}
        for region, files in held.items():
            marks = [np.fromfile(f"{made}/{file}.groups", dtype=np.uint8) for file in files]
            whole = [x[:whole_in(f"{made}/{file}")] for x, file in zip(marks, files)]
            n = sum(np.bincount(x, minlength=len(order) + 1) for x in whole)
            found[region] = {name: int(n[i]) for i, name in enumerate([UNCLEAR, *order])}
            likely[region] = [np.concatenate([x == 1, np.zeros(len(y) - len(x), dtype=bool)]) for x, y in zip(whole, marks)]
        with open(f"{edition}/pages/pilot.json") as f:
            facts = json.load(f)
        facts["groups"] = found
        for region, n in found.items():
            facts.setdefault("fungal", {})[region] = {"fungal": n[FUNGUS], "unclear": n[UNCLEAR], "not_fungal": sum(n.values()) - n[FUNGUS] - n[UNCLEAR]}
        if tables and "sources" in facts:
            db = sqlite3.connect(f"file:{made}/datamine.sqlite?immutable=1", uri=True)
            for source, n in by_source(db, tables, likely, held).items():
                facts["sources"].setdefault(source, {}).update(n)
            db.close()
        for name, content in ("pilot", facts), ("likely-groups", {"names": [UNCLEAR, *order]}):
            if os.path.exists(f"{made}/pages/{name}.json"):
                os.remove(f"{made}/pages/{name}.json")
            catalog.dump(f"{made}/pages/{name}.json", content)
        write_manifest(made, os.path.basename(target), old["counts"], old["checks"], old.get("catalog", old["edition"]), old.get("specimens"), old.get("changes_after"), edition)
        os.rename(made, target)
    print(json.dumps(found))


def add_rest(edition, folder, target, tool, old):
    """The same for an edition that got the sequences of one sample since: only the files without groups get them, and no count changes."""
    if "pages/likely-groups.json" not in old["files"]:
        sys.exit("that edition has the sequences of one sample already: add the groups to the one it was made from first")
    with open(f"{edition}/pages/likely-groups.json") as f:
        order = json.load(f)["names"]
    with tempfile.TemporaryDirectory(dir=os.path.dirname(target), prefix=".groups-") as work:
        made, found = f"{work}/edition", {}
        link(edition, made)
        for region in build.REGIONS:
            files = [file for file in files_of(old, region) if f"{file}.groups" not in old["files"]]
            if not files:
                continue
            names = subprocess.run([tool, f"{folder}/{region}.tsv", *(x for file in files for x in (f"{made}/{file}", f"{made}/{file}.groups"))], check=True, capture_output=True, text=True).stdout.split("\n")[:-1]
            if sorted(names) != sorted(order[1:]):
                sys.exit("the references have other groups than the edition")
            table, n = np.array([0, *(order.index(x) for x in names)], dtype=np.uint8), 0
            for file in files:
                marks = table[np.fromfile(f"{made}/{file}.groups", dtype=np.uint8)]
                marks.tofile(f"{made}/{file}.groups")
                n = n + np.bincount(marks, minlength=len(order))
            found[region] = {name: int(n[i]) for i, name in enumerate(order)}
        write_manifest(made, os.path.basename(target), old["counts"], old["checks"], old.get("catalog", old["edition"]), old.get("specimens"), old.get("changes_after"), edition)
        os.rename(made, target)
    print(json.dumps(found))


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    what = p.add_subparsers(dest="what", required=True)
    x = what.add_parser("references")
    x.add_argument("naming")
    x.add_argument("out")
    x.add_argument("--search", required=True)
    x = what.add_parser("add")
    for name in ("edition", "references", "new"):
        x.add_argument(name)
    x.add_argument("--group", required=True)
    x.add_argument("--catalog")
    a = p.parse_args()
    if a.what == "references":
        references(a.naming, a.out, a.search)
    else:
        add(a.edition, a.references, a.new, a.group, a.catalog)
