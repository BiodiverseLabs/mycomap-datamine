import io
import json
import os
import sqlite3
import sys
import urllib.error

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import fetch  # noqa: E402

ENTRY = """<GBSeq><GBSeq_length>8</GBSeq_length><GBSeq_update-date>02-JUN-2026</GBSeq_update-date><GBSeq_create-date>10-JUN-2025</GBSeq_create-date>
<GBSeq_definition>{title}</GBSeq_definition><GBSeq_accession-version>{version}</GBSeq_accession-version><GBSeq_organism>Russula sp.</GBSeq_organism>
<GBSeq_taxonomy>Eukaryota; Fungi</GBSeq_taxonomy><GBSeq_references>
<GBReference><GBReference_authors><GBAuthor>Roy,B.A.</GBAuthor></GBReference_authors><GBReference_title>Fungi of a forest</GBReference_title>
<GBReference_journal>Mycologia 1 (1), 1-2 (2025)</GBReference_journal><GBReference_xref><GBXref><GBXref_dbname>doi</GBXref_dbname><GBXref_id>10.1/x</GBXref_id></GBXref></GBReference_xref>
<GBReference_pubmed>123</GBReference_pubmed></GBReference>
<GBReference><GBReference_title>Direct Submission</GBReference_title><GBReference_journal>Submitted (01-JAN-2025) A Lab</GBReference_journal></GBReference></GBSeq_references>
<GBSeq_feature-table><GBFeature><GBFeature_key>source</GBFeature_key><GBFeature_quals>
<GBQualifier><GBQualifier_name>organism</GBQualifier_name><GBQualifier_value>Russula sp.</GBQualifier_value></GBQualifier>
<GBQualifier><GBQualifier_name>specimen_voucher</GBQualifier_name><GBQualifier_value>iNat 12345678</GBQualifier_value></GBQualifier>
<GBQualifier><GBQualifier_name>environmental_sample</GBQualifier_name></GBQualifier>
<GBQualifier><GBQualifier_name>db_xref</GBQualifier_name><GBQualifier_value>taxon:5</GBQualifier_value></GBQualifier></GBFeature_quals></GBFeature></GBSeq_feature-table>
<GBSeq_sequence>acgtacgt</GBSeq_sequence></GBSeq>"""


class Archive:
    """Stands in for NCBI: {version: title}, and the versions changed lately."""

    def __init__(self, monkeypatch):
        self.holds, self.changed, self.fetched, self.broken = {}, set(), [], 0
        monkeypatch.setattr(fetch.genbank, "find", lambda term: (len(self.of(term)), {"term": term}))
        monkeypatch.setattr(fetch, "ask", self.ask)
        monkeypatch.setattr(fetch.time, "sleep", lambda _: None)

    def of(self, term):
        return sorted(self.changed if "mdat" in term else self.holds)

    def ask(self, what, **said):
        if said["rettype"] == "acc":
            some = self.of(said["term"])[said["retstart"]:said["retstart"] + said["retmax"]]
            return "".join(f"{x}\n" for x in some)
        if self.broken:
            self.broken -= 1
            return "<GBSet><GBSeq>"
        ids = said["id"].split(",")
        self.fetched += ids
        return "<GBSet>" + "".join(ENTRY.format(version=v, title=self.holds[v]) for v in ids if v in self.holds) + "</GBSet>"


@pytest.fixture
def archive(monkeypatch):
    return Archive(monkeypatch)


def rows(path, what="version, title"):
    return sqlite3.connect(path).execute(f"select {what} from record order by 1").fetchall()


def test_a_record_keeps_what_it_says(archive, tmp_path):
    archive.holds, archive.broken = {"AB1.1": "one"}, 1
    fetch.update(path := str(tmp_path / "r.sqlite"))
    (version, taxid, created, updated, source, paper, submitter, bases), = rows(path, "version, taxid, created, updated, source, paper, submitter, sequence")
    assert (version, taxid, created, updated, bases) == ("AB1.1", 5, "2025-06-10", "2026-06-02", "ACGTACGT")
    assert json.loads(source) == {"specimen_voucher": ["iNat 12345678"], "environmental_sample": [""], "db_xref": ["taxon:5"]}
    assert json.loads(paper) == {"title": "Fungi of a forest", "journal": "Mycologia 1 (1), 1-2 (2025)", "authors": ["Roy,B.A."], "pubmed": "123", "doi": "10.1/x"}
    assert submitter.startswith("Submitted")


