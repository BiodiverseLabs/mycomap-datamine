"""The sequences read twice or more in one sample, added to a finished edition."""
import hashlib
import json
import os
import sqlite3
import sys

import duckdb
import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import build  # noqa: E402
import one_sample  # noqa: E402
import public  # noqa: E402
import update_specimens  # noqa: E402
from layout import checksum, write_manifest  # noqa: E402

HEAD = "run,study,study_group,control_role,sample,biosample\n"
ITS = "I1,S1,S1,sample,a,A\nI2,S2,S2,sample,b,B\n"
# Sample a was read for 18S in a run of its own, and D is new.
LOCI = "H1,S1,S1,sample,a,A\nH2,S3,S3,sample,d,D\n"


def sid(bases):
    return hashlib.sha256(bases.encode()).digest()


@pytest.fixture
def made(tmp_path, monkeypatch):
    tool = tmp_path / "tool"
    tool.write_text(f"""#!{sys.executable}
import sys
rows = [x.split("\\t") for x in sys.stdin.read().splitlines()]
open(sys.argv[2], "w").write(str(len(rows)))
for i, r in enumerate(rows): print(r[0], len(rows) - 1 - i, sep="\\t")
""")
    tool.chmod(0o755)
    monkeypatch.setattr(build.prepare_vouchers, "TOOL", str(tool))
    old = tmp_path / "old"
    old.mkdir()
    for f in ("samples.ITS1.seg", "samples.ITS2.seg", "samples.ITS2.1.seg", "samples.18S_V4.seg"):
        (old / f).write_text("old")
    db = sqlite3.connect(old / "datamine.sqlite")
    db.executescript(build.SCHEMA + build.LIKELY_ERRORS + "create table fungal (region int, number int, mark int);")
    db.executemany("insert into sample values (?, ?, ?, ?, '{}')", [(0, "A", "I1", "S1"), (1, "B", "I2", "S2"), (2, "D", "H2", "S3")])
    db.execute("insert into sequence values (?, 2, 1, 0, 0)", [sid("GGGG")])
    db.execute("insert into found values (2, 0, 0, 1)")
    db.commit()
    db.close()
    write_manifest(str(old), "old", {"sequence": 1, "summary": 1}, [{"id": "a"}])

    con = duckdb.connect()
    counted = []
    for name, runs, rows in (("its", ITS, [("I1", "ITS2", "AAAA", 1000), ("I2", "ITS2", "CCCC", 2), ("I1", "ITS2", "GGGG", 1), ("I2", "ITS2", "GGGG", 1), ("I1", "ITS2", "TTTT", 1)]),
                             ("loci", LOCI, [("H1", "18S_V4", "AACC", 7), ("H2", "18S_V4", "AAGG", 5)])):
        (tmp_path / f"{name}.csv").write_text(HEAD + runs)
        con.execute("create or replace table o (run varchar, region varchar, sequence varchar, copies int)")
        con.executemany("insert into o values (?, ?, ?, ?)", rows)
        con.execute(f"copy (select *, 0 as copies_mate, 'closed' as left_edge, 'closed' as right_edge from o) to '{tmp_path}/{name}.parquet' (format parquet)")
        public.main(f"{tmp_path}/{name}.parquet", f"{tmp_path}/{name}.csv", f"{tmp_path}/{name}", parts=2, keep=public.ONE_SAMPLE)
        counted.append((f"{tmp_path}/{name}", f"{tmp_path}/{name}.csv"))
    (tmp_path / "marks").mkdir()
    con.execute(f"copy (select key, 1 as mark from '{tmp_path}/loci/sequences/*.parquet') to '{tmp_path}/marks/0.parquet' (format parquet)")
    con.execute(f"copy (select 'ITS2' as region, hex(?::blob)[1:32]::uuid as sequence_key, 2 as copies, hex(?::blob)[1:32]::uuid as neighbour_key, 900 as neighbour_copies) to '{tmp_path}/errors.parquet' (format parquet)", [sid("CCCC"), sid("GGGG")])
    return tmp_path, old, dict(counted=counted, fungal=f"{tmp_path}/marks", likely_errors=f"{tmp_path}/errors.parquet", most=1)


