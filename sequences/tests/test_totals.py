import sys
from pathlib import Path

import duckdb
import pytest

sys.path.insert(0, str(Path(__file__).parents[1]))
import totals  # noqa: E402
from common import sequence_key  # noqa: E402

RUNS = """run,sample,study,control_role,platform
r1,s1,A,sample,ILLUMINA
r2,s2,A,sample,ILLUMINA
r3,s3,B,sample,PACBIO_SMRT
r4,s4,B,mock,ILLUMINA
r5,s1,C,sample,ILLUMINA
"""
SEEN = [("r1", "ACGT", 5), ("r2", "ACGT", 1), ("r2", "ACGA", 2), ("r3", "ACGT", 3), ("r3", "TTTT", 1), ("r4", "ACGA", 9),
        ("r5", "ACGT", 4)]


@pytest.fixture
def files(tmp_path):
    con = duckdb.connect()
    write(con, tmp_path, SEEN)
    return con, tmp_path


def write(con, d, seen):
    (d / "runs.csv").write_text(RUNS)
    con.execute("create or replace table t (run varchar, sequence varchar, copies int)")
    con.executemany("insert into t values (?, ?, ?)", seen)
    con.execute(f"copy (select *, 'ITS2' region, 'closed' left_edge, 'closed' right_edge, 0 copies_mate from t) to '{d}/o.parquet' (format parquet)")


def rows(con, path):
    return con.execute(f"select * from '{path}' order by sequence_key").fetchall()


def test_counts(files):
    con, d = files
    totals.segments(con, d / "seg", d / "o.parquet", d / "runs.csv")
    totals.build(con, d / "seg", d / "all.parquet")
    got = {r[0]: r[1:] for r in con.execute(f"""select sequence, sequence_key::varchar, full_copies, full_samples, full_studies,
        full_platforms, control_copies from '{d}/all.parquet'""").fetchall()}
    # sample s1 is in studies A and C, and counts once
    assert got["ACGT"] == (str(sequence_key("ACGT")), 13, 3, 3, 2, None)
    assert got["ACGA"][1:] == (2, 1, 1, 1, 9)


def test_add_replace_and_drop_equal_a_clean_build(files):
    con, d = files
    totals.segments(con, d / "seg", d / "o.parquet", d / "runs.csv", ["A"])
    totals.build(con, d / "seg", d / "t.parquet")
    totals.replace(con, d / "seg", d / "t.parquet", d / "o.parquet", d / "runs.csv", ["B", "C"])
    totals.segments(con, d / "clean", d / "o.parquet", d / "runs.csv")
    totals.build(con, d / "clean", d / "c.parquet")
    assert rows(con, d / "t.parquet") == rows(con, d / "c.parquet")

    changed = [("r3", "ACGT", 8), ("r3", "GGGG", 1)] + [r for r in SEEN if r[0] not in ("r3", "r4")]     # B loses TTTT and its mock
    write(con, d, changed)
    totals.replace(con, d / "seg", d / "t.parquet", d / "o.parquet", d / "runs.csv", ["B"])
    totals.segments(con, d / "clean2", d / "o.parquet", d / "runs.csv")
    totals.build(con, d / "clean2", d / "c.parquet")
    assert rows(con, d / "t.parquet") == rows(con, d / "c.parquet")

    totals.drop(con, d / "seg", d / "t.parquet", ["A"])
    totals.segments(con, d / "clean3", d / "o.parquet", d / "runs.csv", ["B", "C"])
    totals.build(con, d / "clean3", d / "c.parquet")
    assert rows(con, d / "t.parquet") == rows(con, d / "c.parquet")


def test_studies_that_share_data_count_once(files):
    con, d = files
    groups = {"A": "A", "B": "B", "C": "A"}
    lines = RUNS.split()
    (d / "grouped.csv").write_text("\n".join([lines[0] + ",study_group"] + [f"{x},{groups[x.split(',')[2]]}" for x in lines[1:]]) + "\n")
    totals.segments(con, d / "seg", d / "o.parquet", d / "grouped.csv")
    totals.build(con, d / "seg", d / "g.parquet")
    assert con.execute(f"select full_copies, full_samples, full_studies from '{d}/g.parquet' where sequence = 'ACGT'").fetchone() == (13, 3, 2)
