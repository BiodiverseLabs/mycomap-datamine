"""What the machine of an upload does, with folders in place of Amazon's storage."""
import gzip
import hashlib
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
import pools
import process

ROOT = HERE.parent.parent
AWS = """#!/bin/bash
# aws s3 cp/sync between a folder and s3://b
[ "$1" = s3 ] || exit 0
shift; what=$1; shift; a=()
[ "$what" != ls ] || { [ -e "${1/s3:\\/\\//$STORE/}" ]; exit; }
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


def run(tmp_path, pool, lists, change=lambda folder: None, job=None):  # noqa: F811
    d, flanks, *_ = pool
    store, bin_, program = tmp_path / "store", tmp_path / "bin", tmp_path / "program"
    mine, worker = store / "b" / "uploads" / "x1", store / "b" / "worker"
    (mine / "fastq").mkdir(parents=True)
    bin_.mkdir()
    for f in (d / "fastq").iterdir():
        (mine / "fastq" / f"{f.name}.gz").write_bytes(gzip.compress(f.read_bytes()))
    shutil.copy(d / "sheet.tsv", mine / "sheet.tsv")
    (mine / "job.json").write_text(json.dumps({"id": "x1", "run": "r9", "title": "Oaks <b> \"and\" $elms", **(job or {})}))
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
    assert data["taxonomy_of"] is None
    assert data["title"] == 'Oaks <b> "and" $elms'
    kept = next(d for d in data["dm_numbers"] if d["sequence"] == pool[2])
    assert (kept["neighbours"][0]["differences"], kept["neighbours"][0]["samples"], kept["neighbours"][0]["studies"]) == (2, 1, 1)
    assert next(d for d in data["dm_numbers"] if d["sequence"] == LISTED)["datamine"] == {"reads": 5, "samples": 2, "studies": 1}


def test_the_current_names_that_came_with_a_pool_are_used(tmp_path, pool, lists):  # noqa: F811
    status, mine, log = run(tmp_path, pool, lists, lambda mine: (mine / "taxonomy.json").write_text('{"taxonomy_of": "2026-12-28T06:16:53Z", "names": [], "genera": {}}'))
    assert status["state"] == "done", log
    data = json.loads((mine / "report" / "report.json").read_text())
    assert data["taxonomy_of"] == "2026-12-28T06:16:53Z" and data["notes"][-1].endswith("as of 2026-12-28.")


def counts(folder, name, rows, replaces=""):
    (folder / name / "report").mkdir(parents=True)
    duckdb.execute(f"""copy (select *, '{name}' pool, '{replaces}' replaces from (values {', '.join(map(str, rows))}) t(region, sequence, sample, reads, error))
        to '{folder / name}/report/counts.parquet' (format parquet)""")


def test_a_pool_that_joins_learns_from_the_others_and_leaves_its_counts(tmp_path, pool, lists):  # noqa: F811
    def others(mine):
        counts(mine.parent, "p2", [("ITS2", ONCE, "a", 1, False), ("ITS2", ONCE, "b", 3, False), ("ITS2", TWICE, "a", 9, True), ("ITS2", TWICE, "oak ", 40, False)])  # Oak was sequenced in both
        counts(mine.parent, "p4", [("ITS2", ONCE, "A", 2, False), ("ITS2", LISTED, "Elm", 2, False)])  # p2's a again
        counts(mine.parent, "old", [("ITS2", ONCE, "z", 50, False)])                     # x1 replaces it
        counts(mine.parent, "gone", [("ITS2", ONCE, "z", 70, False)])                    # p3 replaced it
        counts(mine.parent, "p3", [("ITS1", ONCE, "z", 5, False)], replaces="gone")
        counts(mine.parent, "x1", [("ITS2", ONCE, "z", 90, False)])                      # its own, from an earlier check
    status, mine, log = run(tmp_path, pool, lists, others, {"joins": True, "replaces": "old"})
    assert status["state"] == "done", log
    data = json.loads((mine / "report" / "report.json").read_text())
    of = {d["sequence"]: d for d in data["dm_numbers"]}
    assert of[ONCE]["status"] == "elsewhere" and of[ONCE]["private"] == {"reads": 6, "samples": 2} and of[ONCE]["outcomes"] == {"elsewhere": 1}
    assert of[TWICE]["status"] == "repeated" and of[TWICE]["private"] == {"reads": 9, "samples": 1}
    assert of[LISTED]["private"] is None and data["joins"] is True and status["summary"]["counted"] + status["summary"]["dropped"] == pool[3]
    assert not any(x in json.dumps(data) for x in ("p2", "gone"))
    assert "others see its sequences only as found in a private eDNA project" in (mine / "report" / "report.html").read_text()
    left = duckdb.execute(f"select sequence, sample, reads, error, pool, replaces from '{mine}/report/counts.parquet' where region = 'ITS2'").fetchall()
    assert {(s, w, n, e) for s, w, n, e, *_ in left} >= {(ONCE, "Oak", 1, False), (TWICE, "Oak", 1, False), (TWICE, "Elm", 1, False), (FLAGGED, "Oak", 1, True)}
    assert {x[4:] for x in left} == {("x1", "old")}


def test_a_pool_that_does_not_join_stays_by_itself(tmp_path, pool, lists):  # noqa: F811
    status, mine, log = run(tmp_path, pool, lists, lambda mine: counts(mine.parent, "p2", [("ITS2", ONCE, "a", 1, False)]))
    assert status["state"] == "done", log
    data = json.loads((mine / "report" / "report.json").read_text())
    assert ONCE not in {d["sequence"] for d in data["dm_numbers"]} and data["joins"] is False and not (mine / "report" / "counts.parquet").exists()
    assert "is not in DataMine\'s public data or counts" in (mine / "report" / "report.html").read_text().replace("&#x27;", "\'")


def test_blanks_leave_no_counts_and_copies_of_one_sample_are_one(tmp_path):
    wells = [dict(run=r, sample=s, role=role) for r, s, role in (("r1", "Oak", "sample"), ("r2", "Oak", "sample"), ("r3", "Empty", "blank"), ("r4", "Mix", "mock"))]
    (tmp_path / "wells.json").write_text(json.dumps({"wells": wells}))
    rows = [("r1", "S", "kept", "S", 5, ""), ("r2", "S", "kept", "S", 4, ""), ("r3", "S", "kept", "S", 8, ""), ("r4", "S", "kept", "S", 8, ""), ("r1", "E", "repeated", "E", 2, "DM"), ("r1", "X", "errors", "", 2, "")]
    duckdb.execute(f"""copy (select run, 'ITS2' region, sequence, outcome, target, reads, error_of from (values {', '.join(map(str, rows))}) t(run, sequence, outcome, target, reads, error_of))
        to '{tmp_path}/pieces.parquet' (format parquet)""")
    pools.write(tmp_path, "me", tmp_path / "out.parquet")
    assert duckdb.execute(f"select sequence, sample, reads, error from '{tmp_path}/out.parquet' order by 1").fetchall() == [("E", "Oak", 2, True), ("S", "Oak", 9, False)]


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


def renewed(store, files):
    """A set of references as the site's server leaves it in the storage."""
    folder = store / "b" / "references"
    (folder / "files").mkdir(parents=True)
    now = {}
    for name, content in files.items():
        now[name] = hashlib.sha256(content).hexdigest()
        (folder / "files" / now[name]).write_bytes(content)
    (folder / "now.json").write_text(json.dumps({"references": "2026-03-03", "files": now}))


