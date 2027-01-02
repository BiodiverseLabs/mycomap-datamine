import gzip
import hashlib
import json
import subprocess
import sys
from pathlib import Path

import duckdb

HERE = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(HERE), str(HERE.parent / "site" / "edition")]
import check  # noqa: E402
import public  # noqa: E402

# run, region, sequence, left, right, copies, copies_mate
SEEN = [("R1", "ITS1", "ACGTAC", "closed", "closed", 5, 1), ("R2", "ITS1", "ACGTAC", "closed", "open", 2, 0),   # whole in R1, so the same bases in R2 count with it
        ("R1", "ITS2", "GGTT", "closed", "closed", 1, 0), ("R3", "ITS2", "GGTT", "closed", "closed", 7, 0),     # R1 and R3 are one sample
        ("R2", "ITS1", "ACG", "closed", "missed", 3, 0), ("R4", "ITS1", "ACG", "closed", "open", 1, 0),         # never whole
        ("N1", "ITS1", "ACGTAC", "closed", "closed", 9, 0), ("N1", "ITS1", "TTTT", "open", "closed", 2, 0),     # a negative control
        ("R4", "ITS", "ACGTACGGTT", "closed", "closed", 1, 0), ("R2", "ITS2", "CC", "closed", "closed", 2, 2),  # the last was counted through its mate
        ("R2", "ITS2", "CCAA", "closed", "open", 1, 0), ("R4", "ITS2", "CCAA", "open", "closed", 1, 0),           # both ends, but never in one read
        ("X9", "ITS1", "ACGTAC", "closed", "closed", 4, 0)]                                                     # a run that is not on the list


def run(*args):
    subprocess.run([sys.executable, str(HERE / "make.py"), *map(str, args)], check=True)


def test_every_read_is_in_one_file_and_counts_are_the_sites(tmp_path):
    con = duckdb.connect()
    con.execute("create table o (run varchar, region varchar, sequence varchar, left_edge varchar, right_edge varchar, copies int, copies_mate int)")
    con.executemany("insert into o values (?, ?, ?, ?, ?, ?, ?)", SEEN)
    for i in range(2):
        con.execute(f"copy (from o where rowid % 2 = {i}) to '{tmp_path}/o{i}.parquet'")
    (tmp_path / "runs.csv").write_text("run,sample,biosample,study,control_role,study_group\nR1,a,B1,S1,sample,S1\nR2,b,B2,S2,sample,S1\nR3,a,B1,S1,sample,S1\nR4,c,B4,S3,sample,S3\nN1,n,B5,S1,negative,S1\n")
    key = hashlib.sha256(b"ACGTAC").hexdigest()[:32]
    con.execute(f"copy (select '{key}'::uuid as sequence_key, 'ITS1' as region) to '{tmp_path}/errors.parquet'")
    con.execute(f"""copy (select * from (values ('R1', 'S1', 'ILLUMINA'), ('R2', 'S2', 'ILLUMINA'), ('R3', 'S1', 'ILLUMINA'), ('R4', 'S3', 'PACBIO_SMRT'), ('N1', 'S1', 'ILLUMINA')) t(run, study, platform)) to '{tmp_path}/runs.parquet'""")
    con.execute(f"copy (select 'S' || i as study, 'P' || i as bioproject, '=title' as title, 'lab' as center_name from range(1, 4) t(i)) to '{tmp_path}/studies.parquet'")
    con.execute(f"""copy (select 'B' || i as sample, 1 as runs, 'USA' as country, 'Ohio' as state, 40.0 as lat, -83.0 as lon, 'recovered coordinates' as location_quality, 'soil' as material, 'Soil and sediment' as material_group,
        'study' as material_basis, 'forest' as habitat, 'study' as habitat_basis, null::varchar as host, null::varchar as host_relation, '2020' as collected_from, '2020' as collected_to, 'year' as collected_precision,
        'x' as ecoregion, 'y' as biome from range(1, 5) t(i)) to '{tmp_path}/sample_terms.parquet'""")
    work, out = tmp_path / "work", tmp_path / "out"
    run("split", work, "--observations", f"{tmp_path}/o?.parquet", "--runs", tmp_path / "runs.csv", "--jobs", 2)
    run("files", work, out, "--likely-errors", tmp_path / "errors.parquet", "--jobs", 2, "--memory", "1GB")
    run("tables", work, out, "--catalog", tmp_path, "--terms", tmp_path, "--papers", HERE.parent / "seed")
    run("finish", work, out, "--name", "test", "--program", "abc")

    def rows(what):
        return con.execute(f"from read_parquet('{out}/{what}/*.parquet')").fetchall()
    [(number, *repeated)] = rows("repeated/ITS1")
    assert repeated == ["DM" + key[:12], "ACGTAC", 6, 2, 1, 1, 0, True]  # two samples, but one study group
    assert sorted(rows("counts/ITS1")) == [(number, 2, 4), (number, 3, 2)]  # runs are numbered by name, N1 first
    assert rows("one-sample/ITS2") == [("GGTT", 2, 1, False), ("GGTT", 4, 7, False)]
    assert sorted(rows("partial/ITS1")) == [("ACG", "right open", 3, 3), ("ACG", "right open", 5, 1)]
    assert sorted(rows("partial/ITS2")) == [("CCAA", "either open", 3, 1), ("CCAA", "either open", 5, 1)]
    assert sorted(rows("controls/ITS1")) == [("ACGTAC", "whole", 1, 9), ("TTTT", "left open", 1, 2)]
    assert rows("one-sample/ITS") == [("ACGTACGGTT", 5, 1, None)]
    assert gzip.open(out / "fasta" / "ITS1.fasta.gz", "rt").read() == f">DM{key[:12]};size=6;samples=2;studies=1;likely_error=yes\nACGTAC\n"
    assert "'=title" in (out / "catalog" / "studies.csv").read_text()
    made = json.loads((out / "manifest.json").read_text())
    assert made["counts"]["repeated"]["ITS1"]["reads"] == 6 and {f["name"] for f in made["files"]} >= {"README.txt", "LICENSE.md", "fasta/ITS1.fasta.gz"}
    assert "{" not in (out / "README.txt").read_text()

    public.main(f"{tmp_path}/o?.parquet", str(tmp_path / "runs.csv"), str(tmp_path / "counted"), parts=2)
    assert check.check(out, tmp_path / "counted", work) == []
