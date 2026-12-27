import io
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import synonymy  # noqa: E402


def answer(*names):
    return {"generatedAt": "2026-12-27T22:43:18Z", "names": [{"earlierName": a, "writings": w, "currentNames": c} for a, w, c in names]}


OLD = ("Russula 'IN49'", ['Russula "sp-IN49"', "Russula sp. ‘IN49’"], ["Russula  nova"])


def test_a_name_is_found_however_it_was_written():
    names = synonymy.read(answer(OLD, ("Agaricus a", ["Agaricus A"], ["Agaricus a", "Agaricus b"])))["names"]
    assert names == {"russula in49": ["Russula  nova"], "russula sp-in49": ["Russula  nova"], "russula sp. in49": ["Russula  nova"], "agaricus a": ["Agaricus b"]}


def test_a_failed_list_leaves_the_one_before(tmp_path, capsys):
    (tmp_path / "pages").mkdir()
    page = tmp_path / synonymy.PAGE
    synonymy.update(tmp_path, lambda _: io.StringIO(json.dumps(answer(OLD))))
    first = page.read_text()
    assert len(json.loads(first)["names"]) == 3
    os.link(page, tmp_path / "old")
    for bad in "not JSON", json.dumps(answer()), json.dumps({"error": "x"}):
        synonymy.update(tmp_path, lambda _: io.StringIO(bad))
        assert page.read_text() == first
    synonymy.update(tmp_path, lambda _: io.StringIO(json.dumps(answer(OLD, ("X y", [], ["X z"])))))
    assert "x y" in page.read_text() and (tmp_path / "old").read_text() == first, "the old edition keeps its own"
    assert capsys.readouterr().err.count("is not used") == 3
