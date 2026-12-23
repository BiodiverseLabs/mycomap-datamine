import csv
import datetime as dt
import gzip
import json
import sys
from pathlib import Path

import duckdb
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import update

DAY = dt.date(2026, 12, 29)


def gz(path, *lines):
    with gzip.open(path, "wt") as fh:
        fh.write("\n".join(lines) + "\n")


def read(path):
    return gzip.open(path, "rt").read().splitlines()


def test_changed_records_replace_old_ones(tmp_path):
    gz(tmp_path / "2020-01-01.tsv.gz", "run_accession\ttitle", "SRR1\told", "SRR11\tkeep")
    gz(tmp_path / "2020-02-01.tsv.gz", "run_accession\ttitle", "SRR2\tkeep")
    new = tmp_path / "new.tsv"
    new.write_text("run_accession\ttitle\nSRR1\tnew\nSRR3\tadded\n")
    assert update.replace_records(tmp_path, new, "update-x") == 2
    assert read(tmp_path / "2020-01-01.tsv.gz") == ["run_accession\ttitle", "SRR11\tkeep"]
    assert read(tmp_path / "2020-02-01.tsv.gz") == ["run_accession\ttitle", "SRR2\tkeep"]
    assert read(tmp_path / "update-x.tsv.gz") == ["run_accession\ttitle", "SRR1\tnew", "SRR3\tadded"]


def test_records_with_other_columns_are_refused(tmp_path):
    gz(tmp_path / "2020-01-01.tsv.gz", "run_accession\tother", "SRR1\told")
    new = tmp_path / "new.tsv"
    new.write_text("run_accession\ttitle\nSRR1\tnew\n")
    with pytest.raises(RuntimeError):
        update.replace_records(tmp_path, new, "update-x")


def test_fields_match_fetch_script():
    runs, studies = update.fetch_script_fields()
    assert "library_construction_protocol" in runs and "study_description" in studies


def parquet(path, rows, cols):
    values = ", ".join("(" + ", ".join("NULL" if v is None else f"'{v}'" for v in r) + ")" for r in rows)
    duckdb.connect().execute(f"copy (select * from (values {values}) t({cols})) to '{path}' (format parquet)")


COLS = "run, study, bioproject, biosample, status, released, country, title_x"


@pytest.fixture
def con(tmp_path):
    (tmp_path / "seen").mkdir()
    parquet(tmp_path / "old.parquet", [
        ("SRR1", "SRP1", "P1", "S1", "ready", "2020-01-01", "USA", "a"),
        ("SRR2", "SRP1", "P1", "S2", "ready", "2020-01-01", "USA", "a"),
        ("SRR3", "SRP2", "P2", "S3", "ready", "2020-01-01", "USA", "a"),
        ("SRR4", "SRP2", "P2", "S4", "check each run", "2020-01-01", None, "a"),
        ("SRR5", "SRP2", "P2", "S5", "ready", "2020-01-01", "USA", "a")], COLS)
    parquet(tmp_path / "new.parquet", [
        ("SRR1", "SRP1", "P1", "S1", "ready", "2020-01-01", "USA", "b"),
        ("SRR4", "SRP2", "P2", "S4", "ready", "2020-01-01", "Canada", "a"),
        ("SRR9", "SRP9", "P9", "S9", "ready", "2026-12-24", "USA", "a")], COLS)
    parquet(tmp_path / "seen/a.parquet", [("SRR1", "public"), ("SRR3", "controlled"), ("SRR4", "public"), ("SRR5", "public")], "acc, consent")
    parquet(tmp_path / "studies.parquet", [("SRP9", "Soil | fungi\nof Ohio")], "study, title")
    parquet(tmp_path / "sample_units.parquet", [("SRR1", "S1"), ("SRR4", "S4"), ("SRR9", "S9")], "run, sample_unit")
    con = duckdb.connect()
    update.compare(con, tmp_path / "old.parquet", tmp_path / "new.parquet", tmp_path / "seen", DAY)
    return con


def test_compare(con):
    assert con.execute("select run from added").fetchall() == [("SRR9",)]
    assert dict(con.execute("select run, reason from gone").fetchall()) == {
        "SRR2": "withdrawn", "SRR3": "no longer public", "SRR5": "record changed, no longer matches"}
    assert con.execute("select run, field, old, new from changed order by field").fetchall() == [
        ("SRR4", "country", None, "Canada"), ("SRR4", "status", "check each run", "ready")]


