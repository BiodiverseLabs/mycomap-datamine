"""One made-up run of two specimens, from its saved files to what each well holds."""
import json
import random
import sys
from pathlib import Path

import duckdb
import pytest

sys.path[:0] = [str(Path(__file__).parent.parent)]
import wells  # noqa: E402

draw = random.Random(7)


def rand(n):
    return "".join(draw.choice("ACGT") for _ in range(n))


def change(s, *places):
    for i in places:
        s = s[:i] + "ACGT"["ACGT".index(s[i]) - 1] + s[i + 1:]
    return s


SSU, S58, LSU = rand(60), rand(158), rand(80)
FLANKS = {"ssu_end": SSU[-16:], "s58_start": S58[:16], "s58_end": S58[-16:], "lsu_start": LSU[:16]}
ITS1, MAIN = rand(180), rand(200)
VARIANT = change(MAIN, 20, 60, 100, 140, 180)          # 2.5% away
ERROR = change(MAIN, 90)
OTHER1, OTHER = rand(170), rand(190)                   # the main sequence of the second specimen
ONCE = rand(185)


def whole(its2, its1=ITS1):
    return SSU + its1 + S58 + its2 + LSU


def record(name, bases, quality="I"):
    return f"@{name} 0,0 pool=x\n{bases}\n+\n{quality * len(bases)}\n"


@pytest.fixture(scope="module")
def run(tmp_path_factory):
    d = tmp_path_factory.mktemp("run")
    (d / "files").mkdir()
    marker = "@CLUSTER_BOUNDARY_1:x:reads=100\nNNNNNNNNNN\n+\n!!!!!!!!!!\n"
    main = [record(f"m{i}", whole(MAIN)) for i in range(60)]
    texts = {
        "a": marker + "".join(main + [record(f"e{i}", whole(ERROR)) for i in range(4)] + [record("noisy", whole(rand(200)), "#")]),
        "b": "".join(main[:5] + [record(f"v{i}", whole(VARIANT)) for i in range(25)] + [record(f"o{i}", whole(OTHER, OTHER1)) for i in range(12)] + [record("one", whole(ONCE))]),
        "wrong": "".join(record(f"w{i}", whole(rand(190))) for i in range(3)),
        "c": "".join(record(f"c{i}", whole(OTHER, OTHER1)) for i in range(30)),
        "d": "".join(record(f"d{i}", whole(MAIN)) for i in range(8)),
    }
    files = {k: {"name": f"{k}.fastq", "url": f"https://example.org/{k}?signed=1"} for k in texts}
    for k, f in files.items():
        (d / "files" / wells.local_name(f)).write_text(texts[k])

    def sequence(i, observation, read, bases, file, flags=()):
        return dict(id=i, observation=observation, record_read=read, flags=list(flags), plate="1", well="A01", bases=bases, fastq=[files[file]])
    mixed = MAIN[:100] + "N" + MAIN[101:]
    (d / "reads.json").write_text(json.dumps({"run": "Run1", "reads_from": "saved", "sequences": [
        sequence(1, "inat:1", "main", whole(mixed), "a"), sequence(2, "inat:1", "other", whole(OTHER, OTHER1), "b", ["contaminant"]), sequence(3, "inat:1", None, whole(ONCE), "wrong", ["wrong"]),
        sequence(4, "inat:2", "main", whole(OTHER, OTHER1), "c"), sequence(5, "inat:3", None, whole(MAIN), "d"), dict(sequence(6, "inat:4", None, whole(MAIN), "d"), trashed=True)]}))
    flanks = d / "flanks-test.tsv"
    flanks.write_text("boundary\tflank\treach\tshift\tsupport\n" + "".join(f"{b}\t{f}\t0\t0\t9\n" for b, f in FLANKS.items()))
    wells.cut(d, flanks, 2)
    wells.sort(d, flanks, 2)
    return d


def find(run, observation, sequence):
    row = duckdb.execute(f"select * from '{run}/finds.parquet' where observation = ? and sequence = ?", [observation, sequence]).fetchone()
    return row and dict(zip(wells.FINDS, row))


