"""The report of a made-up pool: nothing is lost between the reads and the report."""
import csv
import gzip
import json
import sys
from pathlib import Path

import duckdb

HERE = Path(__file__).parent
sys.path[:0] = [str(HERE.parent), str(HERE)]
import again  # noqa: E402
import names  # noqa: E402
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


def test_a_finished_report_gets_new_names_and_groups_and_nothing_else(tmp_path, monkeypatch):
    fish = dict(name="Fish environmental sample", record="F1", records=1, identity=99.3, compared=170, differences=1, mark="", source="GenBank")
    base = dict(region="ITS2", length=4, status="new", reads=5, samples=1, wells=1, blank_reads=0, partial=0, in_wells=[["r", 5]], datamine=None, page=False, likely_error_of="",
        chimera_of="", variant_of="", repeat_of="", neighbours=[], kept=True, outcomes={"kept": 5}, why="", names_close=1, matches=[fish])
    data = dict(title="A <pool>", format=1, data=dict(edition="2026-01-02", references="2026-01-01"), cut_with="x", reads=5, counted=5, outcomes=[],
        notes=["Compared with DataMine's data 2026-01-02, and named with the references of 2026-01-01."],
        wells=[dict(run="r", id="A01", sample="s", role="sample", assumed=False, reads=5, counted=5, outcomes={"kept": 5})],
        dm_numbers=[dict(base, dm="DM1", sequence="ACGT", name="", level="", group="other animal"), dict(base, dm="DM2", sequence="ACGA", name="Rosa", level="genus", group="plant")])
    (tmp_path / "old" / "p1").mkdir(parents=True)
    (tmp_path / "old" / "p1" / "report.json").write_text(json.dumps(data))
    (tmp_path / "old" / "p0").mkdir()                    # an early report, which doesn't say which data it was made with
    (tmp_path / "old" / "p0" / "report.json").write_text(json.dumps({k: v for k, v in data.items() if k != "data"} | {"notes": [], "dm_numbers": [{k: v for k, v in d.items() if k != "page"} for d in data["dm_numbers"]]}))
    fungus = dict(name="Cercophora trotae", named=True, record="T1", identity=97.4, compared=170, differences=4, source="GenBank type", mark="type", genus="Cercophora",
        family="Podosporaceae", phylum="Ascomycota", kingdom="Fungi", bases="A")
    rose = dict(fungus, name="Rosa alba", genus="Rosa", family="Rosaceae", phylum="Streptophyta", kingdom="Viridiplantae", source="GenBank", identity=98.5)
    monkeypatch.setattr(names.References, "__init__", lambda self, *_: setattr(self, "taxonomy_of", "2026-12-28T06:16:53Z"))
    monkeypatch.setattr(names.References, "matches", lambda self, sequences, region: {k: [fungus] if s == "ACGT" else [rose] for k, s in sequences.items()})
    monkeypatch.setattr(sys, "argv", ["again.py", str(tmp_path / "old"), "refs", "near", str(tmp_path / "new"), "--references-of", "2026-12-28"])
    again.main()
    new = json.loads((tmp_path / "new" / "p1" / "report.json").read_text())
    assert [(d["name"], d["group"]) for d in new["dm_numbers"]] == [("Podosporaceae", "fungus"), ("Rosa", "plant")]
    assert new["taxonomy_of"] == "2026-12-28T06:16:53Z" and len(new["notes"]) == 2
    assert new["notes"][0].endswith("references of 2026-12-28.") and new["data"] == dict(edition="2026-01-02", references="2026-12-28")
    assert (tmp_path / "new" / "p1" / "changed.tsv").read_text().splitlines()[1:] == ["DM1\tITS2\t5\t\t\tother animal\tPodosporaceae\tfamily\tfungus"]
    early = json.loads((tmp_path / "new" / "p0" / "report.json").read_text())
    assert (early["data"], len(early["notes"])) == ({"references": "2026-12-28"}, 1) and [d["group"] for d in early["dm_numbers"]] == ["fungus", "plant"]
    for d, before in zip(new["dm_numbers"], data["dm_numbers"]):
        assert all(d[k] == before[k] for k in before if k not in ("name", "level", "group", "why", "names_close", "matches"))
