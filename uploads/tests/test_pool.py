"""What the machine of an upload does, with folders in place of Amazon's storage."""
import gzip
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import duckdb
import pytest

from test_uploads import FLAGGED, HERE, LISTED, ONCE, TWICE, pool  # noqa: F401
import listed
import process

ROOT = HERE.parent.parent
AWS = """#!/bin/bash
# aws s3 cp/sync between a folder and s3://b
[ "$1" = s3 ] || exit 0
shift; what=$1; shift; a=()
while [ $# -gt 0 ]; do case "$1" in --quiet|--recursive) ;; --content-type|--exclude|--include) shift ;; *) a+=("${1/s3:\\/\\//$STORE/}") ;; esac; shift; done
if [ -d "${a[0]}" ]; then mkdir -p "${a[1]}" && cp -r "${a[0]}/." "${a[1]}"; else mkdir -p "$(dirname "${a[1]}")" && cp "${a[0]}" "${a[1]}"; fi
"""
NEAR = f"""#!{sys.executable}
import sys
# Only the edition has neighbours: one, two differences away from everything
if "samples.ITS2" in sys.argv[1]:
    for line in sys.stdin:
        print(line.split("\\t")[0], 0, 2, 170, "{'A' * 170}", sep="\\t")
"""


def observations(folder, rows):
    duckdb.execute(f"""copy (select run, region, sequence, 'closed' left_edge, e right_edge, c copies, 0 copies_mate
        from (values {', '.join(map(str, rows))}) t(run, region, sequence, e, c)) to '{folder}/o.parquet' (format parquet)""")


@pytest.fixture(scope="module")
def lists(tmp_path_factory):
    d = tmp_path_factory.mktemp("lists")
    observations(d, [("r1", "ITS2", LISTED, "closed", 1), ("r2", "ITS2", LISTED, "closed", 4), ("r3", "ITS2", LISTED, "closed", 9), ("r1", "ITS2", FLAGGED, "closed", 2),
                     ("r1", "ITS2", TWICE, "open", 5), ("r1", "ITS1", ONCE, "closed", 5)])
    (d / "runs.csv").write_text("run,sample,study,study_group,control_role\nr1,s1,A,G,\nr2,s2,B,G,\nr3,s3,C,C,negative\n")
    duckdb.execute(f"copy (select {listed.KEY} sequence_key, 'ITS2' region, 900 neighbour_copies from (select '{FLAGGED}' as sequence)) to '{d}/errors.parquet' (format parquet)")
    listed.make(d / "listed", f"{d}/o.parquet", d / "runs.csv", d / "errors.parquet", "1GB", 2)
    return d / "listed"


def test_what_datamine_has(pool, lists, tmp_path):  # noqa: F811
    d = pool[0]
    listed.find(d, lists, tmp_path / "known.parquet", tmp_path / "name.parquet", tmp_path / "near.parquet")
    known = duckdb.execute(f"from '{tmp_path}/known.parquet'").fetchall()
    # Two runs of one study group are two samples in one study. Controls, pieces with an open end and the same bases as another region don't count.
    assert sorted(known) == sorted([("ITS2", LISTED, 5, 2, 1, None), ("ITS2", FLAGGED, 2, 1, 1, 900)])
    to_name = {s for s, in duckdb.execute(f"select sequence from '{tmp_path}/name.parquet'").fetchall()}
    assert {LISTED, FLAGGED, TWICE} <= to_name and ONCE not in to_name
    assert len(duckdb.execute(f"from '{tmp_path}/near.parquet'").fetchall()) == 2          # the kept ITS1 and ITS2
    os.remove(lists / "00.parquet")
    with pytest.raises(SystemExit):
        listed.find(d, lists, tmp_path / "known.parquet", None, None)
    shutil.copy(lists / "01.parquet", lists / "00.parquet")


