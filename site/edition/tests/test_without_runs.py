import json
import os
import random
import sys

import duckdb
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import public  # noqa: E402
import without_runs  # noqa: E402


def made(folder, runs, seed=5):
    """Random observations of `runs`, (run, sample, study, group, role) each. Whether a sequence is cut whole depends on the sequence alone."""
    rng = random.Random(seed)
    rows = []
    for run, *_ in runs:
        for region in ("ITS1", "ITS2"):
            for s in rng.sample(range(60), 25):
                rows.append((run, region, f"ACGT{'ACGT'[s % 4]}{s:06b}".replace("0", "G").replace("1", "T"), "closed" if s % 5 else "open", "closed" if s % 7 else "open", rng.randint(1, 9), 0))
    con = duckdb.connect()
    con.execute("create table o (run varchar, region varchar, sequence varchar, left_edge varchar, right_edge varchar, copies int, copies_mate int)")
    con.executemany("insert into o values (?, ?, ?, ?, ?, ?, ?)", rows)
    con.execute(f"copy o to '{folder}/obs.parquet' (format parquet)")


def listed(path, runs):
    path.write_text("run,sample,study,study_group,control_role,biosample\n" + "".join(f"{r},{s},{t},{g},{c},{s}\n" for r, s, t, g, c in runs))
    return str(path)


RUNS = [("R01", "A", "S1", "S1", "sample"), ("R02", "A", "S1", "S1", "sample"), ("R03", "B", "S1", "S1", "sample"), ("R04", "C", "S2", "S2", "sample"), ("R05", "D", "S3", "S2", "sample"),
        ("R06", "E", "S4", "S4", "sample"), ("R07", "F", "S4", "S4", "sample"), ("R08", "N", "S4", "S4", "negative"), ("R09", "M", "S1", "S1", "mock")]


def content(folder):
    """Everything in the folder, with sequences in place of keys."""
    q = lambda s: sorted(duckdb.sql(s).fetchall())
    seq = f"'{folder}/sequences/*.parquet'"
    return {"sequences": q(f"select region, hex(id), open_ends, sequence from {seq}"), "found": q(f"select region, sequence, sample, reads from '{folder}/found/*.parquet' join {seq} using (key)"),
            "controls": q(f"select region, sequence, negatives, mocks from '{folder}/controls/*.parquet' join {seq} using (key)"),
            "samples": q(f"from '{folder}/samples.parquet'"), "runs": q(f"from '{folder}/runs.parquet'"), "totals": q(f"from '{folder}/totals.parquet'"),
            "bins": {r: {int(k): n for k, n in x.items()} for r, x in json.load(open(f"{folder}/bins.json")).items()}}


@pytest.mark.parametrize("gone", [["R04"], ["R01", "R02"], ["R06", "R07"], ["R01", "R02", "R03", "R05"]])
def test_taking_runs_out_gives_what_counting_without_them_gives(tmp_path, gone):
    made(tmp_path, RUNS)
    obs = f"{tmp_path}/obs.parquet"
    public.main(obs, listed(tmp_path / "all.csv", RUNS), str(tmp_path / "all"), parts=4)
    public.main(obs, listed(tmp_path / "less.csv", [r for r in RUNS if r[0] not in gone]), str(tmp_path / "less"), parts=4)
    (tmp_path / "gone.txt").write_text("\n".join(gone) + "\nR99\n")
    without_runs.main(str(tmp_path / "all"), str(tmp_path / "gone.txt"), obs, str(tmp_path / "new"))
    assert content(tmp_path / "new") == content(tmp_path / "less") != content(tmp_path / "all")


@pytest.mark.parametrize("gone, why", [(["R01"], "other runs that stay"), (["R08"], "controls")])
def test_part_of_a_sample_or_a_control_cannot_be_taken_out(tmp_path, gone, why):
    made(tmp_path, RUNS)
    public.main(f"{tmp_path}/obs.parquet", listed(tmp_path / "all.csv", RUNS), str(tmp_path / "all"), parts=4)
    (tmp_path / "gone.txt").write_text("\n".join(gone))
    with pytest.raises(SystemExit, match=why):
        without_runs.main(str(tmp_path / "all"), str(tmp_path / "gone.txt"), f"{tmp_path}/obs.parquet", str(tmp_path / "new"))
