import sys
from hashlib import sha256
from pathlib import Path

import duckdb
import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))
from control_tables import build


@pytest.fixture
def con(tmp_path):
    con = duckdb.connect()
    copy = lambda sql, name: con.execute(f"copy ({sql}) to '{tmp_path / name}'")
    copy("""select * from (values ('B1','S1','X1','ready'), ('B2','S1','X2','ready'), ('B3','S1',null,'ready'), ('M1','S1','X4','ready'),
        ('R1','S1','X5','ready'), ('N1','S2','X6','not ITS by its reads'), ('B4','S2','X7','ready'),
        ('T1','S3','X8','ready'), ('R2','S2','X9','ready')) t(run, study, biosample, status)""", "runs.parquet")
    copy("""select * from (values ('B1','negative','Illumina MiSeq sequencing: Extraction blank 1','experiment_title'), ('B2','negative','NTC2_ITS','library_name'),
        ('B3','negative','BLANK3','library_name'), ('M1','mock','Zymo mock','sample_name'), ('N1','negative','blank','sample_name'),
        ('B4','negative','Soil_Negative-control','library_name')) t(run, control_role, control_role_original, control_role_from)""", "roles.parquet")
    copy("""select *, 'closed' left_edge, 'closed' right_edge, 0 copies_mate from (values ('B1','ITS2','ACGT',5), ('B2','ITS2','ACGT',2), ('M1','ITS2','ACGT',90),
        ('M1','ITS1','GGCC',7), ('B1','ITS','ACGTACGT',4), ('R1','ITS2','TTTT',50)) t(run, region, sequence, copies)""", "obs.parquet")
    copy("""select * from (values ('X1','negative','Extraction blank 1','sample_title'), ('X5','sample',null,null), ('X8','negative','sterile water','env_medium'),
        ('X9','mixed','blank_1','library_name')) t(sample, sample_role, sample_role_original, sample_role_from)""", "terms.parquet")
    (tmp_path / "opened.csv").write_text("run,reads_opened\nB1,10\nB2,8\nB3,3\nM1,100\n")
    (tmp_path / "doubts.csv").write_text("study,control_role,doubt\nS2,negative,may be a treatment\n")
    build(con, *(tmp_path / n for n in ("runs.parquet", "roles.parquet", "terms.parquet", "obs.parquet", "opened.csv", "doubts.csv")))
    return con


def test_one_row_per_ready_control_run(con):
    rows = con.execute("select run, sample, kind, words, step, known_from, doubt from control_samples order by run").fetchall()
    assert rows == [("B1", "X1", "negative", "Extraction blank 1", "extraction", "experiment title", None), ("B2", "X2", "negative", "NTC2_ITS", "PCR", "library name", None),
                    ("B3", "B3", "negative", "BLANK3", None, "library name", None), ("B4", "X7", "negative", "Soil_Negative-control", None, "library name", "may be a treatment"),
                    ("M1", "X4", "positive", "Zymo mock", None, "sample name", None),
                    ("T1", "X8", "negative", "sterile water", None, "environmental medium", None)]


def test_empty_is_not_the_same_as_unread(con):
    assert con.execute("select its1_reads, its2_reads from control_samples where run = 'B3'").fetchall() == [(0, 0)]
    assert con.execute("select its1_reads, its2_reads from control_samples where run = 'B4'").fetchall() == [(None, None)]


def test_sequences_keep_negative_and_positive_apart(con):
    rows = con.execute("select * exclude (study) from control_sequences order by region desc").fetchall()
    assert rows == [(sha256(b"ACGT").hexdigest(), "ITS2", 7, 2, 90, 1), (sha256(b"GGCC").hexdigest(), "ITS1", 0, 0, 7, 1)]
