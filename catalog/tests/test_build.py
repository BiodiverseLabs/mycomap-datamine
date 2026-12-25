import sys
from pathlib import Path

import duckdb

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import build  # noqa: E402


def test_coordinates_that_mean_nothing_place_no_run(tmp_path):
    con = duckdb.connect()
    con.execute("create table located as select * from (values ('S1', '38.28 N 74.1 W', '38.28', '-74.1'), ('S2', '45 N 70 W', '45', '-70')) t(sra_study, latlon_text, lat_text, lon_text)")
    (tmp_path / "w.csv").write_text('study,reason\nS1,"counts up, from sample to sample"\n')
    build.forget_wrong_coordinates(con, tmp_path / "w.csv")
    assert con.execute("from located order by 1").fetchall() == [("S1", None, None, None), ("S2", "45 N 70 W", "45", "-70")]


def test_every_listed_study_has_a_reason():
    rows = duckdb.connect().execute(f"select study, reason from read_csv('{build.WRONG_COORDINATES}', header=true)").fetchall()
    assert rows and all(s[1:3] == "RP" and len(r) > 20 for s, r in rows)
