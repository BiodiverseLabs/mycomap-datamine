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


def test_file_names_are_asked_again_and_only_its_kept(tmp_path, monkeypatch):
    asked = []

    def ena(result, query, fields, path):
        asked.append((query, fields))
        path.write_text("run_accession\trun_alias\tsubmitted_ftp\nSRR1\tx\ta/s1_ITS2.fq.gz\nSRR2\ty\ta/s2_16S.fq.gz\n")
    monkeypatch.setattr(update, "ena", ena)
    (tmp_path / "raw/ena").mkdir(parents=True)
    (tmp_path / "raw/ena/file_names_1.tsv").write_text("old\n")
    update.fetch_file_names(tmp_path / "raw", tmp_path)
    assert [q for q, _ in asked] == ['run_alias="*ITS*"',
                                     'run_alias="ena*" AND library_strategy="AMPLICON" AND NOT tax_id=2697049']
    assert {f for _, f in asked} == {"run_accession,run_alias,submitted_ftp"}
    for n in (1, 2):
        assert (tmp_path / f"raw/ena/file_names_{n}.tsv").read_text().splitlines()[1:] == ["SRR1\tx\ta/s1_ITS2.fq.gz"]


def test_a_run_with_a_file_named_for_its_is_kept_whatever_it_is_filed_as(tmp_path, monkeypatch):
    con = duckdb.connect()
    con.execute("""create table t (acc varchar, consent varchar, organism varchar, assay_type varchar, mbases bigint,
        library_name varchar, sample_name varchar, jattr varchar)""")
    con.execute("""insert into t values ('SRR1', 'public', 'soil', 'WGS', 900, 'a', 'b', ''), ('SRR2', 'public', 'soil', 'WGS', 900, 'a', 'b', ''),
        ('SRR3', 'public', 'soil', 'AMPLICON', 900, 'a', 'b', ''), ('SRR4', 'public', 'Fungi', 'RNA-Seq', 900, 'a', 'b', '')""")
    con.execute(f"copy t to '{tmp_path}/source.parquet' (format parquet)")
    monkeypatch.setattr(update, "curl", lambda *a: Path(a[1]).write_bytes((tmp_path / "source.parquet").read_bytes()))
    raw = tmp_path / "raw"
    for d in (raw / "ncbi", raw / "ena", tmp_path / "seen"):
        d.mkdir(parents=True)
    names = lambda f: {r for (r,) in duckdb.execute(f"select acc from read_parquet('{raw}/ncbi/{f}')").fetchall()}
    update.reduce_file("k/one", raw, tmp_path, None)
    assert names("one") == {"SRR3", "SRR4"}
    (raw / "ena/file_names_1.tsv").write_text("run_accession\trun_alias\tsubmitted_ftp\nSRR1\tx\ta/s1_ITS2.fq.gz\n")
    update.reduce_file("k/two", raw, tmp_path, None)
    assert names("two") == {"SRR1", "SRR3", "SRR4"}


def copy_of_ncbi(folder, runs):
    """runs: {accession: release date}"""
    con = duckdb.connect()
    con.execute("""create table t (acc varchar, consent varchar default 'public', releasedate date, center_name varchar default 'me@lab.org',
        attributes struct(k varchar, v varchar)[] default [{'k': 'pi_email_run', 'v': 'x'}, {'k': 'note', 'v': 'ask me@lab.org'}, {'k': 'host', 'v': 'oak'}])""")
    con.executemany("insert into t (acc, releasedate) values (?, ?)", list(runs.items()))
    folder.mkdir(parents=True, exist_ok=True)
    con.execute(f"copy t to '{folder}/one' (format parquet)")


