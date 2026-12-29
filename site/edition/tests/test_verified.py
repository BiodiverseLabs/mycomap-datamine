"""Which variants of MycoMap's specimens repeat, and which other DNA comes back in specimens of one species."""
import csv
import gzip
import hashlib
import json
import os
import sqlite3
import sys
from collections import Counter, defaultdict

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [os.path.dirname(HERE), HERE]
import update_specimens  # noqa: E402
import verified  # noqa: E402
from layout import checksum  # noqa: E402
from test_specimens_update import NEXT, live, night, some  # noqa: E402, F401

WELLS = defaultdict(set, {("run 1", "a"): {("1", "A1")}, ("run 1", "near"): {("1", "H12")}, ("run 1", "far"): {("7", "C3")}, ("run 2", "a"): {("1", "A1")}, ("run 2", "b"): {("1", "A1")}})


@pytest.mark.parametrize("name, said", [("Amanita muscaria", True), ("Mycena sp. 'IN10'", True), ("Galerina 'vittiformis PNW10'", True), ("Mycena sp.", False), ("Mycena", False), ("Agaricales", False), ("", False), (None, False)])
def test_a_genus_alone_is_no_species(name, said):
    assert verified.is_species(name) == said


@pytest.mark.parametrize("name, species", [("Amanita muscaria", "Amanita muscaria"), ("Amanita muscaria var. guessowii", "Amanita muscaria"), ("Amanita sp. 'muscaria-PNW03'", "Amanita muscaria"), ("Hygrophorus 'chrysodon PNW09'", "Hygrophorus chrysodon"),
                                           ("Russula aosma Singer", "Russula aosma"), ("Mycena sp. 'IN10'", "Mycena sp. 'IN10'"), ("Russula sp. 'woo18'", "Russula sp. 'woo18'"), ("Russula sp. 'flavoxerampelina'", "Russula sp. 'flavoxerampelina'"), ("Rhodocybe sp. 'CA01 x CA03'", "Rhodocybe sp. 'CA01 x CA03'")])
def test_varieties_and_codes_go_with_their_species_as_on_its_page(name, species):
    assert verified.species_of(name) == species


def test_a_runner_up_close_to_the_first_is_dominant_too():
    assert verified.dominant({"x": 100, "y": 80, "z": 79}) == ["x", "y"]
    assert verified.dominant({}) == verified.dominant({"x": 0}) == []


def test_the_cleaned_reads_decide_where_they_are_enough():
    saved = [("x", 90, "run 1", False, False), ("y", 10, "run 1", False, False)]
    said = lambda reads: {i: v[0] for i, v in verified.variants_of(saved + [("y", reads, "run 1", True, False), ("x", 2, "run 1", True, False)]).items()}
    assert said(30) == {"x": None, "y": "dominant"} and said(9) == {"x": "dominant", "y": None}


@pytest.mark.parametrize("other, run, said", [("near", "run 1", None), ("far", "run 1", (1, 0)), ("b", "run 2", (1, 0)), ("a", "run 2", (0, 1)), (None, None, None)])
def test_a_secondary_variant_must_repeat_where_no_well_explains_it(other, run, said):
    own = {("a", 1): [("top", 100, "run 1", False, False), ("second", 9, "run 1", False, False)]}
    if other:
        own.setdefault((other, 1), []).append(("second", 200 if other != "a" else 9, run, False, False))
    found = {(i, o): v for _, i, o, *v in verified.secondary(own, WELLS)}
    assert found["top", "a"][0] == "dominant"
    assert (found["second", "a"][0], tuple(found["second", "a"][4:6])) == ("verified secondary", said) if said else ("second", "a") not in found


def test_a_second_read_does_not_make_dna_the_specimens_own():
    main, second = "ACGTTGCA" * 10, "GGATCCTA" * 10
    assert verified.judged(second, {main}, "own", 0.0)[0] == "other" and verified.judged(main, {main}, "other", 0.6) == ("own", 0.0)
    assert verified.judged("T" + main[1:], {second, main}, "unsorted", None) == ("own", 1 / 80) and verified.judged("TTTTT" + main[5:], {main}, "own", 0.0)[0] == "unclear"
    assert verified.judged(second, set(), "own", 0.02) == ("own", 0.02)


def test_mixed_letters_are_no_exact_copy():
    own = {("a", 1): [("top", 100, "run 1", False, False), ("mixed", 9, "run 1", False, True)], ("b", 1): [("mixed", 50, "run 2", False, True)]}
    assert ("mixed", "a") not in {(i, o) for _, i, o, *_ in verified.secondary(own, WELLS)}