def test_newer_references_go_before_those_that_came_with_the_programs(tmp_path, pool, lists):  # noqa: F811
    def change(mine):
        first = tmp_path / "first"
        first.mkdir()
        for region in process.REGIONS:
            duckdb.execute(f"""copy (select 0 number, '' name, false named, '' genus, '' family, '' phylum, '' kingdom, '' accession, '' mark, '' bases limit 0)
                to '{first}/P.{region}.names.parquet' (format parquet)""")
            for source in "MGTU":
                (first / f"{source}.{region}.names.tsv").touch()
        renewed(tmp_path / "store", {f.name: f.read_bytes() for f in first.iterdir()})
    status, mine, log = run(tmp_path, pool, lists, change)
    assert status["state"] == "done", log
    about = json.loads((mine / "report" / "report.json").read_text())["data"]
    assert (about["references"], about["edition"]) == ("2026-03-03", "2026-01-02")


def test_references_that_arrive_damaged_stop_the_check(tmp_path, pool, lists):  # noqa: F811
    def change(mine):
        renewed(tmp_path / "store", {"M.ITS1.names.tsv": b"x"})
        next((tmp_path / "store" / "b" / "references" / "files").iterdir()).write_bytes(b"y")
    assert run(tmp_path, pool, lists, change)[0]["state"] == "failed"


