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