@pytest.mark.parametrize("other, name, run, said", [("b", "One two", "run 2", True), ("near", "One two", "run 1", False), ("b", "Three four", "run 2", False), (None, None, None, False)])
def test_what_is_farther_off_counts_only_where_nothing_else_explains_it(other, name, run, said):
    own = {("a", 1): [("top", 100, "run 1", False, False)]}
    if other:
        own[other, 1] = [("other", 50, run, False, False)]
    wider = {("a", 1): [("other", 9, "run 1", False, False)]}
    found = {(i, o): tag for _, i, o, tag, *_ in verified.secondary(own, WELLS, wider, {"a": "One two", other: name})}
    assert found.get(("other", "a")) == ("verified secondary" if said else None) and found["top", "a"] == "dominant"


def test_distinct_is_far_from_the_dominant_one_and_from_what_is_close_to_it():
    apart = {("top", "close"): 0.4, ("top", "far"): 3, ("top", "edge"): 1.5, ("top", "beside"): 1.8, ("top", "stray"): 4, ("top", "else"): 30, ("close", "else"): 30, ("close", "far"): 2.8, ("close", "edge"): 1.5, ("close", "beside"): 1.4, ("close", "stray"): 4}
    asked = []

    def measure(pairs):
        asked.append(pairs)
        return {p: apart[tuple(sorted(p[1:], key=("top", "close", "far", "edge", "beside", "stray", "else").index))] for p in pairs}
    row = lambda i, tag="verified secondary", explained=False: (1, i, "a", tag, 9, None, False, 1, 0, explained)
    found, beside = verified.with_distances([row("top", "dominant"), row("close"), row("far"), row("edge"), row("beside"), row("stray", explained=True), row("else"), (1, "alone", "b", "verified secondary", 0, None, False, 1, 0, False)], measure)
    assert {r[1]: r[9:] for r in found} == {"top": (None, 0), "close": (0.4, 0), "far": (3, 1), "edge": (1.5, 1), "beside": (1.8, 0), "stray": (4, 0), "else": (30, 0), "alone": (None, 0)}
    assert len(asked) == 2 and beside[1, "close", "top"] == 0.4 and {(i, d) for _, i, d in beside} == {(i, "top") for i in ("close", "far", "edge", "beside", "stray", "else")}


def others(where, names=None, told=None, dna_of=None, called=("", "")):
    names = names or {"a": "Amanita una", "b": "Amanita una", "near": "Amanita una", "far": "Amanita una"}
    full = {(1, "x", o): (0.5, False) for o, _ in where} | {(1, "x", o): t for o, t in (told or {}).items()}
    return verified.non_targets({(1, "x"): set(where)}, full, names, WELLS, Counter({n: 50 for n in names.values()} | {"Rest": 100_000}), dna_of or {}, {(1, "x"): called})


def test_other_dna_is_verified_in_two_specimens_of_one_species():
    assert [(s, o, runs, general, own) for s, _, _, o, runs, general, own in others([("a", "run 1"), ("b", "run 2")])] == [("Amanita una", ["a", "b"], 2, False, False)]
    assert others([("a", "run 1"), ("a", "run 2")]) == [], "one specimen, read twice"
    assert others([("a", "run 1"), ("near", "run 1")]) == [], "one well may explain both"
    assert others([("a", "run 1"), ("b", "run 2")], {"a": "Amanita una", "b": "Amanita alia"}) == []
    assert others([("a", "run 1"), ("b", "run 2")], dna_of={(1, "x"): {"Amanita una": 1}}) == [], "it is the species' own"


def test_dna_that_may_be_the_species_own_is_told_apart():
    pair = [("a", "run 1"), ("b", "run 2")]
    said = lambda **more: others(pair, **more)[0][-1]
    assert said(told={"a": (0.12, False)}) and not said(told={"a": (0.12, False)}, dna_of={(1, "x"): {"Boletus alius": 1}})
    assert said(told={"a": (0.5, True), "b": (0.5, True)}) and not said(told={"a": (0.5, True)})
    assert said(called=("Amanita", "tentative")) and not said(called=("Hypomyces", "tentative")) and not said(called=("Amanita alia", "MycoMap"))


def test_what_is_everywhere_is_general():
    assert verified.by_chance(2, 3, 0.5) == pytest.approx(0.5) and verified.by_chance(2, 50, 0.0001) < verified.CHANCE < verified.by_chance(2, 500, 0.004)


@pytest.mark.parametrize("parts, tag", [(["dominant", "dominant"], "dominant"), (["dominant", "verified secondary"], "verified secondary"), (["dominant", None], None), (["verified non-target"], "verified non-target"), (["dominant", "verified non-target"], None)])
def test_a_whole_sequence_is_as_good_as_its_parts(parts, tag):
    assert verified.tag_of(parts) == tag


