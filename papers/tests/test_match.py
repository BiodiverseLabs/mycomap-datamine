import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[1]))
import match as m  # noqa: E402
import search  # noqa: E402


def test_ranges_and_sentences():
    text = "Reads were deposited in the SRA under accession numbers SRR1000010-SRR1000090. Older data are in PRJNA5."
    found, named, deposited = m.mentions([("Data availability", text)], {"SRR1000050"})
    assert len(found) == 1 and "SRR1000010" in found[0][1]
    assert m.mentions([("Methods", text)], {"SRR1000091"})[0] == []


def test_neighbor_projects():
    assert m.beside("PRJNA700010", {"PRJNA700012", "PRJNA700400"}) == "PRJNA700012"
    assert m.beside("PRJNA700010", {"PRJNA700400", "PRJEB700012", "PRJNA700010"}) is None


def test_reused_projects_are_not_deposited():
    s = "Data were downloaded from the SRA under accession number PRJNA123456."
    assert m.mentions([("Data availability", s)], set())[2] == set()


def test_titles():
    assert search.plain_title("Bulk soil microbial communities from Hopland, California, USA - 7_Bulk_cDNA targeted loci environmental") == \
        "Bulk soil microbial communities from Hopland, California, USA"
    assert search.QUOTED_TITLE.findall('This is the dataset of the paper "Ride the dust: Linking dust dispersal and microbes"') == [
        "Ride the dust: Linking dust dispersal and microbes"]


def test_sisters():
    import pandas as pd
    st = pd.DataFrame(dict(abstract=["x" * 160, "x" * 160, "short", None]), index=["A", "B", "C", "D"])
    got = {(a, b) for a, b, _ in m.sisters(st, {"C": {1, 2, 3, 4}, "D": {2, 3, 4}, "A": {4, 9}})}
    assert got == {("A", "B"), ("B", "A"), ("C", "D"), ("D", "C")}


def test_empty_neighbor_is_not_a_match():
    from types import SimpleNamespace
    row = dict(found_by="similar words", title_same=False, years_after_release=1.0, is_mention_checked=True, sentence="", section="", similarity=0.3,
               projects_named=0, study_title="a", paper_title="b", quote_same=False, first_to_name=False, closest=False, lead=0.0, closest_here=False, lead_here=0.0,
               deposited_elsewhere=False)
    assert m.judge(SimpleNamespace(neighbor=float("nan"), **row))[0] == "unclear"
    assert m.judge(SimpleNamespace(neighbor="PRJNA5", **row))[:2] == ("made the data", "medium")


def test_institution():
    assert search.institution("PENN STATE") == "Pennsylvania State University"
    assert search.institution("JGI") is None and search.institution(float("nan")) is None and search.institution("OSU") is None


def test_reviewed_links_are_unique():
    import pandas as pd
    r = pd.read_csv(m.HERE / "reviewed.csv")
    assert not r.duplicated(["study", "paper_key"]).any() and r.notna().all().all()
    assert set(r.relation) == {"made the data", "probably made the data", "not its paper"}