def test_the_monthly_look_lists_what_would_change_and_changes_nothing(tmp_path, pool, lists):  # noqa: F811
    status, mine, log = run(tmp_path, pool, lists)
    assert status["state"] == "done", log
    store = tmp_path / "store" / "b"
    report = json.loads((mine / "report" / "report.json").read_text())
    old = {f.name: f.read_bytes() for f in (mine / "report").iterdir()}
    # One pool has a name that the references no longer give, and the other says what they say. A third was removed.
    named = json.loads(json.dumps(report))
    kept = next(d for d in named["dm_numbers"] if d["sequence"] == pool[2])
    kept.update(name="Quercus alba", level="species")
    for name, data in (("p1", named), ("p2", report)):
        (store / "uploads" / name / "report").mkdir(parents=True)
        (store / "uploads" / name / "report" / "report.json").write_text(json.dumps(data))
    renewed(tmp_path / "store", {f.name: f.read_bytes() for f in (store / "worker" / "references").iterdir()})
    look = store / "uploads" / "names-1"
    look.mkdir()
    (look / "job.json").write_text(json.dumps({"run": "names-1", "pools": {"p1": 11, "p2": 12, "gone": 13}}))
    subprocess.run(["bash", str(HERE.parent / "names.sh"), "b", "names-1"], check=False, timeout=300, env={
        **os.environ, "PATH": f"{tmp_path / 'bin'}:{os.environ['PATH']}", "STORE": str(tmp_path / "store"), "POOL_WORK": str(tmp_path / "look"), "POOL_PYTHON": sys.executable, "POOL_STAY": "1"})
    status, log = json.loads((look / "status.json").read_text()), (tmp_path / "look" / "log.txt").read_text()
    assert (status["state"], status["run"]) == ("done", "names-1"), log
    one = status["summary"]["p1"]
    assert (one["of"], one["references"], one["changed"], one["reads"], one["gained"], one["lost"]) == (11, "2026-03-03", 1, kept["reads"], 0, 1)
    assert status["summary"]["p2"]["changed"] == 0 and set(status["summary"]) == {"p1", "p2"}
    assert json.loads((store / "uploads" / "p1" / "report" / "report.json").read_text()) == named, "the report itself stays"
    new = store / "uploads" / "p1" / "report" / "next"
    assert sorted(f.name for f in new.iterdir()) == ["changed.tsv", "dm_numbers.tsv", "reads.tsv", "report.html", "report.json", "wells.tsv"]
    assert (new / "changed.tsv").read_text().splitlines()[1].split("\t")[3] == "Quercus alba"
    assert not (store / "uploads" / "p2" / "report" / "next").exists() and {f.name: f.read_bytes() for f in (mine / "report").iterdir()} == old


def test_a_monthly_look_that_fails_says_so(tmp_path, pool, lists):  # noqa: F811
    _, mine, _ = run(tmp_path, pool, lists)
    store = tmp_path / "store" / "b"
    look = store / "uploads" / "names-1"
    look.mkdir()
    (look / "job.json").write_text(json.dumps({"run": "names-1", "pools": {"x1": 1}}))
    (store / "worker" / "near").unlink()
    subprocess.run(["bash", str(HERE.parent / "names.sh"), "b", "names-1"], check=False, timeout=300, env={
        **os.environ, "PATH": f"{tmp_path / 'bin'}:{os.environ['PATH']}", "STORE": str(tmp_path / "store"), "POOL_WORK": str(tmp_path / "look"), "POOL_PYTHON": sys.executable, "POOL_STAY": "1"})
    assert json.loads((look / "status.json").read_text())["state"] == "failed" and not (mine / "report" / "next").exists()
