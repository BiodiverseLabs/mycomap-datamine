"""A run of MycoMap.org's list whose wells are ready, from its reads to the files for the report and the site."""
import json
import sqlite3
import sys
import tarfile
from pathlib import Path

import duckdb
import pytest

HERE = Path(__file__).parent
sys.path[:0] = [str(HERE.parent), str(HERE)]
import new_runs  # noqa: E402
import wells  # noqa: E402
from test_wells import FLANKS, ITS1, MAIN, OTHER, OTHER1, VARIANT, record, whole  # noqa: E402

READS = {"a": [record(f"m{i}", whole(MAIN)) for i in range(90)] + [record(f"v{i}", whole(VARIANT)) for i in range(25)] + [record(f"o{i}", whole(OTHER, OTHER1)) for i in range(9)],
         "b": [record(f"b{i}", whole(OTHER, OTHER1)) for i in range(30)]}
for _name, _reads in READS.items():
    _reads.append(record(f"noisy_{_name}", whole(ITS1), "5"))     # reads that are all of one quality count as having none


def entry(version=1, md5="", status="ready"):
    def reads(name):
        return [{"primer_pool": "ITS", "name": f"{name}.fastq", "url": f"https://storage.example/{name}?signed={version}", "md5": f"{name}{md5}"}]
    well = lambda place, **more: {"plate": 1, "well": place, "number": 1, "kind": "specimen", **more}
    return {"id": 12, "name": "Run170", "removed": False, "version": version, "reads_status": status, "unplaced_sequences": [], "wells": [
        well("A01", observation="inat:1", sequences=[1, 2], trashed=[], reads=reads("a")), well("H12", observation="inat:2", sequences=[3], trashed=[], reads=reads("b")),
        well("B01"), {**well("C01"), "kind": "empty"}]}


@pytest.fixture
def place(tmp_path, monkeypatch):
    edition, reports = tmp_path / "edition", tmp_path / "reports"
    (edition / "vouchers").mkdir(parents=True)
    reports.mkdir()
    con = duckdb.connect()
    con.execute("create table v (mm_id varchar, observation varchar, record_read varchar, flags varchar, sequence varchar)")
    con.executemany("insert into v values (?, ?, ?, ?, ?)", [("MM1", "inat:1", "main", "", whole(MAIN)), ("MM2", "inat:1", "other", "low, non-target", whole(OTHER, OTHER1)), ("MM3", "inat:2", "main", "", whole(OTHER, OTHER1)),
                                                             ("MM9", "inat:9", "main", "", whole(ITS1))])
    con.execute(f"copy v to '{edition}/vouchers/voucher_sequences.parquet'")
    (tmp_path / "flanks-test.tsv").write_text("boundary\tflank\treach\tshift\tsupport\n" + "".join(f"{b}\t{f}\t0\t0\t9\n" for b, f in FLANKS.items()))

    def fetch(folder, file):
        path = f"{folder}/{wells.local_name(file)}"
        Path(path).write_text("".join(READS[file["name"][0]]))
        return path
    monkeypatch.setattr(wells, "fetch_one", fetch)
    monkeypatch.setattr(wells, "name", lambda run, *_: duckdb.execute(f"copy (select 'ITS2' region, '{OTHER}' sequence, 'Testus' as name) to '{run}/names.parquet'") and None)
    return tmp_path


def listed(place, run):
    db = sqlite3.connect(place / "reports/reports.sqlite")
    db.execute("create table if not exists run (id integer primary key, entry text, made_from text)")
    db.execute("insert or replace into run values (?, ?, null)", (run["id"], json.dumps(run)))
    db.commit()


def clean(place, monkeypatch, now):
    monkeypatch.setattr(new_runs, "ask", lambda *_: now)
    return new_runs.main(str(place / "edition"), str(place / "reports"), str(place / "flanks-test.tsv"), "", "", 2)


