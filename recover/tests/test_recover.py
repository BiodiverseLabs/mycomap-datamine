import json
import sys
import xml.etree.ElementTree as ET
from pathlib import Path
from types import SimpleNamespace as Row

import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import gaps
import globalfungi
import letters
import propose
import read_papers
import records
import whereabouts

import importlib.util
spec = importlib.util.spec_from_file_location("recover_update", Path(__file__).resolve().parents[1] / "update.py")
update = importlib.util.module_from_spec(spec)
spec.loader.exec_module(update)


def box(x, y, size=5):
    return {"type": "Polygon", "coordinates": [[[x, y], [x + size, y], [x + size, y + size], [x, y + size], [x, y]]]}


@pytest.fixture(scope="module")
def reader(tmp_path_factory):
    raw = tmp_path_factory.mktemp("raw")
    (raw / "geo").mkdir()
    lands = [("China", "Asia", 100, 25), ("India", "Asia", 75, 20), ("Germany", "Europe", 8, 48), ("Japan", "Asia", 135, 35)]
    (raw / "geo/admin0.geojson").write_text(json.dumps({"features": [
        {"geometry": box(x, y), "properties": {"ADMIN": n, "CONTINENT": c}} for n, c, x, y in lands]}))
    states = [("Yunnan", "China", 100, 25), ("Nagaland", "India", 75, 20)]
    (raw / "geo/admin1.geojson").write_text(json.dumps({"features": [
        {"geometry": box(x, y, 2), "properties": {"name": n, "name_en": n, "admin": c, "adm0_a3": c[:3].upper(), "postal": None}} for n, c, x, y in states]}))
    return whereabouts.Reader(raw)


def test_place_in_study_text(reader):
    assert reader.record("fungal diversity of a fermented rice beer of Nagaland") == ("India", "Nagaland")
    assert reader.record("soil from Germany and Japan") == (None, None)
    assert reader.record("effect of nitrogen on soil fungi") == (None, None)


def test_place_in_paper(reader):
    got = reader.paper([("Introduction", "Rice is grown in India and was collected in Japan."),
                        ("Materials and methods > Study site", "Soil was collected at a farm in Yunnan (26.5°N, 101.2°E) in June 2019."),
                        ("Materials and methods > PCR", "PCR was performed in a mix from Takara, Japan.")])
    assert got[0] == "China" and got[1] == 1 and got[5][0][:2] == (26.5, 101.2)
    assert reader.paper([("Methods", "Reads were trimmed.")]) is None


def test_companies_are_not_places(reader):
    assert reader.paper([("Methods", "DNA was obtained from soil in tubes (Qiagen, Hilden, Germany).")]) is None


def test_reason():
    assert [records.reason(x) for x in (None, "missing", "not applicable", "missing: data agreement established pre-2023", "restricted access", "Turkiye: Kayseri")] == \
        ["field absent", "left blank", "said not to apply", "not passed on", "withheld", "place given"]


PACKAGE = """<EXPERIMENT_PACKAGE><Organization><Name>NGDC</Name></Organization><SUBMISSION><IDENTIFIERS><SUBMITTER_ID namespace="NGDC">CRA1</SUBMITTER_ID>
<SUBMITTER_ID namespace="Wuhan Botanical Garden">DRA1</SUBMITTER_ID></IDENTIFIERS></SUBMISSION><STUDY accession="DRP1"><STUDY_LINKS><STUDY_LINK><URL_LINK>
<URL>https://ngdc.cncb.ac.cn/bioproject/browse/PRJCA1</URL></URL_LINK></STUDY_LINK></STUDY_LINKS></STUDY><SAMPLE><TITLE>a</TITLE><SAMPLE_ATTRIBUTES>
<SAMPLE_ATTRIBUTE><TAG>geo_loc_name</TAG><VALUE>missing: data agreement established pre-2023</VALUE></SAMPLE_ATTRIBUTE></SAMPLE_ATTRIBUTES></SAMPLE></EXPERIMENT_PACKAGE>"""


def test_copy_of_another_archive():
    row, contact = records.read(ET.fromstring(PACKAGE))
    assert row["original_record"].endswith("PRJCA1") and row["institution"] == "Wuhan Botanical Garden" and contact is None


def test_original_project_page():
    page = """<tr><th>提交者</th><td>Wei \n Li&nbsp;(Wei.Li@example.cn)</td></tr><tr><th>提交单位</th> <td>Wuhan Botanical Garden</td></tr>"""
    assert records.original(page) == ("Wei Li", "wei.li@example.cn", "Wuhan Botanical Garden")
    assert records.original("Verifying your browser") == (None, None, None)


def test_authors():
    xml = """<article><article-meta><contrib-group><contrib corresp="yes"><name><surname>Li</surname><given-names>Wei</given-names></name>
    <xref ref-type="corresp" rid="c1"/></contrib><contrib><name><surname>No</surname></name></contrib></contrib-group>
    <author-notes><corresp id="c1">Mail: <email>Wei.Li@example.org</email></corresp></author-notes></article-meta></article>"""
    assert read_papers.authors(ET.fromstring(xml)) == [("Wei Li", "wei.li@example.org")]


STUDY = Row(study="SRP1", title="soil fungi", abstract=None)


def paper(country, share=1.0, coordinates=None):
    return Row(country=country, share=share, coordinates=coordinates, words=country, doi="10.1/x")


