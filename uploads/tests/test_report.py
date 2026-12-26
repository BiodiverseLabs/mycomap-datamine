"""The report of a made-up pool: nothing is lost between the reads and the report."""
import csv
import gzip
import json
import sys
from pathlib import Path

import duckdb

HERE = Path(__file__).parent
sys.path[:0] = [str(HERE.parent), str(HERE)]
import process  # noqa: E402
import report  # noqa: E402
from test_uploads import LISTED, FLAGGED, ONCE, TWICE, pool  # noqa: E402, F401


def test_the_report_lists_every_read(pool, monkeypatch):  # noqa: F811
    d, flanks, main, reads = pool
    process.count(d, flanks, d / "known.parquet", 2)
    duckdb.execute(f"copy (select *, 7 copies, 3 samples, 2 studies from '{d}/known.parquet') to '{d}/k.parquet' (format parquet)")
    match = [dict(name="<b>Rosa</b> alba", record="X1", identity=99.5, compared=170, differences=1, mark="voucher", source="GenBank")]
    duckdb.execute(f"copy (select 'ITS2' region, ? sequence, 'Rosa' as name, 'genus' as level, 'plant' as group_, 'one' as why, ? as matches, 1 as close) to '{d}/n.parquet' (format parquet)", [LISTED, json.dumps(match)])
    duckdb.execute(f"copy (select 'ITS2' region, ? sequence, 1 edits, 170 scored, ? neighbour, 9 reads, 4 samples, 2 studies) to '{d}/x.parquet' (format parquet)", [LISTED, FLAGGED])
    monkeypatch.setattr(sys, "argv", ["report.py", str(d), f"{d}/k.parquet", f"{d}/n.parquet", f"{d}/x.parquet", "--title", "A <pool>", "--about", f"{d}/about.json"])
    (d / "about.json").write_text('{"edition": "2026-01-02", "references": "2026-01-01"}')
    report.main()
    data = json.loads((d / "report/report.json").read_text())
    with gzip.open(d / "report/dropped.tsv.gz", "rt") as f:
        dropped = list(csv.DictReader(f, delimiter="\t"))
    assert sum(o["reads"] for o in data["outcomes"]) == reads == data["counted"] + sum(int(x["copies"]) for x in dropped)
    assert {x["reason"] for x in dropped} == {"errors", "no ITS", "tiny"}
    by = {x["sequence"]: x for x in data["dm_numbers"]}
    assert (by[LISTED]["status"], by[LISTED]["datamine"]["samples"], by[LISTED]["matches"][0]["kind"]) == ("known", 3, "specimen, GenBank")
    assert by[LISTED]["neighbours"][0]["dm"] == process.dm(FLAGGED)
    assert by[LISTED]["neighbours"][0]["bases_apart"] > 0 and not by[LISTED]["repeat_of"]
    assert (by[FLAGGED]["status"], by[TWICE]["status"], by[TWICE]["samples"], by[main]["status"]) == ("flagged", "repeated", 2, "new")
    assert by[LISTED]["page"] and not by[main]["page"] and data["data"] == {"edition": "2026-01-02", "references": "2026-01-01"} and "2026-01-02" in data["notes"][-1]
    assert ONCE not in by                                   # counted as a singleton, and not reported as new
    page = (d / "report/report.html").read_text()
    assert "A &lt;pool>" in page or "A &lt;pool&gt;" in page
    assert "<b>Rosa" not in page
