"""Finds that are probably contamination get a category of their own."""
import json
import sys
from pathlib import Path

import duckdb

sys.path[:0] = [str(Path(__file__).parent.parent)]
import weak  # noqa: E402


def a_report(finds, status="known", sequence="ACGT"):
    """A pool with one DM number. finds: {well: (sample, role, counted reads of the well, reads of the DM number)}"""
    wells = [dict(run=r, id=r, plate="P", well=r, sample=s, role=role, assumed=False, reads=n, counted=n, outcomes={"kept": n}) for r, (s, role, n, _) in finds.items()]
    there = [[r, k] for r, (*_, k) in finds.items() if k]
    d = dict(dm="DM1", region="ITS2", length=4, sequence=sequence, status=status, kept=True, reads=sum(k for _, k in there), outcomes={"kept": 1}, partial=0, samples=9, wells=len(there), blank_reads=0,
        in_wells=there, datamine=None, private=dict(reads=3, samples=1), page=False, likely_error_of="", chimera_of="", variant_of="", repeat_of="", neighbours=[], name="Rosa alba", level="species", group="plant",
        why="", names_close=0, matches=[], cannot_tell_from=[])
    return dict(title="T", format=1, joins=True, notes=["first"], reads=1, counted=1, outcomes=[], wells=wells, dm_numbers=[d])


def split(*reports, **more):
    pools = [weak.Pool(r) for r in reports]
    most = weak.strongest(pools)
    for p in pools:
        weak.split(p, most, **more)
    return [r["dm_numbers"][0] for r in reports]


def test_a_find_far_below_the_strongest_sample_no_longer_counts():
    d, = split(a_report({"a": ("Oak", "sample", 1000, 500), "b": ("Elm", "sample", 1000, 9), "c": ("Ash", "sample", 1000, 10), "e": ("Empty", "blank", 1000, 1)}))
    assert (d["samples"], d["weak_samples"], d["weak_reads"], d["weak_wells"]) == (2, 1, 9, [["b", 9, "share"]])
    assert d["in_wells"] == [["a", 500], ["c", 10], ["e", 1]] and (d["reads"], d["name"]) == (520, "Rosa alba"), "reads and names stay, and blanks are not judged"


def test_the_wells_of_one_sample_are_judged_together():
    d, = split(a_report({"a": ("Oak", "sample", 1000, 500), "b": ("Elm", "sample", 500, 1), "c": ("Elm", "sample", 500, 12)}))
    assert (d["samples"], d["weak_samples"]) == (2, 0)


def test_the_strongest_sample_can_be_in_another_pool():
    here, there = split(a_report({"a": ("Oak", "sample", 1000, 9)}), a_report({"a": ("Elm", "sample", 1000, 500)}))
    assert (here["samples"], here["weak_samples"], there["samples"]) == (0, 1, 1)


def test_a_sample_with_very_few_reads_is_no_measure_for_the_others():
    d, = split(a_report({"a": ("Oak", "sample", 10, 9), "b": ("Elm", "sample", 1000, 9)}))
    assert (d["samples"], d["weak_samples"]) == (2, 0)


def test_reads_are_a_second_measure_only_when_asked():
    finds = {"a": ("Oak", "sample", 10000, 5000), "b": ("Elm", "sample", 200, 20)}
    assert split(a_report(finds))[0]["samples"] == 2 and split(a_report(finds), by_reads=True)[0]["samples"] == 1


def test_weak_and_other_finds_together_are_all_finds_and_every_well_is_known():
    r = a_report({"a": ("Oak", "sample", 1000, 500), "b": ("Elm", "sample", 1000, 4), "c": ("Empty", "blank", 9, 1)})
    d = split(r)[0]
    assert d["in_wells"] == [["a", 500], ["c", 1]] and d["weak_wells"] == [["b", 4, "share"]], "a blank's never is one"
    assert {w[0] for w in d["in_wells"] + d["weak_wells"]} == {w["run"] for w in r["wells"]} and d["reads"] == 505


def test_a_person_can_mark_a_dm_number_in_one_sample():
    r = a_report({"a": ("Oak", "sample", 1000, 500), "b": ("Elm", "sample", 1000, 400)})
    for listed, wells in (({("elm", "DM1"): "weak"}, [["b", 400, "person"]]), ({("elm", "DM2"): "weak", ("yew", "DM1"): "weak"}, [])):
        assert split(r, by_hand=listed)[0]["weak_wells"] == wells
    assert "judged so by a person" not in r["notes"][-1]
    thin = a_report({"a": ("Oak", "sample", 1000, 500), "b": ("Elm", "sample", 1000, 4)})
    assert split(thin)[0]["weak_samples"] == 1 and split(thin, by_hand={("elm", "DM1"): "counts"})[0]["weak_samples"] == 0


def test_doing_it_twice_changes_nothing():
    r = a_report({"a": ("Oak", "sample", 1000, 500), "b": ("Elm", "sample", 1000, 9)})
    split(r)
    once = json.dumps(r)
    split(r)
    assert json.dumps(r) == once and len(r["notes"]) == 2


def test_these_pools_do_not_support_each_other(tmp_path, monkeypatch):
    for name, sample in (("p1", "Oak"), ("p2", "Elm")):
        (tmp_path / "in" / name).mkdir(parents=True)
        (tmp_path / "in" / name / "report.json").write_text(json.dumps(a_report({"a": (sample, "sample", 1000, 1)}, "elsewhere", "ACGT" if name == "p1" else "AAAA")))
        (tmp_path / "counts" / name / "report").mkdir(parents=True)
    (tmp_path / "counts" / "p3" / "report").mkdir(parents=True)
    rows = {"p1": [("ACGT", "Oak", 1)], "p2": [("ACGT", "Elm", 1), ("AAAA", "Elm", 1)], "p3": [("AAAA", "Yew", 4), ("AAAA", "elm ", 7)]}
    for name, some in rows.items():
        duckdb.execute(f"""copy (select 'ITS2' region, s as sequence, w as sample, n as reads, false as error, '{name}' as pool, '' as replaces from (values {', '.join(map(str, some + [("CC", "x", 1)]))}) t(s, w, n))
            to '{tmp_path}/counts/{name}/report/counts.parquet' (format parquet)""")
    monkeypatch.setattr(sys, "argv", ["weak.py", str(tmp_path / "in"), str(tmp_path / "out"), "--counts", str(tmp_path / "counts")])
    weak.main()
    one, two = (json.loads((tmp_path / "out" / n / "report.json").read_text())["dm_numbers"][0] for n in ("p1", "p2"))
    assert (one["private"], one["samples"], one["weak_samples"], one["weak_wells"]) == (None, 0, 1, [["a", 1, "pools"]]), "only p2 has it too"
    assert (two["private"], two["samples"], two["weak_samples"]) == (dict(reads=4, samples=1), 1, 0), "p3 has it, in a sample that p2 lacks"
    left = {n: {s for s, in duckdb.execute(f"select sequence from '{tmp_path}/out/{n}/counts.parquet'").fetchall()} for n in ("p1", "p2")}
    assert left == {"p1": {"CC"}, "p2": {"ACGT", "AAAA", "CC"}}, "a weak find supports nobody"
    assert "\tyes" in (tmp_path / "out" / "p1" / "wells.tsv").read_text()
