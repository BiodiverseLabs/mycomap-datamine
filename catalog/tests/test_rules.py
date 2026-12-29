import sys
from pathlib import Path

import duckdb
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import rules  # noqa: E402

con = duckdb.connect()
rules.register(con)


def ask(rule, text):
    return con.execute(f"select {rule}(?)", [text]).fetchone()[0]


@pytest.mark.parametrize("text,expected", [
    ("ITS amplicon sequencing of soil", True),
    ("Fungal communities and its response to fire", False),
    ("The forest and its 3 soils", False),
    ("soil_its_3", True),
    ("BSPB6_ITS", True),
    ("Lib10_ITS_Soil", True),
    ("primers fITS7 and ITS4", True),
    ("ITS1f(CTTGGTCATTTAGAGGAAGTAA)", True),
    ("internal transcribed spacer", True),
    ("x | its | y", True),
    ("G1NL4H3_its | next", True),
    ("511R3_Its | next", True),
    ("habits of ants", False),
    ("KITS", False),
    ("16S rRNA of soil", False),
])
def test_its(text, expected):
    assert ask("is_its", text) is expected


@pytest.mark.parametrize("text,expected", [
    ("16S rRNA", True), ("16s_V4", True), ("V3-V4", True), ("515F-806R", True),
    ("18S AMF", True), ("ITS2", False), ("site 216 south", False), ("LSU", True),
])
def test_other_marker(text, expected):
    assert ask("is_other_marker", text) is expected


@pytest.mark.parametrize("text,expected", [
    ("ITS1F/ITS2", "ITS1"),
    ("ITS1f(CTTGGTCATTTAGAGGAAGTAA)-ITS2(GCTGCGTTCTTCATCGATGC)", "ITS1"),
    ("ITS3 and ITS4", "ITS2"),
    ("fITS7/ITS4", "ITS2"),
    ("ITS2 of fungi", "ITS2"),
    ("fungal ITS1", "ITS1"),
    ("ITS1F-ITS4", "ITS1-5.8S-ITS2"),
    ("ITS1 and ITS2", "unclear"),
    ("ITS", "not stated"),
    ("16S", None),
])
def test_region(text, expected):
    assert ask("its_region", text) == expected


@pytest.mark.parametrize("text,expected", [
    ("soil fungi", True), ("yeast display library", False), ("wine yeasts", True), ("gut mycobiome", True),
])
def test_fungal(text, expected):
    assert ask("is_fungal", text) is expected


@pytest.mark.parametrize("text,expected", [("SOMEONE@EXAMPLE.COM", None), ("UC Berkeley", "UC Berkeley"), ("Lab @ Field Station", "Lab @ Field Station")])
def test_no_email_as_center(text, expected):
    assert ask("not_email", text) == expected


@pytest.mark.parametrize("text,expected", [
    ("Contact: A. Person (a.person@uni.example.org), soil", "Contact: A. Person ([email address removed]), soil"),
    ("write to x@example.com.", "write to [email address removed]."), ("sampled @ 10 cm", "sampled @ 10 cm"), (None, None),
])
def test_emails_are_hidden(text, expected):
    assert ask("hide_emails", text) == expected


def test_a_run_that_says_fungi_is_taken_whatever_it_is_filed_as(tmp_path):
    con = duckdb.connect()
    rules.register(con)
    con.execute("create table t (acc varchar, organism varchar, library_name varchar, sample_name varchar, mbases bigint)")
    con.executemany("insert into t values (?, ?, ?, ?, ?)", [
        ("names fungi", "Fungi", "659", "25_S18", 260),
        ("uncultured", "uncultured fungus", None, None, 5),
        ("sample named for fungi", "aquatic metagenome", "ARR41", "APEX-5-control-Fungi", 100),
        ("found by opening it", "metagenome", "Veraison.8", "Veraison", 100),
        ("a genome", "Aspergillus niger", "fungi 1", "x", 900),
        ("too large for amplicons", "Fungi", "a", "b", 5000),
        ("says nothing", "soil metagenome", "F75-1", "F75-1", 40)])
    (tmp_path / "found.csv").write_text("run,study,found_by\nfound by opening it,S,x\n")
    taken = con.execute(f"select acc from t where {rules.SAYS_FUNGI} or acc in {rules.found_runs(tmp_path / 'found.csv')}").fetchall()
    assert {a for a, in taken} == {"names fungi", "uncultured", "sample named for fungi", "found by opening it"}


def test_found_runs_are_listed_once():
    runs = [r for r, in duckdb.connect().execute(f"from {rules.found_runs()}").fetchall()]
    assert len(runs) == len(set(runs)) and all(r[1:3] == "RR" for r in runs)