def test_runs_missing_from_ncbis_copy_are_not_taken_for_withdrawn(tmp_path, monkeypatch):
    monkeypatch.setattr(update, "COMMON_DAY", 2)
    monkeypatch.setattr(update, "FIRST_ROWS", tmp_path / "none")
    monkeypatch.setattr(update, "still_public", lambda runs, work: {r for r in runs if r != "A3"})
    raw, today = tmp_path / "raw", dt.date.today()
    day = lambda n: today - dt.timedelta(n)
    held = lambda: {r for (r,) in duckdb.execute(f"select acc from read_parquet('{raw}/ncbi/*')").fetchall()}
    seen = lambda: {r for (r,) in duckdb.execute(f"select acc from read_parquet('{tmp_path}/seen/*')").fetchall()}
    (tmp_path / "seen").mkdir()

    def next_update(runs):
        copy_of_ncbi(raw / "ncbi", runs)
        reach = update.carry_over(raw, tmp_path)
        found = held()
        duckdb.execute(f"copy (select acc as run from read_parquet('{raw}/ncbi/*')) to '{tmp_path}/runs.parquet' (format parquet)")
        update.save_rows(raw, tmp_path / "runs.parquet", raw / "ncbi_kept.parquet")
        return reach, found

    old = {f"A{i}": day(500) for i in range(1, 5)}
    assert next_update({**old, "B1": day(3), "B2": day(3)}) == (day(3), {*old, "B1", "B2"})
    assert duckdb.execute(f"select distinct center_name, attributes from '{raw}/ncbi_kept.parquet'").fetchall() == [
        (None, [{"k": "host", "v": "oak"}])]
    # An older copy that also lacks A2, which is public, and A3, which was withdrawn. C1 is a stray later date.
    for _ in range(2):  # and again the week after
        assert next_update({"A1": day(500), "A4": day(500), "C1": day(1)}) == (day(500), {"A1", "A2", "A4", "B1", "B2", "C1"})
    assert seen() == {"A2", "B1", "B2"}


def test_a_copy_that_lacks_very_much_stops_the_update(tmp_path, monkeypatch):
    monkeypatch.setattr(update, "MANY_MISSING", 1000)
    monkeypatch.setattr(update, "FIRST_ROWS", tmp_path / "none")
    day = dt.date.today() - dt.timedelta(100)
    copy_of_ncbi(tmp_path / "raw/ncbi", {f"A{i}": day for i in range(200)})
    copy_of_ncbi(tmp_path / "k", {f"B{i}": day for i in range(1500)})
    (tmp_path / "k/one").rename(tmp_path / "raw/ncbi_kept.parquet")
    with pytest.raises(RuntimeError, match="too many to believe"):
        update.carry_over(tmp_path / "raw", tmp_path)


def test_ena_is_asked_twice_about_runs_it_leaves_out(tmp_path, monkeypatch):
    answers = ["run_accession\nSRR1\n", "run_accession\nSRR2\n"]
    asked = []

    def curl(*args):
        asked.append((tmp_path / "ask.txt").read_text().rsplit("=", 1)[1])
        return answers.pop(0)
    monkeypatch.setattr(update, "curl", curl)
    assert update.still_public(["SRR1", "SRR2", "SRR3"], tmp_path) == {"SRR1", "SRR2"}
    assert asked == ["SRR1,SRR2,SRR3", "SRR2,SRR3"]


def test_notes_say_when_ncbi_is_behind():
    assert update.late_copy("2026-12-28", DAY) == []
    assert "2026-12-08" in update.late_copy("2026-12-08", DAY)[1]


def test_a_cut_off_answer_from_ena_is_asked_again(tmp_path, monkeypatch):
    answers = [20, 100]  # rows sent, of 100
    monkeypatch.setattr(update.time, "sleep", lambda s: None)

    def curl(*args, tries=5):
        if str(args[2]).endswith("/count"):
            return "count\n100\n"
        Path(args[-1]).write_text("run_accession\ttitle\n" + "SRR\tx\n" * answers.pop(0))
    monkeypatch.setattr(update, "curl", curl)
    update.ena("read_run", "q", "run_accession,title", tmp_path / "a.tsv")
    assert len((tmp_path / "a.tsv").read_text().splitlines()) == 101
    answers[:] = [20] * 4
    with pytest.raises(RuntimeError, match="part of its answer"):
        update.ena("read_run", "q", "run_accession,title", tmp_path / "a.tsv")


def test_runs_are_kept_when_ena_does_not_answer(tmp_path, monkeypatch):
    def curl(*args):
        raise RuntimeError("504")
    monkeypatch.setattr(update, "curl", curl)
    assert update.still_public(["SRR1", "SRR2"], tmp_path) == {"SRR1", "SRR2"}
