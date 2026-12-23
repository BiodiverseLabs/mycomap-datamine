import sys
from pathlib import Path

import duckdb
import pytest

sys.path.insert(0, str(Path(__file__).parents[1]))
from run_list import run_list  # noqa: E402


@pytest.fixture
def listed(tmp_path):
    con = duckdb.connect()

    def save(name, columns, rows):
        con.execute(f"create or replace table t ({', '.join(c + ' varchar' for c in columns.split())})")
        con.executemany(f"insert into t values ({', '.join('?' * len(columns.split()))})", rows)
        con.execute(f"copy t to '{tmp_path}/{name}.parquet' (format parquet)")

    save("runs", "run biosample study status platform center_name", [
        (r, b, "A", s, "ILLUMINA", "X") for r, b, s in [
            ("r1", "b1", "ready"), ("r2", "b1", "ready"), ("r3", "b1", "ready"), ("r4", "b2", "ready"), ("r5", "b3", "ready"),
            ("r6", "b4", "other organisms"), ("r7", "b5", "ready"), ("r8", "b6", "ready")]])
    save("sample_units", "run sample_unit unit_from repeat_of", [
        ("r1", "b1/soil1", "library name", None), ("r2", "b1/soil2", "library name", None), ("r3", "b1/soil2", "library name", "r2"),
        ("r4", "b2", "record", None), ("r5", "b3", "record", "r6"), ("r7", "b5", "record", None)])
    save("sample_terms", "sample sample_role", [("b1", "sample"), ("b2", "mixed"), ("b3", "sample"), ("b5", "mixed"), ("b6", "mock")])
    save("run_roles", "run control_role", [("r4", "negative")])
    save("copies", "run copy_of", [("r7", "r3"), ("r8", "gone")])     # r3 is itself a repeat of r2
    save("groups", "study study_group", [("A", "G")])
    listed = {r[0]: r[1:] for r in run_list(con, tmp_path, tmp_path).select("run, sample, biosample, control_role, sample_from").fetchall()}
    listed["copies"] = dict(run_list(con, tmp_path, tmp_path, f"{tmp_path}/groups.parquet", f"{tmp_path}/copies.parquet").select(
        "run, study_group").fetchall())
    return listed


def test_samples_filed_under_one_biosample_are_counted_apart(listed):
    assert listed["r1"][:2] == ("b1/soil1", "b1") and listed["r2"][:2] == ("b1/soil2", "b1")


def test_a_repeat_is_left_out_only_if_its_original_is_listed(listed):
    assert "r3" not in listed and "r6" not in listed and "r5" in listed


def test_role_comes_from_the_run_first_and_mixed_is_unknown(listed):
    assert [listed[r][2] for r in ("r4", "r7", "r8", "r1")] == ["negative", "unknown", "mock", "sample"]


def test_a_run_without_a_unit_falls_back_to_its_biosample(listed):
    assert listed["r8"][0] == "b6"


def test_a_run_copied_into_another_study_is_left_out_if_any_original_is_listed(listed):
    assert "r7" in listed and set(listed["copies"]) == {"r1", "r2", "r4", "r5", "r8"}


def test_study_group_comes_from_the_groups_file(listed):
    assert set(listed["copies"].values()) == {"G"}