def test_a_ready_run_is_cleaned_once_and_again_only_when_its_reads_changed(place, monkeypatch):
    listed(place, entry(status="copying"))
    assert clean(place, monkeypatch, entry()) is None, "not before its reads are ready"
    listed(place, entry())
    assert clean(place, monkeypatch, entry()) == 12
    done = place / "reports/wells/12"
    assert sorted(p.name for p in done.iterdir()) == sorted([*new_runs.KEPT, "reads.json"]) and [p.name for p in done.parent.iterdir() if p.name != ".tries.json"] == ["12"], "the reads themselves are not kept"
    text = (done / "reads.json").read_text()
    assert "storage.example" not in text and MAIN not in text and json.loads(text)["version"] == 1
    found = {(o, s): rest for o, s, *rest in duckdb.execute(f"select observation, sequence, reads, belongs, standing, carryover, in_consensus from '{done}/finds.parquet' where region = 'ITS2'").fetchall()}
    assert found["inat:1", VARIANT] == [25, "own", "kept", False, False]
    assert found["inat:1", OTHER] == [9, "other", "kept", True, True], "the validated sequence of a specimen on the plate"
    assert duckdb.execute(f"select count(*) from '{done}/wells.parquet'").fetchone() == (2,), "wells without reads are not guessed at"
    listed(place, entry(version=2))
    assert clean(place, monkeypatch, entry(version=2)) is None, "the same reads under a new version"
    listed(place, entry(version=3, md5="new"))
    assert clean(place, monkeypatch, entry(version=3, md5="new")) == 12


def test_a_read_in_two_wells_counts_in_one_at_most(place, monkeypatch):
    both = [record(f"both{i}", whole(OTHER, OTHER1)) for i in range(20)]
    cut_elsewhere = [record(f"both{i}", whole(OTHER, OTHER1)[9:] + "ACGTACGTA") for i in range(20)]
    monkeypatch.setitem(READS, "a", READS["a"] + both)
    monkeypatch.setitem(READS, "b", READS["b"] + cut_elsewhere)
    listed(place, entry())
    clean(place, monkeypatch, entry())
    done = place / "reports/wells/12"
    reads = dict(duckdb.execute(f"select observation, reads from '{done}/finds.parquet' where region = 'ITS2' and sequence = '{OTHER}'").fetchall())
    assert reads == {"inat:1": 9, "inat:2": 30}
    assert json.loads((done / "wells.json").read_text())["in_two_wells"] == 20
    now = entry(version=2, md5="new")
    now["wells"][0].update(plate=10, well="C05")
    now["wells"][1].update(plate=4, well="C05")
    listed(place, now)
    clean(place, monkeypatch, now)
    reads = dict(duckdb.execute(f"select observation, reads from '{done}/finds.parquet' where region = 'ITS2' and sequence = '{OTHER}'").fetchall())
    assert reads == {"inat:1": 9, "inat:2": 50}, "of plates 4 and 10 they are plate 4's"


def test_a_run_that_was_read_before_that_rule_is_read_again_after_the_unread_ones(place, monkeypatch):
    listed(place, entry())
    clean(place, monkeypatch, entry())
    path = place / "reports/wells/12/reads.json"
    path.write_text(json.dumps({k: v for k, v in json.loads(path.read_text()).items() if k != "apart"}))
    listed(place, {**entry(), "id": 13, "name": "Run171"})
    reports = str(place / "reports")
    assert new_runs.next_run(reports) == 13 and new_runs.next_run(reports, "12") == 12
    assert clean(place, monkeypatch, entry()) == 13 and clean(place, monkeypatch, entry()) == 12 and new_runs.next_run(reports) is None


def test_a_run_that_was_read_with_other_flanks_is_read_again_after_the_unread_ones(place, monkeypatch):
    listed(place, entry())
    clean(place, monkeypatch, entry())
    listed(place, {**entry(), "id": 13, "name": "Run171"})
    reports = str(place / "reports")
    assert new_runs.next_run(reports, "12", "flanks-test") is None and new_runs.next_run(reports, "12", "flanks-newer") == 12
    assert new_runs.next_run(reports, "all", "flanks-newer") == 13


