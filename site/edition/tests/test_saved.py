"""What the search page works out from a saved result, as the server would answer. Needs node, which runs the page's own functions."""
import json
import pathlib
import subprocess

SAVED = pathlib.Path(__file__).parents[2] / "web/assets/saved.js"
FILE = {
    "format": 1, "edition": "e", "difference": 0.03, "sequence": "ACGT", "made": 1, "loci": False, "land": None, "search": {"pieces": []},
    "samples": {"id": {"values": ["S0", "S1", "S2", "S3"], "at": [0, 1, 2, 3]}, "study": {"values": ["A", "B", "C"], "at": [0, 1, 1, 2]}, "material": {"values": ["soil", "leaf"], "at": [1, 0, 0, None]}},
    # B is the same samples as A, deposited again.
    "studies": {"A": {"title": "One", "group": "A"}, "B": {"title": "Again", "group": "A"}, "C": {"title": None, "group": "C"}},
    "held": {"ITS1": {"x": {"at": [2, 0], "reads": [5, 1]}}, "ITS2": {"y": {"at": [2, 1, 3], "reads": [7, 2, 1]}}},
    "records": {"MM1": {"map": [1, 2]}}, "checked": {"ITS1": {"samples": 9}, "both": {"samples": 10}},
    "distances": {"ITS1 show": {"counts": [1]}, "ITS1 hide": {"error": "too short"}}, "names": {"complete": True, "found": {"inat:1": [{"name": "n"}]}},
}


def ask(path, body=None, file=FILE):
    program = SAVED.read_text() + """;const [file, path, body] = JSON.parse(require('fs').readFileSync(0));
let out; try { out = savedResult(file).answer(path, body); } catch (e) { out = { error: e.message }; } console.log(JSON.stringify(out));"""
    return json.loads(subprocess.run(["node", "-e", program], input=json.dumps([file, path, body]), capture_output=True, text=True, check=True).stdout)


def test_merged_matches_count_each_sample_and_study_once():
    both = ask("sequences/together", {"ITS1": ["x"], "ITS2": ["y"]})
    assert (both["samples"], both["studies"], both["checked"]) == (4, 2, {"samples": 10}), "S2 has both, and B is A deposited again"
    assert both["materials"] == [["soil", 2], ["leaf", 1]]
    one = ask("sequences/together", {"ITS1": ["x", "only on a specimen"]})
    assert (one["samples"], one["studies"], one["checked"]) == (2, 1, {"samples": 9})


def test_the_map_gets_the_samples_with_all_their_reads():
    found = ask("sequences/finds", {"ITS1": ["x"], "ITS2": ["y"], "records": ["MM1", "MM2"]})
    assert found["reads"] == [1, 2, 12, 1]
    assert found["columns"]["study"]["at"] == [0, 1, 1, 2]
    assert (found["studies"], found["records"]) == ({"A": "One", "B": "Again", "C": None}, {"MM1": {"map": [1, 2]}})


def test_the_samples_of_a_match_keep_their_order():
    listed = ask("sequences/y/samples?region=ITS2&limit=2")
    assert listed["total"] == 3
    assert [(s["id"], s["reads"], s["study"], s["study_title"], s["material"]) for s in listed["samples"]] == [("S2", 7, "B", "Again", "soil"), ("S1", 2, "B", "Again", "soil")]


def test_names_and_charts_are_those_that_were_saved():
    assert ask("current", {"records": ["inat:1", "MM2"]}) == {"complete": True, "found": {"inat:1": [{"name": "n"}]}}
    asked = {"region": "ITS1", "difference": 0.03, "likely_errors": "show"}
    assert ask("distances", json.dumps(asked)) == {"counts": [1]}
    assert ask("distances", json.dumps({**asked, "likely_errors": "hide"})) == {"error": "too short"}


def test_what_is_not_in_the_file_is_never_guessed():
    assert "error" in ask("tree")
    assert "error" in ask("search", file={**FILE, "format": 2})
