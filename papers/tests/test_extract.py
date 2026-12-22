import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parents[1]))
import extract as x  # noqa: E402


@pytest.mark.parametrize("text, lat, lon", [
    ("a site (35°58'24\" N, 79°05'42\" W) in forest", 35.973333, -79.095),
    ("at 42.53° N, 72.19° W", 42.53, -72.19),
    ("located at N 44°15.5' W 71°30.0'", 44.258333, -71.5),
    ("coordinates 38.897, -77.036 near", 38.897, -77.036),
    ("latitude 45.40 N, longitude 93.20 W", 45.40, -93.20),
])
def test_coordinates(text, lat, lon):
    got = x.coordinates_in(text)
    assert [(g[0], g[1]) for g in got] == [(lat, lon)]


@pytest.mark.parametrize("text", ["a mean of 12.35, -14.22 in the model", "heated at 94 °C for 5 min, 55 °C for 30 s"])
def test_not_coordinates(text):
    assert x.coordinates_in(text) == []


def names(text):
    return set(x.primers_in(text))


def test_primer_names():
    assert names("PCR used primers ITS1F and ITS2 for fungi") == {"ITS1F", "ITS2"}
    assert names("amplified with fITS7/ITS4") == {"fITS7", "ITS4"}
    assert names("We amplified the ITS1 and ITS2 regions") == set()
    assert names("PCR of the ITS2 region used 5.8S-Fun and ITS4-Fun") == {"5.8S-Fun", "ITS4-Fun"}
    assert names("The primers ITS1-F_KYO2 and ITS2_KYO2 PCR") == {"ITS1-F_KYO2", "ITS2_KYO2"}


def test_primer_sequences():
    assert names("(5'-CTTGGTCATTTAGAGGAAGTAA-3')") == {"ITS1F"}
    # the longest primer that fits wins, and adapters are allowed
    assert names("ACACTGACGACATGGTTCTACA GCTGCGTTCTTCATCGATGC") == {"ITS2"}
    assert names("16S primer GTGCCAGCMGCCGCGGTAA") == set()


@pytest.mark.parametrize("text, value", [
    ("2014-06-03 00:00:00", "2014-06-03"), ("25/12/2013", "2013-12-25"), ("7/8/2012", "2012"), ("12 June 2011", "2011-06-12"), ("n/a", None)])
def test_day(text, value):
    assert x.day(text) == value


@pytest.mark.parametrize("text, value", [("44.1", 44.1), ("-71.5", -71.5), ("71.5 W", -71.5), ("35°30' N", 35.5), ("plot 3", None)])
def test_number(text, value):
    assert x.number(text) == value


def test_table_joins_only_to_real_names():
    rows = [["Table S1"], ["Sample", "Latitude", "Longitude", "Date collected"]] + [
        [f"HF{i}", "42.5", "-72.2", "2015-07-01"] for i in range(5)]
    got = x.read_table(rows, {f"hf{i}": {f"SAMN{i}"} for i in range(5)})
    assert [g["samples"] for g in got] == [[f"SAMN{i}"] for i in range(5)]
    assert got[0]["lat"] == 42.5 and got[0]["date"] == "2015-07-01"
    # plain numbers match by accident, so they are not joined
    rows = [["Plot", "Latitude", "Longitude"]] + [[str(i), "42.5", "-72.2"] for i in range(5)]
    assert all(not g["samples"] for g in x.read_table(rows, {str(i): {f"SAMN{i}"} for i in range(5)}))


def test_merged_cells():
    import xml.etree.ElementTree as ET
    t = ET.fromstring("<table><tr><td rowspan='2'>A</td><td>1</td></tr><tr><td>2</td></tr></table>")
    assert x.fulltext.grid(t) == [["A", "1"], ["A", "2"]]


def test_amplification_details():
    got = {(f, v) for f, v, _ in x.amplification_in(
        "PCR used Phusion High-Fidelity DNA polymerase for 30 cycles, then Illumina MiSeq (2 × 250 bp)")}
    assert {("pcr_cycles", "30"), ("read_length", "2x250")} < got
    assert any(f == "polymerase" and v.startswith("Phusion") for f, v in got)

