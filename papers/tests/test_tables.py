import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[1]))
import tables as t  # noqa: E402


def test_dates_agree_as_far_as_both_go():
    assert t.same_date("2014-07", "2014-07-19") and t.same_date("2014", "2014-07-19") and t.same_date("2013/2015", "2014-07-19")
    assert t.same_date("2021-07-29", "2021-07-01")  # the archive said only July 2021
    assert t.same_date("2018-05-09", "2018-01-01")
    assert not t.same_date("2018-05-09", "2016-05-09") and not t.same_date("2019-03-19", "2018-03-19")


def test_coordinates():
    assert t.compare("coordinates", (46.7796, -117.0853), {(46.7797, -117.0853)})[0] == "same"
    agrees, note = t.compare("coordinates", (46.7796, -117.0853), {(46.7796, 117.0853)})
    assert agrees == "differs" and "different sign" in note
    assert t.compare("coordinates", (1, 1), set())[0] == "archive empty"


def test_region_from_primers():
    assert t.region(["ITS1F", "ITS2"]) == "ITS1"
    assert t.region(["fITS7", "ITS4"]) == "ITS2"
    assert t.region(["ITS1F", "ITS4"]) == "ITS1-5.8S-ITS2"
    assert t.region(["ITS1F", "fITS7", "ITS4"]) is None


def test_every_paper_gets_a_key():
    nan = float("nan")
    assert t.paper_key("MED:1", "10.1/x", "1") == "10.1/x"
    assert t.paper_key("MED:1", nan, "1") == "pmid:1"
    assert t.paper_key("OA:W12", nan, nan) == "openalex:W12"
    assert t.paper_key("AGR:IND5", None, None) == "europepmc:AGR:IND5"
