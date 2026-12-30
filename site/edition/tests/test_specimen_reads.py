"""What the raw reads of specimens hold, put into an edition and carried into the next day's."""
import csv
import gzip
import hashlib
import json
import os
import sqlite3
import sys
from pathlib import Path

import duckdb
import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [os.path.dirname(HERE), HERE]
import specimen_reads  # noqa: E402
import update_specimens  # noqa: E402
from test_specimens_update import FIRST, NEXT, content, live, night, some  # noqa: E402, F401

OWN, OTHER, ERROR, ONCE, FIRST_HALF, CARRIED = some(9001, 160), some(9002, 160), some(9003, 160), some(9004, 160), some(9005, 150), some(9006, 160)


@pytest.fixture
def run(tmp_path):
    """What specimens/wells.py leaves of a run: MM5 and MM6 share a well, MM9 has the other."""
    d = tmp_path / "run"
    d.mkdir()
    (d / "reads.json").write_text(json.dumps({"run": "Run167", "reads_from": "saved files"}))
    (d / "wells.json").write_text(json.dumps({"wells": [
        {"well": "W0001", "observation": "inat:5", "plate": "1", "position": "A1", "kind": "specimen", "sequences": [5, 6]},
        {"well": "W0002", "observation": "inat:9", "plate": "1", "position": "A2", "kind": "specimen", "sequences": [9]}]}))
    con = duckdb.connect()

    def save(name, columns, rows):
        con.execute(f"create or replace table t ({columns})")
        con.executemany(f"insert into t values ({', '.join('?' * len(rows[0]))})", rows)
        con.execute(f"copy t to '{d}/{name}.parquet'")
    save("finds", "well varchar, region varchar, sequence varchar, reads bigint, belongs varchar, standing varchar, differs double, in_consensus bool, stray_of varchar, carryover bool, in_wells bigint, in_controls bigint, used bigint, error_of varchar", [(*f, f[3], "") for f in [
        ("W0001", "ITS1", FIRST_HALF, 30, "own", "kept", 0.0, True, "", False, 0, 0),
        ("W0001", "ITS2", OWN, 25, "own", "kept", 0.0125, False, "", False, 0, 0),
        ("W0001", "ITS2", OTHER, 9, "other", "kept", 0.4, False, "inat:9,inat:10", False, 4, 1),
        ("W0001", "ITS2", ERROR, 4, "own", "error", 0.006, False, "", False, 0, 0),
        ("W0001", "ITS2", CARRIED, 12, "other", "kept", 0.4, False, "inat:9", True, 0, 0),
        ("W0001", "ITS2", ONCE, 1, "other", "few", 0.4, False, "", False, 0, 0),
        ("W0002", "ITS2", OTHER, 50, "own", "kept", 0.0, True, "", False, 0, 0)]])
    save("links", "well varchar, its1 varchar, its2 varchar, reads bigint", [("W0001", FIRST_HALF, OWN, 20), ("W0001", FIRST_HALF, ONCE, 1)])
    save("names", "region varchar, sequence varchar, name varchar, level varchar, group_ varchar, why varchar", [("ITS2", OTHER, "Cladosporium", "genus", "fungi", "x")])
    return d


def dm(bases):
    return "DM" + hashlib.sha256(bases.encode()).hexdigest()[:12]


def listed(edition):
    with gzip.open(f"{edition}/{specimen_reads.MADE[-1]}", "rt", newline="") as f:
        return {(r["well"], r["DM"]): r for r in csv.DictReader(f, delimiter="\t", quoting=csv.QUOTE_NONE)}


@pytest.fixture
def old(live, tmp_path):  # noqa: F811
    """An edition as the daily update leaves it, with MM9."""
    return update_specimens.update(str(live), str(live.parent), night(tmp_path / "before", "2026-12-23", FIRST))


def with_reads(old, run):
    new = f"{os.path.dirname(old)}/with-reads"
    return new, specimen_reads.into(str(old), new, [str(run)])


def test_finds_keep_their_well_and_kind_and_single_reads_and_carryover_stay_out(old, run):
    before = content(Path(old))
    made, counts = with_reads(old, run)
    assert content(Path(old)) == before, "the edition it is made from is left alone"
    assert {k: counts[k] for k in ("run", "well", "sequence", "find", "pair")} == {"run": 1, "well": 2, "sequence": 4, "find": 5, "pair": 1}, "a link to a sequence read once is not in the edition"
    rows = listed(made)
    assert set(rows) == {("A1", dm(s)) for s in (FIRST_HALF, OWN, OTHER, ERROR)} | {("A2", dm(OTHER))}
    other = rows["A1", dm(OTHER)]
    assert (other["belongs"], other["evidence"], other["reads"], other["percent_different"]) == ("other", "kept", "9", "40.0")
    assert (other["specimen"], other["mm_ids"], other["same_as_main_sequence_of"], other["tentative_name"]) == ("inat:5", "MM5 MM6", "inat:9 inat:10", "Cladosporium")
    assert (other["other_wells_of_run"], other["control_wells_of_run"]) == ("4", "1")
    assert rows["A1", dm(ERROR)]["evidence"] == "error", "a likely error is kept and says so"


def test_the_summary_counts_own_variants_apart_from_other_organisms_and_leaves_errors_out(old, run):
    made, _ = with_reads(old, run)
    samples = sqlite3.connect(":memory:")
    samples.execute("create table sequence (id blob, region int, collection int)")
    samples.execute("insert into sequence values (?, ?, ?)", (hashlib.sha256(OWN.encode()).digest(), specimen_reads.build.REGIONS["ITS2"], specimen_reads.build.SAMPLES))
    assert specimen_reads.summary(made, samples) == {"runs": 1, "wells": 2, "own": {"sequences": 3, "in_no_public_sample": 2}, "found_with": {"sequences": 1, "in_no_public_sample": 1}}