def test_the_original_files_are_left_to_be_stored_once_and_without_addresses(place, monkeypatch):
    listed(place, entry())
    clean(place, monkeypatch, entry())
    folder = place / "reports/originals"
    assert not folder.exists(), "only where that is switched on"
    folder.mkdir()
    listed(place, entry(version=2, md5="new"))
    clean(place, monkeypatch, entry(version=2, md5="new"))
    (path,) = folder.glob("run-*.tar")
    assert path.name.startswith("run-12-version-2-") and path.stat().st_mode & 0o777 == 0o600
    with tarfile.open(path) as t:
        said = t.extractfile("entry.json").read().decode()
        files = sorted(t.extractfile(n).read().decode() for n in t.getnames() if n.startswith("files/"))
    assert files == sorted("".join(r) for r in READS.values()), "every file as it came"
    assert "storage.example" not in said and [w["reads"][0]["md5"] for w in json.loads(said)["wells"] if w["reads"]] == ["anew", "bnew"]
    path.unlink()
    (place / "flanks-newer.tsv").write_text((place / "flanks-test.tsv").read_text())
    assert new_runs.main(str(place / "edition"), str(place / "reports"), str(place / "flanks-newer.tsv"), "", "", 2) == 12, "read again with other flanks"
    assert not list(folder.glob("run-*")), "the same files are not stored twice"


def test_only_the_runs_that_may_be_read_are(place):
    listed(place, entry())
    reports = str(place / "reports")
    assert new_runs.next_run(reports, "Run1,Run999") is None
    run = new_runs.next_run(reports, "all")
    db = sqlite3.connect(f"{reports}/reports.sqlite")
    name = json.loads(db.execute("select entry from run where id = ?", (run,)).fetchone()[0])["name"]
    assert new_runs.next_run(reports, f"Run999, {name}") == run
    assert new_runs.next_run(reports, f"999,{run}") == run and new_runs.next_run(reports, "1,2") is None, "by its number too"


def test_a_name_with_a_plus_allows_that_run_and_all_later_ones_of_its_kind():
    def allowed(name, only="Run150,Run171+"):
        return new_runs.may_be_read(300, name, set(only.split(",")))
    assert [n for n in ("Run150", "Run151", "Run17", "Run170", "Run171", "Run172", "Run200_Summary", "Run1000") if allowed(n)] == ["Run150", "Run171", "Run172", "Run200_Summary", "Run1000"]
    assert not allowed("Rerun172") and not allowed("Type172") and not allowed("FM_Summary") and allowed("Rerun027", "Rerun026+")


def test_a_run_that_was_taken_back_or_is_not_ready_any_more_is_left(place, monkeypatch):
    listed(place, {"id": 12, "removed": True, "version": 2})
    assert clean(place, monkeypatch, entry()) is None
    listed(place, entry())
    assert clean(place, monkeypatch, None) is None and clean(place, monkeypatch, entry(status="copying")) is None
    assert not (place / "reports/wells").exists()


def test_a_run_that_fails_leaves_nothing_behind(place, monkeypatch):
    listed(place, entry())
    monkeypatch.setattr(wells, "sort", lambda *_: 1 / 0)
    with pytest.raises(ZeroDivisionError):
        clean(place, monkeypatch, entry())
    assert [p.name for p in (place / "reports/wells").iterdir()] == [".tries.json"]


def test_a_run_that_fails_does_not_keep_the_others_waiting(place, monkeypatch):
    other = {**entry(md5="z"), "id": 13, "name": "Run171"}
    listed(place, entry())
    listed(place, other)
    works = wells.sort
    monkeypatch.setattr(wells, "sort", lambda *_: 1 / 0)
    with pytest.raises(ZeroDivisionError):
        clean(place, monkeypatch, entry())
    monkeypatch.setattr(wells, "sort", works)
    assert clean(place, monkeypatch, other) == 13
    monkeypatch.setattr(wells, "sort", lambda *_: 1 / 0)
    for _ in range(new_runs.TRIES - 1):
        with pytest.raises(ZeroDivisionError):
            clean(place, monkeypatch, entry())
    with pytest.raises(SystemExit, match="3 tries: 12"):
        clean(place, monkeypatch, entry())
    monkeypatch.setattr(wells, "sort", works)
    listed(place, entry(md5="new"))
    assert clean(place, monkeypatch, entry(md5="new")) == 12, "other reads get their own tries"
    assert new_runs.tries_of(place / "reports") == {}