def test_the_files_of_a_specimen_are_read_once_each_and_without_the_marker(run):
    rows = duckdb.execute(f"select observation, files, reads from '{run}/wells.parquet' order by 1").fetchall()
    assert rows == [("inat:1", 2, 60 + 4 + 1 + 25 + 12 + 1), ("inat:2", 1, 30), ("inat:3", 1, 8)], "a file on the wrong specimen or in the Trash is not that specimen's"


def test_a_specimens_own_variants_and_other_organisms_are_told_apart(run):
    main, variant, other = (find(run, "inat:1", s) for s in (MAIN, VARIANT, OTHER))
    assert (main["belongs"], main["standing"], main["reads"], main["differs"]) == ("own", "kept", 60, 0), "a mixed letter agrees with the bases it stands for"
    assert (variant["belongs"], variant["standing"], variant["reads"], variant["in_consensus"]) == ("own", "kept", 25, False)
    assert (other["belongs"], other["standing"], other["in_consensus"]) == ("other", "kept", True)


def test_likely_errors_and_single_reads_are_kept_and_say_so(run):
    error, once = find(run, "inat:1", ERROR), find(run, "inat:1", ONCE)
    assert (error["belongs"], error["standing"], error["error_of"]) == ("own", "error", MAIN)
    assert (once["belongs"], once["standing"], once["reads"]) == ("other", "few", 1)
    noisy = duckdb.execute(f"select sum(reads) from '{run}/finds.parquet' where observation = 'inat:1' and region = 'ITS2'").fetchone()[0]
    assert noisy == 60 + 4 + 25 + 12 + 1, "a read with too many expected errors gives no sequence"


def test_a_rebuilt_sequence_without_a_like_one_beside_it_stands_for_its_dna():
    long, far = rand(700), rand(700)
    rebuilt = lambda s, used, error_of: (s, 0, used, "doubtful", error_of)
    single = (change(long, 5), 1, 0, "few", "")
    assert wells.stands_alone([rebuilt(long, 40, single[0]), single]) == {long}, "no read of long ITS may be without an error"
    second = change(long, 300)
    assert wells.stands_alone([rebuilt(long, 40, single[0]), rebuilt(second, 12, single[0]), single]) == {long}, "only the best supported one of its kind"
    assert wells.stands_alone([rebuilt(long, 40, single[0]), single, (second, 9, 20, "kept", "")]) == set(), "a kept one shows that DNA"
    assert wells.stands_alone([rebuilt(long, 40, single[0]), single, (far, 9, 20, "kept", "")]) == {long}
    assert wells.stands_alone([rebuilt(long, 40, single[0]), (single[0], 200, 0, "error", "")]) == set(), "a far commoner read explains it"


def test_what_is_another_wells_main_sequence_may_be_a_stray(run):
    assert find(run, "inat:1", OTHER)["stray_of"] == "inat:2"
    assert find(run, "inat:2", OTHER)["stray_of"] == "", "a specimen is no stray in its own well"


def strays(finds, wells_, mains=None, places=None):
    """What with_strays says of each find: (well, sequence) to (stray_of, carryover, in_wells, in_controls)."""
    rows = [(w, wells_[w][0], "ITS2", s, n, n, belongs, standing, None, "", False) for w, s, n, belongs, standing in finds]
    made = [dict(well=w, observation=o, plate=plate, position=place, kind=kind) for w, (o, plate, place, kind) in wells_.items()]
    where = {o: {(plate, place)} for o, plate, place, _ in wells_.values() if o} | (places or {})
    return {(r[0], r[3]): r[-4:] for r in wells.with_strays(rows, made, {("ITS2", s): o for s, o in (mains or {}).items()}, where)}


PLATES = {"W1": ("a", "1", "A01", "specimen"), "W2": ("b", "1", "H12", "specimen"), "W3": ("c", "2", "A01", "specimen"), "W4": ("d", "2", "C05", "specimen"), "W5": ("", "3", "D01", "empty")}