def test_decide(reader):
    d = lambda record={}, papers=(), answer=None, study=STUDY: propose.decide(study, record, list(papers), answer, reader)
    assert d()["status"] == "open"
    assert d(papers=[paper("China", coordinates="26.5, 101.2")])["lat"] == 26.5
    assert d(papers=[paper("China", coordinates="26.5, 101.2; 29.0, 104.0")])["lat"] is None  # several places: no one point for the study
    assert d(papers=[paper("China", 0.6)])["status"] == "check"
    assert d(papers=[paper("China"), paper("India")])["status"] == "check"
    assert d(study=Row(study="SRP1", title="soil of Nagaland", abstract=None), papers=[paper("China")])["status"] == "check"
    assert d({"institution_country": "China"})["status"] == "likely"
    assert d({"institution_country": "Germany"})["status"] == "hint"
    assert d(papers=[paper("China")], answer=Row(country="India", lat=21.0, lon=76.0))["country"] == "India"


def test_globalfungi_place(reader):
    s = pd.DataFrame(dict(study=["A", "A", "B"], country=["China"] * 3, latitude=[26.5] * 3, longitude=[101.2] * 3, doi=["10.1/x"] * 3, fills_country=[True] * 3))
    gf = propose.from_globalfungi(s, {"A": 3, "B": 100})
    assert list(gf) == ["A"]  # one sample in a hundred says nothing of the study
    got = propose.decide(STUDY, {"institution_country": "Germany"}, [], None, reader, gf["A"])
    assert (got["country"], got["lat"], got["found_in"]) == ("China", 26.5, "GlobalFungi")
    assert propose.decide(STUDY, {}, [paper("India")], None, reader, gf["A"])["status"] == "check"


def test_globalfungi_links():
    runs = pd.DataFrame(dict(run=[f"R{i}" for i in range(8)], study=["A"] * 6 + ["B"] * 2, biosample=[f"X{i}" for i in range(8)], experiment=[f"E{i}" for i in range(8)],
                             sample_name=[f"plot-{i}" for i in range(6)] + ["plot 1", "z"], library_name=[None] * 8, experiment_title=[None] * 8, country=["China"] * 8))
    samples = pd.DataFrame(dict(study_id=[1] * 6, sample_id=list("abcdef"), sample_name_in_study=[f"Plot_{i}ITS" if i == 0 else f"Plot_{i}" for i in range(6)], country=["China"] * 6))
    m = globalfungi.name_matches(runs, samples, set())
    assert set(m[m.study == "A"].sample_id) == set("bcdef") and list(m[m.study == "B"].sample_id) == ["b"]
    p = pd.DataFrame(dict(study_id=[1, 1, 2, 3], study=["A", "B", "C", "D"], n=[5, 1, 9, 9], total=[6, 6, 9, 9], rare=[1, 1, 0, 0], same_country=[1, 1, 1, 0], alike=[0, 0, 0.6, 0.6]))
    assert globalfungi.link(p, {(1, "B")}).where(lambda x: x.notna(), None).tolist() == ["rare sample names", "number in the paper and sample names", "sample names and wording", None]


def test_gaps_count_real_samples():
    runs = pd.DataFrame(dict(run=["1", "2", "3", "4"], study=["A"] * 4, biosample=["b", "b", "c", "d"], status=["ready"] * 4, country=[None, "China", None, None],
                             lat=[None] * 4, collection_date=[None] * 4, host=[None] * 4, organism=["soil metagenome"] * 4))
    units = pd.DataFrame(dict(run=["1", "2", "3", "4"], sample_unit=["b", "b", "c", "d"], repeat_of=[None, None, None, "3"]))
    g = gaps.gaps(runs, units).loc["A"]
    assert (g.samples, g.lack_place, g.lack_date, g.from_people) == (2, 1, 2, False)


def test_choose_contact_prefers_author():
    submitters = pd.DataFrame(dict(study=["A", "B"], name=["S", None], email=["s@x.org", "info@x.org"]))
    authors = pd.DataFrame(dict(study=["A"], name=["P"], email=["p@x.org"]))
    assert letters.choose(["A", "B", "C"], submitters, authors) == {"A": ("P", "p@x.org"), "B": (None, "info@x.org")}


def test_letter_to_people_studies_asks_little():
    g = pd.DataFrame(dict(study=["ERP1"], title=["Skin fungi"], samples_without_place=[3], samples=[3], from_people=[True], asks=[["place"]], original_record=[None]))
    text = letters.message(None, g)
    assert "Dear colleague" in text and "country or city is all we ask" in text and "Webin" in text
    text = letters.message("Wei Li", g.assign(study="DRP1", original_record="https://ngdc.cncb.ac.cn/bioproject/browse/PRJCA1", from_people=False))
    assert "was not copied" in text and "We can show your answer" in text and "DDBJ" not in text


def test_update_choose_and_merge():
    missing = pd.DataFrame(dict(study=["A", "B", "C", "D"], lack_place=[5, 9, 2, 1]))
    known = pd.DataFrame(dict(study=["C", "D", "E"], status=["open", "found", "open"], last_searched=["2026-09-01"] * 3, samples_without_place=[2, 1, 7]))
    assert update.choose(missing, known, "2026-12-29", 90, 10) == (["B", "A"], ["C"])
    assert update.choose(missing, known, "2026-12-29", 90, 2) == (["B", "A"], [])
    fresh = pd.DataFrame(dict(study=["C"], status=["found"], last_searched=["2026-12-29"], samples_without_place=[2]))
    got = update.merge(known, fresh, missing)
    assert list(got.study) == ["C", "D"] and got.status[0] == "found"  # E now has a place in the archive