def run(tmp_path, pool, lists, change=lambda folder: None):  # noqa: F811
    d, flanks, *_ = pool
    store, bin_, program = tmp_path / "store", tmp_path / "bin", tmp_path / "program"
    mine, worker = store / "b" / "uploads" / "x1", store / "b" / "worker"
    (mine / "fastq").mkdir(parents=True)
    bin_.mkdir()
    for f in (d / "fastq").iterdir():
        (mine / "fastq" / f"{f.name}.gz").write_bytes(gzip.compress(f.read_bytes()))
    shutil.copy(d / "sheet.tsv", mine / "sheet.tsv")
    (mine / "job.json").write_text(json.dumps({"id": "x1", "run": "r9", "title": "Oaks <b> \"and\" $elms"}))
    change(mine)
    for part in ("uploads", "sequences", "chimeras"):
        shutil.copytree(ROOT / part, program / part, ignore=shutil.ignore_patterns("tests", "flanks-*", "__pycache__"))
    shutil.copy(flanks, program / "sequences" / "flanks-test.tsv")
    worker.mkdir()
    subprocess.run(["tar", "czf", worker / "uploads.tgz", "-C", program, "."], check=True)
    shutil.copytree(lists, worker / "listed")
    for x in ("references", "edition", "counted/sequences", "counted/found"):
        (worker / x).mkdir(parents=True)
    (worker / "edition" / "samples.ITS2.seg").touch()
    (worker / "about.json").write_text('{"edition": "2026-01-02", "references": "2026-01-01"}')
    con = duckdb.connect()
    with gzip.open(worker / "references" / "u.tsv.gz", "wt"):
        pass
    for region in process.REGIONS:
        for source in "MGTU":
            (worker / "references" / f"{source}.{region}.names.tsv").touch()
        con.execute(f"""copy (select 0 number, '' name, false named, '' genus, '' family, '' phylum, '' kingdom, '' accession, '' mark, '' bases limit 0)
            to '{worker}/references/P.{region}.names.parquet' (format parquet)""")
    con.execute(f"copy (select 7::uinteger as key, '{'A' * 170}' as sequence, 'ITS2' region, 0 open_ends) to '{worker}/counted/sequences/0.parquet' (format parquet)")
    con.execute(f"copy (select 7::uinteger as key, 1 sample, 30 reads) to '{worker}/counted/found/0.parquet' (format parquet)")
    con.execute(f"copy (select 1 number, 'G' study_group) to '{worker}/counted/samples.parquet' (format parquet)")
    for path, text in ((bin_ / "aws", AWS), (bin_ / "shutdown", "#!/bin/sh\n"), (worker / "near", NEAR)):
        path.write_text(text)
        path.chmod(0o755)
    subprocess.run(["bash", str(HERE.parent / "pool.sh"), "b", "x1"], check=False, timeout=300, env={
        **os.environ, "PATH": f"{bin_}:{os.environ['PATH']}", "STORE": str(store), "POOL_WORK": str(tmp_path / "w"), "POOL_PYTHON": sys.executable, "POOL_STAY": "1"})
    status = json.loads((mine / "status.json").read_text())
    log = Path(tmp_path / "w" / "log.txt").read_text()
    assert status["run"] == "r9", log
    return status, mine, log


def test_a_pool_from_storage_to_report(tmp_path, pool, lists):  # noqa: F811
    status, mine, log = run(tmp_path, pool, lists)
    assert status["state"] == "done", log
    assert status["summary"]["reads"] == pool[3] and status["summary"]["wells"] == 2
    assert sorted(x.name for x in (mine / "report").iterdir()) == ["dm_numbers.tsv", "dropped.tsv.gz", "reads.tsv", "report.html", "report.json", "wells.tsv"]
    data = json.loads((mine / "report" / "report.json").read_text())
    assert data["data"]["edition"] == "2026-01-02"
    assert data["title"] == 'Oaks <b> "and" $elms'
    kept = next(d for d in data["dm_numbers"] if d["sequence"] == pool[2])
    assert (kept["neighbours"][0]["differences"], kept["neighbours"][0]["samples"], kept["neighbours"][0]["studies"]) == (2, 1, 1)
    assert next(d for d in data["dm_numbers"] if d["sequence"] == LISTED)["datamine"] == {"reads": 5, "samples": 2, "studies": 1}


@pytest.mark.parametrize("change, says", [
    (lambda m: (m / "sheet.tsv").write_text("SampleID\nP1.01-A01-Oak\n"), "P1.02-B01-Elm.fastq is not in the sheet."),
    (lambda m: (m / "fastq" / "P1.02-B01-Elm.fastq.gz").write_bytes(gzip.compress(b"@r\nACGT\n+\nII")), "P1.02-B01-Elm.fastq: read 1 is not in FASTQ format"),
    (lambda m: (m / "fastq" / "P1.02-B01-Elm.fastq.gz").write_bytes(b"\x1f\x8b not gzip"), "damaged or incomplete"),
    (lambda m: (m / "sheet.tsv").unlink(), "Something went wrong on our side"),
])
def test_what_is_wrong_is_told(tmp_path, pool, lists, change, says):  # noqa: F811
    status, mine, log = run(tmp_path, pool, lists, change)
    assert status["state"] == "failed" and says in status["message"], (status, log)
    assert not (mine / "report").exists()
