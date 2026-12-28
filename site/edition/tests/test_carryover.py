"""Which non-target sequences most likely came from another well of their run."""
import gzip
import json
import os
import sqlite3
import sys

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [os.path.dirname(HERE), HERE]
import carryover  # noqa: E402
import update_specimens  # noqa: E402
from layout import checksum  # noqa: E402
from test_mycomap_source import TRASH, table, with_trash  # noqa: E402
from test_specimens_update import NEXT, live, night  # noqa: E402, F401


def sequence(i, specimen, plate, place, bases, flags="", main=False, run="run 1"):
    return i, specimen, run, plate, place, flags, main, [("ITS2", b) for b in bases.split()]


MAIN = sequence("m", "a", "1", "A01", "X", main=True)


@pytest.mark.parametrize("name, run", [("Run24_Summary", "run 24"), ("ONT024-BH5", "run 24"), ("Run167", "run 167"), ("Rerun018_Summary", "rerun 18"), ("RR18", "rerun 18"), ("Sanger plate", "Sanger plate"), (None, "")])
def test_a_run_is_known_by_its_number_and_a_rerun_is_another(name, run):
    assert carryover.run_of(name) == run


def test_a_number_whose_parts_have_other_specimens_in_the_same_wells_is_several_runs():
    first = [("Run138_Summary", "1", f"A0{n}", f"a{n}") for n in (1, 2, 3)]
    other = [("Run138_Lichen", "1", f"A0{n}", f"b{n}") for n in (1, 2)]
    assert carryover.runs_of(first + other) == {"Run138_Summary": "run 138: Run138_Summary", "Run138_Lichen": "run 138: Run138_Lichen"}
    again = [("Run138_Short", *w[1:]) for w in first]
    assert set(carryover.runs_of(first + again + other[:1]).values()) == {"run 138"}, "one well with a mistake is no other run"


@pytest.mark.parametrize("plate, place, flags, run, said", [
    ("1", "H12", "contaminant", "run 1", {"o"}), ("7", "A01", "contaminant,low", "run 1", {"o"}), ("7", "H12", "contaminant", "run 1", set()),
    ("1", "H12", "", "run 1", set()), ("1", "H12", "contaminant,wrong", "run 1", set()), ("1", "H12", "contaminant", "run 2", set()), ("", "", "contaminant", "run 1", set())])
def test_carryover_is_non_target_dna_from_the_same_plate_or_the_same_place_of_one_run(plate, place, flags, run, said):
    assert carryover.carried([MAIN, sequence("o", "b", plate, place, "X", flags, run=run), sequence("n", "b", plate, place, "Y", run=run)]) == said


def test_only_a_validated_sequence_counts_as_where_it_came_from():
    """A Hypomyces beside a bolete full of the same Hypomyces is no sign of carryover."""
    held = [sequence("parasite", "a", "1", "A01", "X", "contaminant"), sequence("other", "c", "1", "C01", "X"), sequence("o", "b", "1", "B01", "X", "contaminant")]
    assert carryover.carried(held) == set()


@pytest.mark.parametrize("others, said", [(3, set()), (2, {"near"})])
def test_dna_in_many_wells_that_nothing_explains_is_no_carryover(others, said):
    held = [MAIN, sequence("near", "b", "1", "B01", "X", "contaminant"), sequence("nb", "b", "1", "B01", "Y")]
    for n in range(others):
        held += [sequence(f"far{n}", f"s{n}", str(n + 5), f"C{n:02}", "X", "contaminant"), sequence(f"n{n}", f"s{n}", str(n + 5), f"C{n:02}", f"Z{n}")]
    assert carryover.carried(held) == said


def test_the_daily_update_finds_it_and_marks_the_lists(live, tmp_path):  # noqa: F811
    folder = tmp_path / "next"
    url = with_trash(folder, night(folder, "2026-12-23", NEXT + [(700, TRASH["MM902"], "Amanita muscaria", "inat:700", True)]))
    # MM700 is on plate 3 of the run, and so is MM902, which was set aside as non-target.
    links, page = folder / "specimen-links.gz", json.loads((folder / "list.json").read_text())
    rows = gzip.decompress(links.read_bytes()).decode().split("\n")
    at = {c: n for n, c in enumerate(rows[0].split("\t"))}
    for n, row in enumerate(rows):
        if (cells := row.split("\t"))[at["mm_id"] if len(row) else 0] == "MM700":
            cells[at["run_name"]], cells[at["plate"]], cells[at["well"]] = "Run162_Summary", "03", "40"
            rows[n] = "\t".join(cells)
    links.write_bytes(gzip.compress("\n".join(rows).encode()))
    names = folder / "mycomap-sequences.gz"
    rows = gzip.decompress(names.read_bytes()).decode().rstrip("\n").split("\n")
    names.write_bytes(gzip.compress("".join(f"{r}\t{'record_read' if n == 0 else 'main'}\n" for n, r in enumerate(rows)).encode()))
    for path in (links, names):
        next(f for f in page["latest"]["files"] if f["id"] == path.stem)["sha256"] = checksum(path)
    (folder / "list.json").write_text(json.dumps(page))
    made = update_specimens.update(str(live), str(live.parent), url)
    assert sqlite3.connect(f"{made}/specimens.sqlite").execute("select id from carryover").fetchall() == [("MM902",)]
    said = {r["mm_id"]: r["likely_carryover"] for name in carryover.LISTS for r in table(f"{made}/{name}")}
    assert said["MM902"] == "yes" and {v for k, v in said.items() if k != "MM902"} == {"no"} and said["MM700"] == "no"
    assert json.load(open(f"{made}/pages/mycomap.json"))["likely_carryover"] == 1
