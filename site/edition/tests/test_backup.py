import contextlib
import datetime
import gzip
import os
import sqlite3
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "deploy"))
import backup  # noqa: E402

TODAY = datetime.date(2027, 1, 20)


def rows(file):
    with contextlib.closing(sqlite3.connect(file)) as db:
        return [r[0] for r in db.execute("select x from t order by x")]


@pytest.fixture
def site(tmp_path, monkeypatch):
    """The files as the running site has them: open, with what was written last still in the -wal file."""
    monkeypatch.setattr(backup, "STATE", str(tmp_path / "lib"))
    monkeypatch.setattr(backup, "FOLDER", str(tmp_path / "copies"))
    (tmp_path / "copies").mkdir()
    open_files = {}
    for name, file in backup.FILES.items():
        path = tmp_path / "lib" / file
        path.parent.mkdir(parents=True, exist_ok=True)
        db = open_files[name] = sqlite3.connect(path)
        db.executescript("pragma journal_mode = wal; create table t (x text)")
        db.execute("insert into t values (?)", (name,))
        db.commit()
        assert os.path.getsize(f"{path}-wal") > 0
    yield open_files
    for db in open_files.values():
        db.close()


def test_every_file_is_copied_while_the_site_has_it_open(site, tmp_path):
    assert backup.make(TODAY) == 0
    assert [(n, d) for n, d, _ in backup.copies()] == [(n, "2027-01-20") for n in ("account", "cited", "feedback", "searches", "uploads")]
    for name, _, path in backup.copies():
        (tmp_path / "x").write_bytes(gzip.decompress(open(path, "rb").read()))
        assert rows(tmp_path / "x") == [name]
    assert len(os.listdir(backup.FOLDER)) == len(backup.FILES), "nothing half made is left"


def test_copies_are_kept_two_weeks_and_other_files_are_left_alone(site):
    for days in range(20, 0, -1):
        assert backup.make(TODAY - datetime.timedelta(days=days)) == 0
    open(os.path.join(backup.FOLDER, "notes-2020-01-01.sqlite.gz"), "w").close()
    assert backup.make(TODAY) == 0
    dates = [d for n, d, _ in backup.copies() if n == "searches"]
    assert len(dates) == backup.KEEP == 14 and dates[0] == "2027-01-07" and dates[-1] == "2027-01-20"
    assert os.path.exists(os.path.join(backup.FOLDER, "notes-2020-01-01.sqlite.gz"))


def test_a_damaged_file_fails_the_run_keeps_its_old_copies_and_spares_the_others(site):
    old = TODAY - datetime.timedelta(days=40)
    assert backup.make(old) == 0
    site["searches"].close()
    file = os.path.join(backup.STATE, backup.FILES["searches"])
    for end in ("-wal", "-shm"):
        with contextlib.suppress(FileNotFoundError):
            os.remove(file + end)
    with open(file, "wb") as f:
        f.write(b"not a database" * 1000)
    assert backup.make(TODAY) == 1
    assert [(n, d) for n, d, _ in backup.copies()] == [("account", "2027-01-20"), ("cited", "2027-01-20"), ("feedback", "2027-01-20"), ("searches", "2026-12-11"), ("uploads", "2027-01-20")]


def test_a_file_the_site_has_not_made_yet_is_no_failure(site):
    site["feedback"].close()
    os.remove(os.path.join(backup.STATE, backup.FILES["feedback"]))
    assert backup.make(TODAY) == 0


def test_a_copy_can_be_put_back_and_what_was_there_is_kept(site):
    assert backup.make(TODAY) == 0
    site["searches"].execute("delete from t")
    site["searches"].commit()
    file = os.path.join(backup.STATE, backup.FILES["searches"])
    backup.restore("searches", "2027-01-20")
    assert rows(file) == ["searches"]
    assert os.stat(file).st_mode & 0o077 == 0
    aside = [f for f in os.listdir(os.path.dirname(file)) if ".before-restore-" in f and not f.endswith(("-wal", "-shm"))]
    assert len(aside) == 1 and rows(os.path.join(os.path.dirname(file), aside[0])) == []


def test_a_restore_names_a_file_and_a_day(site):
    for wrong in (("../searches", "2027-01-20"), ("searches", "../../x")):
        with pytest.raises(SystemExit):
            backup.restore(*wrong)
    with pytest.raises(FileNotFoundError):
        backup.restore("searches", "2020-01-01")
    assert rows(os.path.join(backup.STATE, backup.FILES["searches"])) == ["searches"]
