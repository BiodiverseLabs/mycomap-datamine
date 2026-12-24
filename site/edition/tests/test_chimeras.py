import json
import os
import sqlite3
import sys

import duckdb
import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import build  # noqa: E402
import chimeras  # noqa: E402
from layout import write_manifest  # noqa: E402

A, B, L, R = ("%02x" % n * 16 for n in (170, 187, 1, 2))


def made(tmp_path):
    con = duckdb.connect()
    con.execute(f"""copy (select * from (values ('ITS2', '{A}', 3, 2, 1, 2, 'SRR1', 9, 12, '{L}', '{R}', 95, 110, 60, 40, null), ('ITS1', '{B}', 1, 1, 0, 1, 'SRR2', 1, 5, '{L}', '{R}', 9, 9, 6, 4, '{A}'))
        t(region, key, studies, explained, without_parents, runs, run, copies, margin, left_parent, right_parent, join_from, join_to, left_copies, right_copies, copy_of)) to '{tmp_path}/c.parquet'""")
    chimeras.make(tmp_path / "c.parquet", tmp_path / "chimeras.sqlite")
    return tmp_path / "chimeras.sqlite"


def test_the_file_has_the_evidence_by_id(tmp_path):
    db = sqlite3.connect(made(tmp_path))
    a, b = bytes.fromhex(A), bytes.fromhex(B)
    left, right = bytes.fromhex(L), bytes.fromhex(R)
    assert db.execute("select * from chimera").fetchall() == [(1, b, 1, 1, 0, "SRR2", 1, 5, left, right, 6, 4, 9, 9, a), (2, a, 3, 2, 1, "SRR1", 9, 12, left, right, 60, 40, 95, 110, None)]


@pytest.mark.parametrize("studies, taken", [(3, True), (4, True), (2, False), (30, False)])
def test_a_file_from_other_runs_is_refused_and_one_that_fits_makes_a_new_edition(tmp_path, studies, taken):
    file, edition, new = made(tmp_path), tmp_path / "2026-12-26", tmp_path / "2026-12-26-chimeras"
    edition.mkdir()
    db = sqlite3.connect(edition / "datamine.sqlite")
    db.executescript(build.SCHEMA + f"""insert into sequence values (x'{A * 2}', 2, 1, 0, 0), (x'{B * 2}', 1, 1, 0, 0);
        insert into summary values (2, 0, 9, {studies}, 50, 0, 0), (1, 0, 2, 1, 5, 0, 0);""")
    db.close()
    write_manifest(str(edition), "2026-12-26", {"sequence": 2}, [{"id": "a"}])
    if not taken:
        with pytest.raises(SystemExit, match="other runs"):
            chimeras.add(edition, file, new)
        assert not new.exists()
        return
    chimeras.add(edition, file, new)
    old, said = (json.loads((e / "manifest.json").read_text()) for e in (edition, new))
    assert said["edition"] == "2026-12-26-chimeras" and set(said["files"]) == {*old["files"], "chimeras.sqlite"}
    assert os.path.samefile(edition / "datamine.sqlite", new / "datamine.sqlite") and not (edition / "chimeras.sqlite").exists()
