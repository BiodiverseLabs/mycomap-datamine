"""The likely groups of the sequences of ITS in an edition, made with the real programs of ../../../search."""
import json
import os
import random
import sqlite3
import subprocess
import sys

import duckdb
import numpy as np
import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import build  # noqa: E402
import groups  # noqa: E402
from layout import checksum, write_manifest  # noqa: E402

TOOLS = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(HERE))), "search", "target", "release")
SEARCH, GROUP = f"{TOOLS}/its-search", f"{TOOLS}/group"
draw = random.Random(4)
FUNGUS, PLANT, WORM, STRANGE = ("".join(draw.choices("ACGT", k=120)) for _ in range(4))


def segment(path, rows):
    """A search file with (open ends, bases), and the number that each sequence got."""
    subprocess.run([SEARCH, "build", path], input="".join(f"{i}\t{o}\t{s}\n" for i, (o, s) in enumerate(rows)), text=True, check=True, stdout=subprocess.PIPE)
    listed = subprocess.run([SEARCH, "list", path], text=True, check=True, capture_output=True).stdout
    return {s: int(n) for n, _, s in (line.split("\t") for line in listed.splitlines())}


@pytest.fixture
def made(tmp_path):
    if not os.path.exists(GROUP):
        pytest.skip("build ../../../search first")
    names = tmp_path / "names"
    names.mkdir()
    for region in build.REGIONS:
        for source in "MTU":
            # GenBank and UNITE agree on the fungus. MycoMap has none of these.
            at = segment(f"{names}/{source}.{region}.seg", [(0, FUNGUS if source != "M" else "ACGT" * 30)])
            (names / f"{source}.{region}.names.tsv").write_text("".join(f"{n}\tA b\tA{source}\t1\tX\n" for n in at.values()))
        # Two plants are really the mold that grew on them, as in GenBank.
        duckdb.execute(f"""copy (select * from (values ('Rosa', 'Streptophyta', 'Viridiplantae', '{PLANT}'), ('Rosa', 'Streptophyta', 'Viridiplantae', '{FUNGUS}'),
            ('Malus', 'Streptophyta', 'Viridiplantae', '{FUNGUS}'), ('Tylenchus', 'Nematoda', 'Metazoa', '{WORM}')) t(genus, phylum, kingdom, sequence)) to '{names}/P.{region}.names.parquet' (format parquet)""")
    groups.references(str(names), str(tmp_path / "references"), SEARCH)
    old = tmp_path / "old"
    (old / "pages").mkdir(parents=True)
    near = PLANT[:60] + "A" + PLANT[61:]
    numbers = {"ITS1": segment(f"{old}/samples.ITS1.seg", [(0, WORM)]), "ITS2": segment(f"{old}/samples.ITS2.seg", [(0, FUNGUS), (0, STRANGE), (1, FUNGUS[20:])])}
    more = segment(f"{old}/samples.ITS2.1.seg", [(0, near)])
    db = sqlite3.connect(old / "datamine.sqlite")
    db.executescript(build.SCHEMA)
    db.executemany("insert into sample values (?, ?, ?, ?, '{}')", [(0, "A", "R1", "S1"), (1, "B", "R2", "S2")])
    db.executemany("insert into studied values (?, 5, 2, ?, 1, 0)", [(0, numbers["ITS2"][FUNGUS]), (0, numbers["ITS2"][FUNGUS[20:]]), (1, numbers["ITS2"][FUNGUS]), (1, build.PART + more[near])])
    db.commit()
    db.close()
    (old / "pages/pilot.json").write_text(json.dumps({"complete": {"ITS1": 1, "ITS2": 3}, "fungal": {"18S_V4": {"fungal": 4}}, "sources": {"SRA": {"ITS1": 0, "ITS2": 1, "18S_V4": 9}, "NEON": {"ITS2": 2}}}))
    write_manifest(str(old), "old", {"sequence": 5}, [])
    duckdb.execute(f"copy (select * from (values ('S1', 'SRA'), ('S2', 'NEON')) t(study, source)) to '{tmp_path}/runs.parquet' (format parquet)")
    before = {p: checksum(p) for p in old.rglob("*") if p.is_file()}
    groups.add(str(old), str(tmp_path / "references"), str(tmp_path / "new"), GROUP, str(tmp_path))
    assert before == {p: checksum(p) for p in old.rglob("*") if p.is_file()}, "the old edition does not change"
    return tmp_path / "new", numbers, near


def test_each_sequence_gets_its_group(made):
    new, numbers, _ = made
    names = json.loads((new / "pages/likely-groups.json").read_text())["names"]
    assert names == ["unclear", "fungus", "nematode", "plant"], "a fungus is always 1"
    of = {r: np.fromfile(new / f"samples.{r}.seg.groups", dtype=np.uint8) for r in numbers}
    assert names[of["ITS1"][numbers["ITS1"][WORM]]] == "nematode"
    assert {s: names[of["ITS2"][n]] for s, n in numbers["ITS2"].items()} == {FUNGUS: "fungus", STRANGE: "unclear", FUNGUS[20:]: "fungus"}, "plant records with a mold on them don't count"
    assert [names[x] for x in np.fromfile(new / "samples.ITS2.1.seg.groups", dtype=np.uint8)] == ["plant"], "one base away from its reference"
    assert {"samples.ITS1.seg.groups", "samples.ITS2.1.seg.groups", "pages/likely-groups.json"} <= set(json.loads((new / "manifest.json").read_text())["files"])



def test_what_one_sample_py_adds_gets_groups_too(made, tmp_path):
    new, numbers, near = made
    segment(f"{new}/samples.ITS2.2.seg", [(0, WORM), (0, STRANGE[::-1])])
    (new / "one_sample.sqlite").write_bytes(b"")
    write_manifest(str(new), "new", {}, [], old=str(new))
    groups.add(str(new), str(tmp_path / "references"), str(tmp_path / "newer"), GROUP)
    newer, names = tmp_path / "newer", json.loads((new / "pages/likely-groups.json").read_text())["names"]
    assert sorted(names[x] for x in np.fromfile(newer / "samples.ITS2.2.seg.groups", dtype=np.uint8)) == ["nematode", "unclear"]
    assert all((newer / f).read_bytes() == (new / f).read_bytes() for f in ("samples.ITS2.seg.groups", "samples.ITS2.1.seg.groups", "pages/likely-groups.json", "pages/pilot.json")), "nothing that was there changes"
    assert "samples.ITS2.2.seg.groups" in json.loads((newer / "manifest.json").read_text())["files"]


def test_the_counts_leave_out_what_was_cut_short(made):
    facts = json.loads((made[0] / "pages/pilot.json").read_text())
    assert facts["groups"]["ITS2"] == {"unclear": 1, "fungus": 1, "nematode": 0, "plant": 1}
    assert facts["fungal"] == {"18S_V4": {"fungal": 4}, "ITS1": {"fungal": 0, "unclear": 0, "not_fungal": 1}, "ITS2": {"fungal": 1, "unclear": 1, "not_fungal": 1}}
    assert facts["sources"] == {"SRA": {"ITS1": 0, "ITS2": 1, "18S_V4": 9}, "NEON": {"ITS1": 0, "ITS2": 1}}, "the plant doesn't count for its source"
