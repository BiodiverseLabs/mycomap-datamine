import datetime as dt
import sys
from pathlib import Path

import duckdb
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import update_loci

DAY = dt.date(2027, 1, 4)


def table(path, rows):
    """rows: (run, study, sample_unit, locus, target, repeat_of)"""
    con = duckdb.connect()
    con.execute("""create table t (run varchar, study varchar, sample_unit varchar, locus varchar, target varchar, repeat_of varchar,
        released date default date '2026-12-01', read_count bigint default 10, study_title varchar default 'A | title')""")
    if rows:
        con.executemany("insert into t (run, study, sample_unit, locus, target, repeat_of) values (?, ?, ?, ?, ?, ?)", rows)
    con.execute(f"copy t to '{path}' (format parquet)")


def compared(tmp_path, old, new, seen):
    table(tmp_path / "old.parquet", old)
    table(tmp_path / "new.parquet", new)
    (tmp_path / "seen").mkdir()
    con = duckdb.connect()
    con.execute("create table s (acc varchar, consent varchar)")
    if seen:
        con.executemany("insert into s values (?, ?)", seen)
    con.execute(f"copy s to '{tmp_path}/seen/a.parquet' (format parquet)")
    update_loci.compare(con, tmp_path / "old.parquet", tmp_path / "new.parquet", tmp_path / "seen", DAY)
    return con


OLD = [("R1", "S1", "A", "SSU", "fungi", None), ("R1", "S1", "A", "LSU", "fungi", None), ("R2", "S1", "B", "SSU", "fungi", None),
       ("R3", "S1", "C", "SSU", "fungi", None)]


def test_says_what_is_new_and_gone(tmp_path):
    new = [("R1", "S1", "A", "SSU", "fungi", None),  # its LSU is gone, its SSU is not
           ("R4", "S1", "A", "SSU", "fungi", None),  # another run of a known sample
           ("R5", "S2", "D", "SSU", "fungi", None), ("R5", "S2", "D", "TEF1", "fungi", None),
           ("R6", "S3", "E", "SSU", "other", None), ("R7", "S2", "F", "SSU", "fungi", "R5")]
    con = compared(tmp_path, OLD, new, [("R1", "public"), ("R3", "private")])
    assert dict(con.execute("select run || locus, reason from gone").fetchall()) == {
        "R1LSU": "no longer counted for this locus", "R2SSU": "withdrawn", "R3SSU": "no longer public"}
    r, text = update_loci.report(con, DAY, dt.date(2026, 12, 28), {})
    loci = {x["locus"]: x for x in r["loci"]}
    assert loci["SSU"] == dict(locus="SSU", studies=2, samples=2, reads=30, new_studies=1, new_samples=1, gone_samples=2)
    assert loci["LSU"]["samples"] == 0 and loci["LSU"]["gone_samples"] == 1
    assert loci["TEF1"]["new_studies"] == 1
    assert "| [S2](https://www.ncbi.nlm.nih.gov/sra/?term=S2) | A title | SSU, TEF1 | 1 |" in text
    assert "S3" not in text


def test_first_update_calls_nothing_new(tmp_path):
    con = compared(tmp_path, [], OLD, [])
    r, text = update_loci.report(con, DAY, None, {})
    assert r["loci"][0]["samples"] == 3 and r["loci"][0]["new_samples"] is None
    assert "New" not in text


def test_too_many_withdrawn_stops(tmp_path):
    con = compared(tmp_path, [(f"R{i}", "S", f"{i}", "SSU", "fungi", None) for i in range(200)], [], [])
    with pytest.raises(RuntimeError):
        update_loci.check(con)