def test_the_daily_update_tags_the_sequences_and_lists_the_non_targets(live, tmp_path):  # noqa: F811
    top, second, yeast, once = (some(n, 300) for n in (8001, 8002, 8003, 8004))
    changed = lambda *at: "".join(("A" if b != "A" else "C") if i in at else b for i, b in enumerate(top))
    second, far = changed(100), changed(*range(20, 140, 10))  # 0.33% and 4%
    # number, bases, observation, reads, flags, record_read, plate, well, run
    rows = [(701, top, "inat:701", 100, "", "main", "1", "A01", "Run1"), (702, second, "inat:701", 20, "", "other", "1", "A01", "Run1"), (703, yeast, "inat:701", 9, "contaminant", "other", "1", "A01", "Run1"),
            (704, top, "inat:704", 100, "", "main", "2", "B02", "Run1"), (705, second, "inat:704", 30, "", "other", "2", "B02", "Run1"), (706, yeast, "inat:704", 9, "contaminant", "other", "2", "B02", "Run1"), (707, once, "inat:704", 9, "contaminant", "other", "2", "B02", "Run1"),
            (708, far, "inat:701", 9, "", "other", "1", "A01", "Run1"), (709, far, "inat:704", 9, "", "other", "2", "B02", "Run1")]
    folder = tmp_path / "next"
    url = night(folder, "2026-12-23", NEXT + [(n, b, "Saitozyma podzolica" if "contaminant" in f else "Amanita muscaria", o, read == "main") for n, b, o, _, f, read, *_ in rows])
    page, about = json.loads((folder / "list.json").read_text()), {f"MM{r[0]}": r for r in rows}
    for name, columns in (("mycomap-sequences", {"reads_in_consensus": 3, "flags": 4, "record_read": 5}), ("specimen-links", {"plate": 6, "well": 7, "run_name": 8})):
        path = folder / f"{name}.gz"
        with gzip.open(path, "rt", newline="") as f:
            table = list(csv.DictReader(f, delimiter="\t"))
        for r in table:
            r |= {c: about[r["mm_id"]][at] if r["mm_id"] in about else r.get(c, "main" if c == "record_read" else "") for c, at in columns.items()}
        with gzip.open(path, "wt", newline="") as f:
            w = csv.DictWriter(f, list(dict.fromkeys([*table[0], *columns])), delimiter="\t", lineterminator="\n")
            w.writeheader()
            w.writerows(table)
        next(x for x in page["latest"]["files"] if x["id"] == name)["sha256"] = checksum(path)
    (folder / "list.json").write_text(json.dumps(page))
    made = update_specimens.update(str(live), str(live.parent), url)
    db = sqlite3.connect(f"{made}/specimens.sqlite")
    tags = dict(db.execute("select id, tag from tag"))
    assert {i: tags.get(i) for i in about} == {"MM701": "dominant", "MM704": "dominant", "MM702": "verified secondary", "MM705": "verified secondary", "MM703": "verified non-target", "MM706": "verified non-target", "MM707": None, "MM708": "verified secondary", "MM709": "verified secondary"}
    assert db.execute("select id, from_dominant2, distinct2 from tag where id in ('MM701', 'MM702', 'MM708') order by id").fetchall() == [("MM701", None, 0), ("MM702", 0.33, 0), ("MM708", 4.0, 1)]
    dm = lambda x: hashlib.sha256(x.encode()).digest()
    assert db.execute("select specimen, species, its1, id1, specimens1, its2, id2, specimens2 from tag where id = 'MM703'").fetchall() == [("inat:701", "Amanita muscaria", None, None, None, "verified non-target", dm(yeast), 2)]
    assert db.execute("select species, its2, id2, specimens2 from tag where id = 'MM701'").fetchall() == [(None, "dominant", dm(top), 2)]
    assert dict(db.execute("select * from specimen_name where specimen in ('inat:701', 'inat:704')")) == {"inat:701": "Amanita muscaria", "inat:704": "Amanita muscaria"}
    with gzip.open(f"{made}/{verified.MADE[1]}", "rt") as f:
        listed = list(csv.DictReader(f, delimiter="\t"))
    assert [(r["species"], r["DM"], r["name"], r["name_from"], r["specimens"], r["found_in"]) for r in listed] == [("Amanita muscaria", "DM" + hashlib.sha256(yeast.encode()).hexdigest()[:12], "Saitozyma podzolica", "MycoMap", "2", "inat:701 inat:704")]
    assert json.load(open(f"{made}/pages/mycomap.json"))["verified"]["verified_non_targets"] == 1
    assert set(verified.MADE) < set(json.load(open(f"{made}/manifest.json"))["files"])