def test_report(con, tmp_path):
    parquet(tmp_path / "old_units.parquet", [("SRR1", "S1"), ("SRR2", "S1"), ("SRR3", "S3"), ("SRR4", "S4"), ("SRR5", "S5")], "run, sample_unit")
    r, text = update.report(con, tmp_path, DAY, dt.date(2026, 12, 22), {"opened": 1, "waiting": 0}, old_units=tmp_path / "old_units.parquet")
    assert (r["added_ready_samples"], r["new_ready_studies"], r["newly_ready_samples"], r["changed_samples"]) == (1, 1, 1, 1)
    assert r["ready_samples"] == 3
    assert r["gone_samples"] == 2  # SRR2 left, but its sample still has SRR1
    assert "| Soil fungi of Ohio | 1 | 1 | USA |" in text
    assert " runs" not in text.lower()  # people see one number, samples
    json.dumps(r)


def test_runs_of_one_sample_count_once(tmp_path):
    (tmp_path / "seen").mkdir()
    parquet(tmp_path / "old.parquet", [("SRR1", "SRP1", "P1", "S1", "ready", "2020-01-01", "USA", "a")], COLS)
    parquet(tmp_path / "new.parquet", [(f"SRR{i}", "SRP1", "P1", "S1", "ready", "2020-01-01", "USA", "a") for i in (1, 2, 3, 4)], COLS)
    parquet(tmp_path / "seen/a.parquet", [("SRR1", "public")], "acc, consent")
    parquet(tmp_path / "studies.parquet", [("SRP1", "x")], "study, title")
    parquet(tmp_path / "sample_units.parquet", [("SRR1", "S1"), ("SRR2", "S1"), ("SRR3", "S2"), ("SRR4", "S2")], "run, sample_unit")
    con = duckdb.connect()
    update.compare(con, tmp_path / "old.parquet", tmp_path / "new.parquet", tmp_path / "seen", DAY)
    r, _ = update.report(con, tmp_path, DAY, dt.date(2026, 12, 22), {})
    assert (r["ready_samples"], r["added_samples"]) == (2, 1)


def test_mass_withdrawal_stops_the_update(con):
    update.check(con, 5)  # small numbers are fine
    con.execute("insert into gone select 'X' || i, 's', 'b', 'c', 'ready', '2020-01-01', current_date, 'withdrawn' from range(100) t(i)")
    with pytest.raises(RuntimeError):
        update.check(con, 1000)


def test_failed_attempts_on_recent_runs_are_retried(tmp_path):
    parquet(tmp_path / "runs.parquet", [("SRR1", "2026-12-20"), ("SRR2", "2026-12-20"), ("SRR3", "2020-01-01")], "run, released")
    duckdb.execute(f"copy (select run, released::date released from '{tmp_path}/runs.parquet') to '{tmp_path}/r.parquet'")
    calls = tmp_path / "calls.csv"
    calls.write_text("run,status\nSRR1,ok\nSRR2,not downloadable\nSRR3,not downloadable\n")
    update.drop_retries(calls, tmp_path / "r.parquet", DAY)
    assert [r["run"] for r in csv.DictReader(calls.open())] == ["SRR1", "SRR3"]


def test_newest_first(tmp_path):
    duckdb.execute(f"""copy (select * from (values ('SRR1', date '2020-01-01'), ('SRR2', date '2026-01-01'),
        ('SRR3', date '2026-02-01')) t(run, released)) to '{tmp_path}/r.parquet'""")
    (tmp_path / "todo.csv").write_text("run\nSRR1\nSRR2\nSRR3\n")
    (tmp_path / "calls.csv").write_text("run,status\nSRR3,ok\n")
    assert update.newest_first(tmp_path / "todo.csv", tmp_path / "r.parquet", tmp_path / "calls.csv", 1, tmp_path / "next.csv") == (1, 1)
    assert (tmp_path / "next.csv").read_text().split() == ["run", "SRR2"]
    assert len((tmp_path / "todo.csv").read_text().split()) == 4  # the full list stays, to count what is left


def test_calls_get_one_kind_of_line_ending(tmp_path):
    calls = tmp_path / "calls.csv"
    calls.write_bytes(b"run,status\nSRR1,ok\nSRR2,ok\r\n")
    update.drop_retries(calls, tmp_path / "none.parquet", DAY)  # the first update has no earlier catalog
    assert calls.read_bytes() == b"run,status\nSRR1,ok\nSRR2,ok\n"