def test_they_follow_the_editions_own_with_the_editions_samples(made):
    folder, old, given = made
    before = {p: checksum(p) for p in old.iterdir()}
    one_sample.make(str(old), str(folder / "more"), **given)
    one_sample.add(str(old), str(folder / "more"), str(folder / "new"))
    assert before == {p: checksum(p) for p in old.iterdir()}
    db = sqlite3.connect(folder / "new/one_sample.sqlite")
    at = {i: (r, n) for i, r, n in db.execute("select id, region, number from one_sequence")}
    assert set(at) == {sid(x) for x in ("AAAA", "CCCC", "AACC", "AAGG")}, "neither a single read nor what the edition has"
    assert {n // build.PART for r, n in at.values() if r == 2} == {2, 3} and {n // build.PART for r, n in at.values() if r == 4} == {1, 2}
    held = {(r, n): (s, reads) for r, n, s, reads, *_ in db.execute("select * from single")}
    assert {x: held[at[sid(x)]] for x in ("AAAA", "CCCC", "AACC", "AAGG")} == {"AAAA": (0, 1000), "CCCC": (1, 2), "AACC": (0, 7), "AAGG": (2, 5)}
    assert db.execute("select region, number, copies, neighbour, neighbour_copies from one_likely_error").fetchall() == [(*at[sid("CCCC")], 2, sid("GGGG")[:16], 900)]
    assert db.execute("select count(*) from one_fungal").fetchone() == (2,)
    manifest = json.loads((folder / "new/manifest.json").read_text())
    assert manifest["counts"] == {"sequence": 1, "summary": 1, "single": 4}
    assert {"samples.ITS2.2.seg", "samples.ITS2.3.seg", "samples.18S_V4.1.seg", "samples.18S_V4.2.seg", "one_sample.sqlite"} <= set(manifest["files"])
    both = update_specimens.samples_of(folder / "new")
    assert both.execute("select count(*) from sequence").fetchone() == (5,) and both.execute("select sample, reads from found where region = 2 and number = ?", [at[sid("AAAA")][1]]).fetchall() == [(0, 1000)]


def test_what_does_not_fit_the_edition_is_refused(made):
    folder, old, given = made
    with pytest.raises(SystemExit, match="--likely-errors"):
        one_sample.make(str(old), str(folder / "x"), **given | {"likely_errors": None})
    with pytest.raises(SystemExit, match="--fungal"):
        one_sample.make(str(old), str(folder / "x"), **given | {"fungal": None})
    one_sample.make(str(old), str(folder / "more"), **given)
    said = json.loads((folder / "more/one_sample.json").read_text())
    (folder / "more/one_sample.json").write_text(json.dumps(said | {"of": "another"}))
    with pytest.raises(SystemExit, match="other samples"):
        one_sample.add(str(old), str(folder / "more"), str(folder / "new"))
    db = sqlite3.connect(old / "datamine.sqlite")
    db.execute("update sample set study = 'S9' where number = 1")
    db.commit()
    one_sample.make(str(old), str(folder / "z"), **given)  # a sample with runs in two studies has either
    db.execute("update sample set run = 'R9' where number = 1")
    db.commit()
    with pytest.raises(SystemExit, match="1 of its samples"):
        one_sample.make(str(old), str(folder / "y"), **given)


def test_a_run_that_the_edition_has_twice_goes_to_its_first_sample(made):
    folder, old, given = made
    with sqlite3.connect(old / "datamine.sqlite") as db:
        db.execute("insert into sample values (3, 'I1', 'I1', 'S1', '{}')")  # the list of 18S gave it another name than that of ITS
    db.close()
    one_sample.make(str(old), str(folder / "more"), **given)
    one_sample.add(str(old), str(folder / "more"), str(folder / "new"))
    db = sqlite3.connect(folder / "new/one_sample.sqlite")
    assert db.execute("select s.sample from single s join one_sequence q using (region, number) where q.id = ?", [sid("AAAA")]).fetchall() == [(0,)]
