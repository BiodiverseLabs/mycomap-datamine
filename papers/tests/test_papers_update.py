import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import importlib.util

spec = importlib.util.spec_from_file_location("papers_update", Path(__file__).resolve().parents[1] / "update.py")
update = importlib.util.module_from_spec(spec)
spec.loader.exec_module(update)

STATUS = pd.DataFrame(dict(study=["A", "B", "C", "D"], match_status=["matched", "unmatched", "unmatched", "possible"],
                           last_searched=["2026-01-01", "2026-01-01", "2026-12-20", "2026-02-01"]))


def test_choose():
    new, again = update.choose(["A", "B", "C", "D", "E", "F"], {"F"}, STATUS, "2026-12-29", 90, 10)
    assert new == ["F", "E"] and again == ["B", "D"]
    assert update.choose(["A", "B", "C", "D", "E", "F"], {"F"}, STATUS, "2026-12-29", 90, 3) == (["F", "E"], ["B"])


def test_merge_keeps_other_sources():
    old = dict(papers=pd.DataFrame(dict(paper_key=["p1"])), study_status=STATUS,
               study_papers=pd.DataFrame(dict(study=["A", "B"], paper_key=["p1", "p1"])),
               recovered_values=pd.DataFrame(dict(study=["B", "B"], value=["x", "y"], credit=["GlobalFungi", None])))
    new = dict(papers=pd.DataFrame(dict(paper_key=["p1", "p2"])),
               study_status=pd.DataFrame(dict(study=["B"], match_status=["matched"], last_searched=["2026-12-29"])),
               study_papers=pd.DataFrame(dict(study=["B"], paper_key=["p2"])),
               recovered_values=pd.DataFrame(dict(study=["B"], value=["z"], credit=[None])))
    m = update.merge(old, new, {"B"})
    assert list(m["papers"].paper_key) == ["p1", "p2"]
    assert dict(zip(m["study_status"].study, m["study_status"].match_status))["B"] == "matched" and len(m["study_status"]) == 4
    assert set(zip(m["study_papers"].study, m["study_papers"].paper_key)) == {("A", "p1"), ("B", "p2")}
    assert set(m["recovered_values"].value) == {"x", "z"}


def test_public_leaves_out_sentences():
    t = pd.DataFrame(dict(value=["Samples were collected " * 9, "Ohio"], normalized=["New York", None], quote=["a", "b"]))
    p = update.public("recovered_values", t)
    assert list(p.value) == ["New York", "Ohio"] and "quote" not in p
