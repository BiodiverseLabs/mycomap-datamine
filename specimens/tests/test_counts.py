"""The counts of a run, from finds made by hand."""
import json
import sys
from pathlib import Path

import duckdb
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))
import counts  # noqa: E402
import wells  # noqa: E402

A, B, C, D, E, F, G = ("ACGT" * 5 + x for x in "AA CC GG TT AC AG AT".split())


def save(path, rows, columns):
    con = duckdb.connect()
    con.register("t", pd.DataFrame(rows, columns=columns.split() if isinstance(columns, str) else columns))
    con.execute(f"copy t to '{path}' (format parquet)")


def find(well, specimen, sequence, belongs="own", standing="kept", reads=20, region="ITS2", in_consensus=False, stray_of="", carryover=False, in_wells=0):
    return (well, specimen, region, sequence, reads, reads, belongs, standing, 0.01, "", in_consensus, stray_of, carryover, in_wells, 0)


def folder(d, name, finds, links=()):
    d = d / name
    d.mkdir()
    (d / "reads.json").write_text(json.dumps({"run": name, "reads_from": "whole wells"}))
    save(d / "finds.parquet", finds, wells.FINDS)
    save(d / "links.parquet", links or [("W1", "x", A, A, 1)], wells.LINKS)
    held = sorted({(f[0], f[1]) for f in finds})
    save(d / "wells.parquet", [(w, o, "1", str(i), "specimen", 1, 100, 90, 95, "built", "built", 0.01, 0.01) for i, (w, o) in enumerate(held)], wells.WELLS)
    return d


@pytest.fixture
def made(tmp_path):
    run = folder(tmp_path, "Run007", [find("W1", "s1", A, in_consensus=True), find("W1", "s1", A, region="ITS1", in_consensus=True), find("W1", "s1", B), find("W1", "s1", C), find("W1", "s1", D, standing="error", reads=4),
                                      find("W1", "s1", E, "other", stray_of="s2"), find("W2", "s2", F, "other", carryover=True, stray_of="s1"), find("W2", "s2", B), find("W2", "s2", G, standing="few", reads=1)],
                 [("W1", "s1", A, B, 5), ("W1", "s1", A, C, 1), ("W1", "s1", A, E, 9)])
    save(run / "known.parquet", [("ITS2", B, 3, 1), ("ITS2", A, 1, 1)], "region sequence samples studies")
    again = folder(tmp_path, "Rerun007", [find("W1", "s1", B), find("W1", "s1", D, standing="few", reads=1), find("W2", "s9", C)])
    mm = tmp_path / "mycomap.parquet"
    save(mm, [("MM1", "s1", "run 7", "ITS1", A, True), ("MM1", "s1", "run 7", "ITS2", A, True), ("MM2", "s2", "run 7", "ITS2", F + "R", True), ("MM3", "s3", "run 8", "ITS2", C, True)], counts.COLUMNS)
    return counts.make(run, mm, [again])


def test_new_is_in_no_public_sample_and_in_no_specimen_outside_the_run(made):
    c = made["consensus"]
    assert (c["variants"], c["new"], c["first_specimen"], c["specimens_with_new"]) == (2, 1, 1, 1), "and a sequence with mixed letters doesn't count"
    assert made["links"] == {"links": 1, "new": 1}
    r = made["raw_variants"]
    assert (r["finds"], r["variants"], r["new"], r["first_specimen"], r["specimens_only"]) == (3, 2, 0, 1, 1)


def test_what_comes_back_is_told_apart_by_specimen(made):
    c = made["come_back"]
    assert (c["finds"], c["rerun"], c["in_rerun"], c["kept_in_rerun"]) == (3, 2, 1, 1), "s2 was not sequenced again"
    assert (c["in_other_specimens_sequences"], c["in_other_runs_reads"], c["in_other_wells_of_the_run"]) == (1, 2, 2)
    assert {r["standing"]: (r["finds"], r["in_rerun"]) for r in made["rerun_by_standing"]} == {"kept": (2, 1), "error": (1, 1)}


def test_carryover_is_not_among_the_other_organisms(made):
    assert (made["others"]["finds"], made["others"]["possible_strays"], made["others"]["new"]) == (1, 1, 1)
    assert (made["set_apart"]["carryover"], made["set_apart"]["likely_errors"], made["set_apart"]["read_once_or_twice"]) == (1, 1, 1)


def test_only_the_specimens_own_sequences_are_linked(made):
    assert made["raw_links"] == {"links": 2, "read_3_times": 1, "read_3_times_and_new": 1}