def test_carryover_comes_from_the_same_plate_or_the_same_place_on_another():
    own = [("W1", "X", 50, "own", "kept"), *((w, w, 60, "own", "kept") for w in ("W2", "W3", "W4"))]
    said = strays([*own, *((w, "X", 5, "other", "kept") for w in ("W2", "W3", "W4"))], PLATES, {"X": {"a"}})
    assert [said[w, "X"][:2] for w in ("W1", "W2", "W3", "W4")] == [("", False), ("a", True), ("a", True), ("a", False)], "what shares neither is still a possible stray"
    unknown = {w: (o, "", "", kind) for w, (o, _, _, kind) in PLATES.items()}
    assert strays([*own, ("W2", "X", 5, "other", "kept")], unknown, {"X": {"a"}})["W2", "X"][:2] == ("a", False), "a place that nobody noted is not a shared one"


def test_a_specimens_own_variant_and_what_may_be_the_specimen_are_no_carryover():
    said = strays([("W1", "X", 50, "own", "kept"), ("W2", "X", 50, "own", "kept"), ("W3", "X", 50, "unsorted", "kept")], PLATES, {"X": {"a"}})
    assert not any(s[1] for s in said.values())


def test_dna_in_many_wells_is_no_carryover_where_that_explains_too_few_of_them():
    places = {f"w{i}": (f"s{i}", str(i), f"B{i:02}", "specimen") for i in range(1, 9)} | {"near": ("s9", "1", "H01", "specimen")}
    own = [(w, w, 50, "own", "kept") for w in places if w != "w1"]
    for others, carried in ((("w2", "w3", "w4"), False), (("w2", "w3"), True)):
        said = strays([*own, ("w1", "MOLD", 90, "own", "kept"), *((w, "MOLD", 5, "other", "kept") for w in ("near", *others))], places, {"MOLD": {"s1"}})
        assert said["near", "MOLD"][1] is carried, others


def test_dna_that_fills_another_well_without_being_its_specimen_is_a_possible_stray_and_no_carryover():
    said = strays([("W1", "MOLD", 90, "other", "kept"), ("W1", "X", 10, "own", "kept"), ("W2", "Y", 50, "own", "kept"), ("W2", "MOLD", 8, "other", "kept"), ("W4", "Z", 9, "own", "kept"), ("W4", "X", 3, "other", "kept")], PLATES)
    assert said["W2", "MOLD"][:2] == ("a", False) and said["W1", "MOLD"][:2] == ("", False)
    assert said["W4", "X"][:2] == ("", False), "X is neither validated nor the commonest there"


def test_reads_that_leaked_to_the_same_place_on_another_plate_are_carryover_without_a_validated_sequence():
    own = [("W1", "GUEST", 60, "other", "kept"), ("W1", "X", 90, "unsorted", "kept"), *((w, w, 60, "own", "kept") for w in ("W2", "W3", "W4"))]
    said = lambda n, belongs="other", more=(), wells_=PLATES: strays([*own, *((w, s, n, belongs, "kept") for w in ("W2", "W3", "W4") for s in ("GUEST", "X")), *more], wells_)
    assert {k for k, s in said(6).items() if s[1]} == {("W3", "GUEST"), ("W3", "X")}, "only the same place on another plate, and not the plate itself"
    assert {k for k, s in said(7).items() if s[1]} == {("W3", "X")}, "less than 10 times as common"
    assert not any(s[1] for s in said(6, "own").values()), "a specimen's own variant stays"
    numbers = {w: (o, plate, {"A01": "1"}.get(place, place), kind) for w, (o, plate, place, kind) in PLATES.items()}
    assert not any(s[1] for s in said(6, wells_=numbers).values()), "plates that number their places may count them differently"


def test_a_leak_does_not_explain_dna_that_is_in_many_wells():
    places = {f"w{i}": (f"s{i}", str(i), f"B{i:02}", "specimen") for i in range(1, 9)} | {"leak": ("s9", "9", "B01", "specimen")}
    own = [(w, w, 50, "own", "kept") for w in places if w != "w1"]
    for others, carried in ((("w2", "w3", "w4"), False), (("w2", "w3"), True)):
        said = strays([*own, ("w1", "MOLD", 90, "unsorted", "kept"), *((w, "MOLD", 5, "other", "kept") for w in ("leak", *others))], places)
        assert said["leak", "MOLD"][1] is carried, others


