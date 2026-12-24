import json
import re
import sys
from pathlib import Path

import duckdb
import pytest

sys.path.insert(0, str(Path(__file__).parents[1]))
import find  # noqa: E402
import open_reads  # noqa: E402
import rules  # noqa: E402


@pytest.fixture(scope="module")
def con():
    c = duckdb.connect()
    find.its_rules().register(c)
    rules.register(c)
    return c


@pytest.mark.parametrize("text, expected", [
    ("Fusarium EF-1a amplicon sequencing", ["TEF1"]), ("EF1α", ["TEF1"]), ("translation elongation factor 1-alpha", ["TEF1"]),
    ("RPB2 amplicon", ["RPB2"]), ("BenA_E5", ["Beta-tubulin"]), ("β-tubulin", ["Beta-tubulin"]), ("soil_18S_3", ["SSU"]),
    ("NS31/AML2", ["SSU"]), ("28S D1/D2", ["LSU"]), ("Foal Q4_mtLSUrRNA", ["mtLSU"]), ("fungal nirK gene", ["Fungal nirK / P450nor"]),
    ("CaM amplicon", ["Calmodulin"]), ("cyp51A of A. fumigatus", ["CYP51 / ERG11"]),
    ("Primers: CCTGCC(ACT)TTTGTACACAC", []), ("rbcL (rbcLcbx) region", []), ("16S V4 of soil", []), ("the act of sampling", [])])
def test_loci(con, text, expected):
    assert con.execute("select loci(?)", [text]).fetchone()[0] == expected
    assert con.execute("select any_locus(?)", [text]).fetchone()[0] == bool(expected)


def test_its_rules_are_the_catalogs(con):
    assert con.execute("select is_its('soil_its_3'), is_its('its sampling')").fetchone() == (True, False)


def test_shows():
    assert find.shows({"SSU:fungi": .5, "SSU:other": .2, "ITS:fungi": .1}) == {"SSU": "fungi"}
    assert find.shows({"SSU:fungi": .1, "SSU:other": .6}) == {"SSU": "mixed"}
    assert find.shows({"SSU:fungi": .04, "SSU:other": .6}) == {"SSU": "other"}
    assert find.shows({"LSU:?": .2}) == {"LSU": "other"}
    assert find.shows({"RPB2:fungi": .06}) == {} and find.shows({"RPB2:fungi": .06}, ["RPB2"]) == {"RPB2": "fungi"}
    assert find.shows({"COX1:fungi": .3, "COX1:other": .2}) == {"COX1": "mixed"}


def call(ok=True, its=0, **hits):
    return dict(ok=ok, fungal_its=its, hits={k.replace("_", ":"): v for k, v in hits.items()})


def test_group_follows_its_opened_runs():
    g = {("S", "SSU@0"): [(r, ["SSU"], True) for r in ("R1", "R2", "R3", "R4")]}
    calls = {r: call(SSU_fungi=.9) for r in ("R1", "R2", "R3")}
    rows, todo = find.decide(g, calls)
    assert sorted(rows) == [("R1", "SSU", "fungi", "reads"), ("R2", "SSU", "fungi", "reads"), ("R3", "SSU", "fungi", "reads"), ("R4", "SSU", "fungi", "group")]
    assert todo == []


def test_reads_overrule_labels():
    g = {("S", "LSU@0"): [("R1", ["LSU"], True), ("R2", ["LSU"], True)]}
    assert find.decide(g, {"R1": call(**{"16S_other": .9}), "R2": call(**{"16S_other": .9})})[0] == []
    assert find.decide(g, {"R1": call(its=.9), "R2": call(its=.9)})[0] == []
    # nothing opened: the labels are all there is, and both runs are asked for
    rows, todo = find.decide(g, {})
    assert {r[3] for r in rows} == {"labels"} and sorted(todo) == ["R1", "R2"]
    # a label that says nothing of fungi is not enough
    assert find.decide({("S", "LSU@0"): [("R1", ["LSU"], False)]}, {})[0] == []


