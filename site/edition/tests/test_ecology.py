import json
import os
import sqlite3
import subprocess
import sys

import duckdb
import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import build  # noqa: E402
import ecology  # noqa: E402
from layout import checksum, write_manifest  # noqa: E402

A, B = "a" * 32, "b" * 32
# leaf: found by 7, 1 usual. soil: found by none, 3 usual.
COLUMNS = {"sequence_id128": A, "study_groups": 8, "material: leaf": 7, "material: soil": 0, "material log2: leaf": 2.0, "material log2: soil": -2.0,
           "material_within": "leaf", "material_across_only": None, "material_mixed": None, "habitat: forest": None, "habitat log2: forest": None,
           "habitat_within": None, "habitat_across_only": None, "habitat_mixed": None, "may_not_be_a_fungus": None, "match_identity": 98.5, "genus": "Fusarium",
           "lifestyle": "plant pathogen", "fungaltraits_primary": "plant_pathogen", "fungaltraits_secondary": "", "funguild": "endophyte+other", "lifestyle_from": "this sequence"}


def made(tmp_path, *rows):
    con = duckdb.connect()
    types = {k: "uuid" if k == "sequence_id128" else "bigint" if k == "study_groups" or ": " in k and "log2" not in k else "double" if "log2" in k or k == "match_identity" else "varchar" for k in COLUMNS}
    for region in (1, 2):
        con.execute(f"create table e{region} ({', '.join(f'"{k}" {t}' for k, t in types.items())})")
    for row in rows:
        con.execute(f"insert into e2 values ({', '.join('?' * len(COLUMNS))})", list((COLUMNS | row).values()))
    for region in (1, 2):
        con.execute(f"copy e{region} to '{tmp_path}/ITS{region}_ecology.parquet'")
    (tmp_path / "sampled.csv").write_text("region,kind,class,studies\nITS2,material,soil,600\nITS2,material,leaf,90\nITS2,habitat,forest,200\nITS1,material,leaf,100\n")
    ecology.make(tmp_path, tmp_path / "ecology.sqlite")
    db = sqlite3.connect(tmp_path / "ecology.sqlite")
    return db, {i.hex(): json.loads(f) for i, f in db.execute("select id, facts from ecology where region = 2")}


def test_counts_follow_the_listed_classes_and_sequences_are_named_by_their_ids(tmp_path):
    db, said = made(tmp_path, {})
    assert db.execute("select class, studies from ecology_sampled where region = 2 and kind = 'material' order by position").fetchall() == [("leaf", 90), ("soil", 600)]
    assert said == {A: {"studies": 8, "material": [[7, 1.0], [0, 3.0]], "habitat": None, "stands_out": {"leaf": "within"}, "predicted": {
        "identity": 98.5, "through_group": False, "genus": "Fusarium", "lifestyle": "plant pathogen", "fungaltraits": ["plant_pathogen"], "funguild": ["endophyte"]}}}


def test_a_sequence_nobody_looked_up_has_no_prediction_and_one_without_a_match_says_so(tmp_path):
    none = {"match_identity": None, "genus": None, "lifestyle": None, "fungaltraits_primary": None, "fungaltraits_secondary": None, "funguild": None}
    _, said = made(tmp_path, none | {"lifestyle_from": "not searched"}, none | {"sequence_id128": B, "match_identity": 0.0, "genus": "", "lifestyle": "", "lifestyle_from": "97% group", "may_not_be_a_fungus": "green_alga"})
    assert said[A]["predicted"] is None and "may_not_be_a_fungus" not in said[A]
    assert said[B]["predicted"] == {"identity": None, "through_group": True, "genus": None, "lifestyle": None} and said[B]["may_not_be_a_fungus"] == "green alga"


def test_a_sequence_with_nothing_to_chart_is_left_out(tmp_path):
    empty = {"sequence_id128": B, "material: leaf": None, "material: soil": None, "material log2: leaf": None, "material log2: soil": None, "material_within": None}
    _, said = made(tmp_path, {}, empty)
    assert list(said) == [A]


@pytest.mark.parametrize("studies, taken", [(8, True), (3, False)])
def test_a_file_counted_from_other_runs_is_refused_and_one_that_fits_makes_a_new_edition(tmp_path, studies, taken):
    made(tmp_path, {})
    edition = tmp_path / "2026-12-24"
    (edition / "pages").mkdir(parents=True)
    db = sqlite3.connect(edition / "datamine.sqlite")
    db.executescript(build.SCHEMA + f"insert into sequence values (x'{A * 2}', 2, 1, 0, 0); insert into summary values (2, 0, 9, {studies}, 50, 0, 0);")
    db.close()
    write_manifest(str(edition), "2026-12-24", {"sequence": 1}, [{"id": "a"}])
    old = json.loads((edition / "manifest.json").read_text())
    if not taken:
        with pytest.raises(SystemExit, match="other runs"):
            ecology.add(edition, tmp_path / "ecology.sqlite", tmp_path / "2026-12-24-ecology")
        assert not (tmp_path / "2026-12-24-ecology").exists()
        return
    (tmp_path / "current").symlink_to(edition)
    ecology.add(tmp_path / "current", tmp_path / "ecology.sqlite", tmp_path / "2026-12-24-ecology")
    new = tmp_path / "2026-12-24-ecology"
    said = json.loads((new / "manifest.json").read_text())
    assert (said["edition"], said["counts"], said["checks"]) == ("2026-12-24-ecology", old["counts"], old["checks"])
    assert said["files"] == old["files"] | {"ecology.sqlite": {"bytes": os.path.getsize(tmp_path / "ecology.sqlite"), "sha256": checksum(tmp_path / "ecology.sqlite")}}
    assert os.path.samefile(edition / "datamine.sqlite", new / "datamine.sqlite")
    assert json.loads((edition / "manifest.json").read_text()) == old and not (edition / "ecology.sqlite").exists(), "the old edition did not change"
    # Once more, from an edition that has it: the first one's file is not written over.
    was = os.stat(new / "ecology.sqlite")
    ecology.add(new, tmp_path / "ecology.sqlite", tmp_path / "again")
    assert (os.stat(new / "ecology.sqlite").st_ino, os.stat(new / "ecology.sqlite").st_nlink) == (was.st_ino, 1)


def test_the_server_can_run_it_isolated(tmp_path):
    made(tmp_path, {})
    run = subprocess.run([sys.executable, "-I", f"{HERE}/../ecology.py", "make", tmp_path, tmp_path / "again.sqlite"], capture_output=True, text=True)
    assert run.returncode == 0, run.stderr