def test_the_other_wells_and_controls_with_a_sequence_are_counted():
    said = strays([*((w, "MOLD", 5, "other", "kept") for w in ("W1", "W2", "W5")), ("W3", "MOLD", 40, "own", "kept"), ("W4", "MOLD", 2, "other", "few")], PLATES)
    assert said["W1", "MOLD"][2:] == (2, 1), "not where it is the specimen's own, nor where it was read once or twice"
    assert said["W4", "MOLD"][2:] == (3, 1) and said["W5", "MOLD"][2:] == (2, 0)


def test_without_a_validated_sequence_nothing_is_called_own_or_other(run):
    assert find(run, "inat:3", MAIN)["belongs"] == "unsorted"


def test_an_its1_and_its2_are_linked_only_by_one_read(run):
    links = {(a, b): n for a, b, n in duckdb.execute(f"select its1, its2, reads from '{run}/links.parquet' where observation = 'inat:1'").fetchall()}
    assert (links[ITS1, MAIN], links[OTHER1, OTHER]) == (60, 12)
    assert (OTHER1, MAIN) not in links and (ITS1, OTHER) not in links


def test_a_whole_wells_run_reads_each_well_apart():
    info = {"reads_from": "whole wells", "sequences": [], "wells": [
        {"plate": 1, "well": "A01", "kind": "specimen", "observation": "inat:1", "reads": [{"name": "x.fastq.gz", "url": "u"}]}, {"plate": 2, "well": "A01", "kind": "specimen", "observation": "inat:1", "reads": [{"name": "y.fastq.gz", "url": "v"}]},
        {"plate": 1, "well": "B01", "kind": "empty", "observation": None, "reads": [{"name": "z.fastq.gz", "url": "w"}]}, {"plate": 1, "well": "C01", "kind": "edna"}]}
    assert [(w["observation"], w["plate"], w["kind"]) for w in wells.wells_of(info)] == [("inat:1", "1", "specimen"), ("inat:1", "2", "specimen"), ("", "1", "empty")]


def test_a_signed_address_is_the_same_file_the_next_day():
    assert wells.local_name({"name": "a.fastq.gz", "url": "https://x/a?sig=1"}) == wells.local_name({"name": "a.fastq.gz", "url": "https://x/a?sig=2"})


def test_a_file_that_does_not_match_its_checksum_is_refused(tmp_path, monkeypatch):
    source = tmp_path / "s.fastq"
    source.write_text(record("r", "ACGT"))
    monkeypatch.setattr(wells.time, "sleep", lambda s: None)
    with pytest.raises(OSError, match="checksum"):
        wells.fetch_one(tmp_path, {"name": "s.fastq", "url": source.as_uri(), "md5": "0" * 32})
    assert Path(wells.fetch_one(tmp_path, {"name": "s.fastq", "url": source.as_uri(), "size": source.stat().st_size})).read_text() == source.read_text()


def test_a_damaged_file_is_read_around_the_damage(tmp_path):
    good = [record(f"r{i}", "ACGT" * 5) for i in range(4)]
    torn = record("torn", "ACGT" * 5)
    path = tmp_path / "a.fastq"
    path.write_text(good[0] + good[1] + torn[:12] + "\n" + "@@@III\n" + good[2] + good[3] + torn[:30])
    assert wells.together([str(path)], tmp_path / "out") == (4, 2)
    path.write_text("<html>\n")
    with pytest.raises(ValueError, match="not a FASTQ"):
        wells.together([str(path)], tmp_path / "out")


def test_a_read_in_two_wells_is_read_in_its_home_or_in_none(tmp_path):
    def well(plate, place, *names):
        path = tmp_path / f"{plate}{place}"
        path.write_text("".join(record(n, "ACGT") for n in names))
        return plate, place, [str(path)]
    wells_ = [well("10", "A01", "x", "three", "own", "own"), well("4", "A01", "x", "far", "three"), well("4", "B01", "far"), well("6", "A01", "y", "z"), well("11", "A01", "y", "three"), well("11", "B01", "z")]
    assert wells.in_two_wells(wells_) == {"x": 1, "y": 4, "z": None, "far": None, "three": None}, "z and far are not at the same place"
    assert wells.together(wells_[0][2], tmp_path / "o") == (3, 0) and wells.together(wells_[0][2], tmp_path / "o", {"x"}) == (2, 0)