def test_mixed_group_opens_more():
    g = {("S", "LSU+SSU@study"): [(f"R{i}", ["SSU", "LSU"], True) for i in range(60)]}
    calls = {"R1": call(SSU_fungi=.9), "R2": call(LSU_fungi=.9), "R3": call(**{"16S_other": .9})}
    assert len(find.decide(g, calls)[1]) == find.OPEN_MIXED - 3


def test_untested_loci_need_a_label():
    calls = {"R1": call(mtLSU_fungi=.9)}
    assert find.decide({("S", "@none"): [("R1", [], False)]}, calls)[0] == []
    assert find.decide({("S", "mtLSU@0"): [("R1", ["mtLSU"], True)]}, calls)[0] == [("R1", "mtLSU", "fungi", "reads")]


def test_place():
    lines = ["R1_0\td:SSU(1.00),p:fungi(0.95)\t+", "R1_1\td:SSU(0.90),p:other(0.55)\t-", "R1_2\td:CYTB(0.30),p:other(0.30)\t+", "R1_3\t\t"]
    assert open_reads.place(["R1_0\td:CYP51_/_ERG11(1.00),p:fungi(1.00)\t+"]) == {"R1": {"CYP51 / ERG11:fungi": 1}}
    assert open_reads.place(lines) == {"R1": {"SSU:fungi": 1, "SSU:?": 1}}


def test_read_calls(tmp_path):
    f = tmp_path / "calls.csv"
    f.write_text('run,status,spots,median_len,fungal_its,hits\nR1,ok,50,250,0.1,"{""SSU:fungi"": 0.9}"\nR2,no reads,0,,,\n')
    c = find.read_calls(f)
    assert c["R1"]["hits"] == {"SSU:fungi": .9} and c["R1"]["ok"] and not c["R2"]["ok"]
    assert json.dumps(c["R2"]["hits"]) == "{}" and find.read_calls(tmp_path / "none.csv") == {}


def test_pooled_genes_are_kept_when_the_first_reads_show_one():
    g = {("S", "RPB2+TEF1+MCM7@0*"): [("R1", ["RPB2", "TEF1", "MCM7"], True)]}
    rows, _ = find.decide(g, {"R1": call(its=1, ITS_fungi=1)})
    assert {(r[1], r[3]) for r in rows} == {("RPB2", "labels"), ("TEF1", "labels"), ("MCM7", "labels")}
    assert find.decide({("S", "TEF1@study*"): [("R1", ["TEF1"], True)]}, {"R1": call(its=1, ITS_fungi=1)})[0] == []


def test_its_amplicons_are_not_lsu():
    calls = {"R1": call(its=.7, ITS_fungi=.4, LSU_fungi=.2)}
    assert find.decide({("S", "@none"): [("R1", [], True)]}, calls)[0] == []
    assert find.decide({("S", "LSU@0*"): [("R1", ["LSU"], True)]}, calls)[0] == [("R1", "LSU", "fungi", "reads")]


def test_large_groups_open_more():
    g = {("S", "@none"): [(f"R{i}", [], False) for i in range(6000)]}
    assert len(find.decide(g, {})[1]) == 1
    assert len(find.decide(g, {"R1": call(SSU_fungi=.9)})[1]) == 29
    assert len(find.decide(g, {"R1": call(**{"16S_other": .9})})[1]) == 0


def test_a_tie_in_a_group_does_not_depend_on_order():
    pairs = [("SSU", "fungi"), ("SSU", "other"), ("LSU", "fungi"), ("LSU", "fungi"), ("LSU", "other")]
    for p in (pairs, pairs[::-1]):
        assert find.Votes(p).kind("SSU") == "mixed"
        assert find.Votes(p).kind("LSU") == "fungi"


def test_details_makes_the_tables_of_the_its_catalog():
    """details.py stands in for build.load, so a table that is new there is needed here too."""
    here = Path(__file__).resolve().parent.parent
    made = [re.search(r"\ndef load\(.*?\n\n\n", (here / p).read_text(), re.S).group() for p in ("../catalog/build.py", "details.py")]
    named = [set(re.findall(r"create or replace table (\w+)", text)) for text in made]
    loops = {"ena_run", "ena_study"}  # made in a loop there
    assert named[0] - named[1] - loops - {"its_study"} == set()