def test_the_daily_update_carries_them_and_takes_out_specimens_that_are_no_longer_public(live, old, run, tmp_path):  # noqa: F811
    first, _ = with_reads(old, run)
    was = listed(first)
    made = update_specimens.update(first, str(live.parent), night(tmp_path / "next", "2026-12-24", NEXT))  # without MM9
    rows = listed(made)
    assert set(was) - set(rows) == {("A2", dm(OTHER))}
    assert rows["A1", dm(OTHER)]["same_as_main_sequence_of"] == "inat:10", "a specimen that is not public is not named as the source either"
    assert listed(first) == was, "yesterday's list is not written over"
    assert json.load(open(f"{made}/pages/mycomap.json"))["reads"]["wells"] == 1, "nor counted"
    assert set(specimen_reads.MADE) < set(json.load(open(f"{made}/manifest.json"))["files"])


def test_the_daily_update_puts_in_the_runs_that_were_cleaned_since(live, old, run, tmp_path):  # noqa: F811
    (tmp_path / "wells").mkdir()
    run.rename(tmp_path / "wells/33")
    made = update_specimens.update(old, str(live.parent), night(tmp_path / "next", "2026-12-24", NEXT), wells=str(tmp_path / "wells"))
    assert set(listed(made)) == {("A1", dm(s)) for s in (FIRST_HALF, OWN, OTHER, ERROR)}
    assert json.load(open(f"{made}/pages/mycomap.json"))["reads"]["runs"] == 1


def test_an_edition_without_reads_says_nothing_of_them(live, tmp_path):  # noqa: F811
    made = update_specimens.update(str(live), str(live.parent), night(tmp_path / "next", "2026-12-23", NEXT))
    assert "reads" not in json.load(open(f"{made}/pages/mycomap.json")) and not os.path.exists(f"{made}/reads.sqlite")


def judged(run, belongs, own, mains):
    """What finds_of says of each find of the run by today's validated sequences: {(well, bases): (belongs, stray_of)}."""
    con = duckdb.connect()
    con.execute(f"copy (select * replace ('{belongs}' as belongs) from '{run}/finds.parquet') to '{run}/before' (format parquet)")
    os.replace(f"{run}/before", f"{run}/finds.parquet")
    wells = json.loads((run / "wells.json").read_text())["wells"]
    return {(f[0], f[2]): (f[4], f[8]) for f in specimen_reads.finds_of(con, run, wells, {"MM5": "inat:55"}, (own, mains))}


def test_whose_dna_a_find_is_goes_by_what_is_validated_today(run):
    own = {("inat:55", "ITS2"): {OWN}, ("inat:9", "ITS2"): {OTHER}}
    for before in ("own", "other", "unsorted"):
        said = judged(run, before, own, {("ITS2", OWN): {"inat:55"}})
        assert said["W0001", OWN] == ("own", ""), "the well is that of the specimen its sequences are on now"
        assert said["W0001", OTHER] == ("other", "inat:9") and said["W0002", OTHER] == ("own", ""), before
        assert said["W0001", FIRST_HALF][0] == "unsorted", "nothing of that region is validated"
        assert ("W0001", ONCE) not in said


def test_what_a_neighbors_sequence_validated_since_explains_is_not_listed(run):
    own = {("inat:55", "ITS2"): {OWN}, ("inat:9", "ITS2"): {OTHER}}
    assert ("W0001", OTHER) not in judged(run, "own", own, {("ITS2", OTHER): {"inat:9"}}), "it is on the same plate, so this is likely carryover"
    assert ("W0001", CARRIED) in judged(run, "other", own, {}), "and what is no longer validated explains nothing"


def test_only_whole_pieces_of_validated_sequences_count(tmp_path):
    (tmp_path / "work").mkdir()
    for region in ("ITS1", "ITS2"):
        (tmp_path / f"work/{region}.pieces.tsv").write_text("".join(f"MM{i}\t{ends}\t{OWN}{region}{i}\n" for i, ends in ((1, 0), (2, 0), (3, 1), (4, 0), (5, 0))))
    con = duckdb.connect()
    con.execute(f"""copy (select * from (values ('MM1', 'inat:1', 'main', ''), ('MM2', 'inat:1', 'second', 'low'), ('MM3', 'inat:3', 'main', ''), ('MM4', 'inat:4', 'main', 'contaminant,low'), ('MM5', 'inat:5', 'other', ''))
        t (mm_id, observation, record_read, flags)) to '{tmp_path}/voucher_sequences.parquet'""")
    own, mains = specimen_reads.validated_of(tmp_path, tmp_path)
    assert own == {("inat:1", r): {f"{OWN}{r}1", f"{OWN}{r}2"} for r in ("ITS1", "ITS2")} and mains == {(r, f"{OWN}{r}1"): {"inat:1"} for r in ("ITS1", "ITS2")}
    con.execute(f"copy (select 'MM1' as mm_id, 'inat:1' as observation) to '{tmp_path}/voucher_sequences.parquet'")
    assert specimen_reads.validated_of(tmp_path, tmp_path) is None


def test_a_second_sequence_that_is_another_organisms_does_not_stand_for_the_specimen():
    near = OWN[:150] + "A" * 10
    assert specimen_reads.own_of({OWN}, {near, OTHER}) == {OWN, near}
    assert specimen_reads.own_of(set(), {near, OTHER}) == {near, OTHER}, "without a main one nothing can tell"