def test_later_runs_fetch_only_what_is_new_or_changed(archive, tmp_path):
    archive.holds = {f"AB{i}.1": "old" for i in range(100)}
    fetch.update(path := str(tmp_path / "r.sqlite"))
    archive.fetched.clear()
    del archive.holds["AB1.1"], archive.holds["AB2.1"]  # one withdrawn, one with a new version
    archive.holds |= {"AB2.2": "new version", "AB100.1": "new", "AB3.1": "renamed"}
    archive.changed = {"AB3.1", "AB100.1"}
    fetch.update(path)
    assert sorted(archive.fetched) == ["AB100.1", "AB2.2", "AB3.1"]
    now = dict(rows(path))
    assert len(now) == 100 and "AB1.1" not in now and "AB2.1" not in now
    assert (now["AB2.2"], now["AB3.1"], now["AB4.1"]) == ("new version", "renamed", "old")
    assert sqlite3.connect(path).execute("select accession, version from gone").fetchall() == [("AB1", "AB1.1")]
    archive.holds["AB1.1"], archive.changed = "back", set()
    fetch.update(path)
    assert sqlite3.connect(path).execute("select count(*) from gone").fetchone() == (0,)


def test_a_list_that_lost_much_is_not_believed(archive, tmp_path):
    archive.holds = {f"AB{i}.1": "old" for i in range(100)}
    fetch.update(path := str(tmp_path / "r.sqlite"))
    archive.holds = {f"AB{i}.1": "old" for i in range(90)}
    with pytest.raises(SystemExit):
        fetch.update(path)
    assert len(rows(path)) == 100


def test_a_copy_is_never_mixed_with_other_records(archive, tmp_path):
    archive.holds = {"AB1.1": "one"}
    fetch.update(path := str(tmp_path / "r.sqlite"))
    before = rows(path)
    with pytest.raises(SystemExit, match="other records"):
        fetch.update(path, fetch.GENES)
    assert rows(path) == before


def test_a_stop_in_the_middle_goes_on(archive, tmp_path):
    archive.holds = {f"AB{i}.1": "old" for i in range(10)}
    con = sqlite3.connect(path := str(tmp_path / "r.sqlite"))
    con.executescript(fetch.TABLES)
    con.executemany(f"insert into record values ({', '.join('?' * len(fetch.COLUMNS))})", fetch.fetch([f"AB{i}.1" for i in range(4)])[0])
    con.commit()
    archive.fetched.clear()
    fetch.update(path)
    assert len(archive.fetched) == 6 and len(rows(path)) == 10


def test_when_asked_too_often_ncbi_says_how_long_to_wait(monkeypatch):
    answers, slept = [("429", "2"), ("429", "2"), ("500", None), None], []

    def urlopen(address, said, timeout):
        a = answers.pop(0)
        if a:
            raise urllib.error.HTTPError(address, int(a[0]), "", {"Retry-After": a[1]} if a[1] else {}, None)
        return io.BytesIO(b"good")
    monkeypatch.setattr(fetch.urllib.request, "urlopen", urlopen)
    monkeypatch.setattr(fetch.time, "sleep", lambda s: slept.append(s))
    monkeypatch.setattr(fetch.random, "random", lambda: 0)
    monkeypatch.setattr(fetch.genbank, "GAP", 0)
    assert fetch.ask("efetch.fcgi", db="nuccore") == "good"
    assert [s for s in slept if s] == [2, 2, fetch.WAITS[0]]


def test_a_later_look_at_the_sets_fetches_only_what_changed(tmp_path, monkeypatch):
    import fetch_sets

    def listed(**versions):
        return {n: {"version": f"{n}.{v}", "sequences": 2, "ranges": [["KAAA01000001", "KAAA01000002"]]} for n, v in versions.items()}
    fetched = []
    monkeypatch.setattr(fetch_sets, "some", lambda ids: fetched.append(ids) or {i: "ACGT" for i in ids})
    monkeypatch.setattr(fetch_sets, "sets", lambda pool: listed(A=1, B=1, C=1))
    fetch_sets.main(str(tmp_path))
    assert len(fetched) == 3
    monkeypatch.setattr(fetch_sets, "sets", lambda pool: listed(A=1, B=2, D=1))
    fetch_sets.main(str(tmp_path))
    assert len(fetched) == 3, "a stopped run goes on with the list it has"
    fetch_sets.main(str(tmp_path), again=True)
    assert len(fetched) == 5 and sorted(p.name for p in tmp_path.glob("*.tsv.gz")) == ["A.tsv.gz", "B.tsv.gz", "D.tsv.gz"]
    monkeypatch.setattr(fetch_sets, "sets", lambda pool: listed(A=1))
    with pytest.raises(SystemExit, match="Nothing was changed"):
        fetch_sets.main(str(tmp_path), again=True)
