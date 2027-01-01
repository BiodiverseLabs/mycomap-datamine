import gzip
import http.server
import json
import os
import socket
import sqlite3
import subprocess
import sys
import threading
import time

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import library  # noqa: E402

DOIS = [f"10.1/{n:04}" for n in range(620)]


@pytest.fixture
def edition(tmp_path):
    """Two studies that share a paper, one without papers, and a paper without a DOI. SRP2's papers only probably made its data."""
    folder = tmp_path / "2026-12-22"
    (folder / "pages").mkdir(parents=True)
    catalog = [{"id": s, "title": f"Study {s}", "samples": n, "places": ["Ohio"], "released": 2020, "sampled": ["Soil and sediment"], "reads": 5} for s, n in (("SRP1", 3), ("SRP2", 9), ("SRP3", 1))]
    (folder / "pages" / "studies.json").write_text(json.dumps(catalog))
    with sqlite3.connect(folder / "datamine.sqlite") as db:
        db.execute("create table study (id text primary key, facts text)")
        for study, dois in (("SRP1", DOIS[:400]), ("SRP2", [*DOIS[399:], None]), ("SRP3", [])):
            db.execute("insert into study values (?, ?)", (study, json.dumps({"id": study, "papers": [{"doi": d, "confirmed": study == "SRP1"} for d in dois]})))
    (tmp_path / "current").symlink_to(folder)
    return tmp_path / "current"


@pytest.fixture
def lookup():
    """Library's lookup on this machine. `holds` is what it has; None makes it fail."""
    class Handler(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            ids = json.loads(self.rfile.read(int(self.headers["Content-Length"])))["ids"]
            server.asked.append(ids)
            works = server.holds and {i: server.holds[i] for i in ids if i in server.holds}
            self.send_response(500 if works is None else 200)
            self.end_headers()
            self.wfile.write(json.dumps({"works": works}).encode())

        def log_message(self, *_):
            pass

    server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
    server.asked, server.url = [], f"http://127.0.0.1:{server.server_port}/"
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server
    server.shutdown()


def with_genbank(edition, records, sets=()):
    """GenBank's records and sets, each a DOI and a PubMed number, in the files of site/edition/from_genbank.py."""
    (edition / "downloads").mkdir(exist_ok=True)
    with gzip.open(edition / "downloads" / "genbank-records.tsv.gz", "wt", encoding="utf-8", newline="\n") as f:
        f.write("accession\tpubmed\tdoi\tflags\n")
        f.writelines(f"AA{n}\t{pubmed or ''}\t{doi or ''}\t\n" for n, (doi, pubmed) in enumerate(records))
    with sqlite3.connect(edition / "genbank-sets.sqlite") as db:
        db.execute("drop table if exists record")
        db.execute("create table record (number integer primary key, id text unique, facts text)")
        for n, (doi, pubmed) in enumerate(sets):
            db.execute("insert into record values (?, ?, ?)", (n, f"KA{n}", json.dumps({"paper": {"doi": doi, "pubmed": pubmed}} if doi or pubmed else {})))


def works(path):
    return json.loads(path.read_text())["works"]


def test_every_paper_is_asked_about_once_and_no_request_is_larger_than_library_takes(edition, lookup, tmp_path):
    lookup.holds = {DOIS[0]: 7, DOIS[619]: 9}
    assert library.update(edition, tmp_path / "works.json", lookup.url) == [(620, 2), (0, 0)]
    assert works(tmp_path / "works.json") == lookup.holds
    assert [i for ids in lookup.asked for i in ids] == DOIS
    assert max(len(ids) for ids in lookup.asked) <= 500


def test_the_last_answers_stay_when_library_fails_or_loses_most_papers(edition, lookup, tmp_path):
    answers = tmp_path / "works.json"
    lookup.holds = {d: 1 for d in DOIS[:100]}
    library.update(edition, answers, lookup.url)
    before = answers.read_text()
    lookup.holds = None
    with pytest.raises(OSError):
        library.update(edition, answers, lookup.url)
    lookup.holds = {d: 1 for d in DOIS[:49]}
    with pytest.raises(SystemExit, match="down from 100"):
        library.update(edition, answers, lookup.url)
    lookup.holds = {d: "<b>" for d in DOIS[:100]}
    with pytest.raises(ValueError):
        library.update(edition, answers, lookup.url)
    assert answers.read_text() == before
    assert sorted(p.name for p in tmp_path.iterdir()) == ["2026-12-22", "current", "library-studies.json", "works.json"], "nothing is left behind"
    lookup.holds = {d: 1 for d in DOIS[:50]}
    library.update(edition, answers, lookup.url)
    assert len(works(answers)) == 50


def test_the_server_can_run_it_isolated_and_the_site_can_read_the_answers(edition, lookup, tmp_path):
    lookup.holds = {DOIS[3]: 7}
    run = subprocess.run([sys.executable, "-I", f"{HERE}/../library.py", edition, tmp_path / "works.json", lookup.url], capture_output=True, text=True)
    assert run.stdout == "asking about 620 DOIs and PubMed numbers\nthe studies: asked about 620 papers, Library holds 1\nGenBank: asked about 0 papers, Library holds 0\n", run.stderr
    assert os.stat(tmp_path / "works.json").st_mode & 0o777 == 0o644
    assert os.stat(tmp_path / "library-studies.json").st_mode & 0o777 == 0o644


def test_papers_of_genbank_are_asked_about_too_by_doi_and_by_pubmed_number(edition, lookup, tmp_path):
    long = "10.1/" + "x" * 300
    with_genbank(edition, [("10.5/a", "11"), ("10.5/a", "11"), (None, "12"), (None, None), ("in press", "n/a"), (long, None), (DOIS[0], None)], [("10.5/set", None), (None, 13), (None, None)])
    lookup.holds = {DOIS[0]: 7, "10.5/a": 8, "pmid:12": 9, "pmid:13": 10}
    assert library.update(edition, tmp_path / "works.json", lookup.url) == [(620, 1), (5, 3)]
    assert sorted(i for ids in lookup.asked for i in ids) == sorted([*DOIS, "10.5/a", "10.5/set", "pmid:11", "pmid:12", "pmid:13"])
    assert works(tmp_path / "works.json") == lookup.holds


def test_losing_most_papers_of_the_studies_is_noticed_among_the_many_of_genbank(edition, lookup, tmp_path):
    answers = tmp_path / "works.json"
    lookup.holds = {d: 1 for d in DOIS[:100]}
    library.update(edition, answers, lookup.url)
    with_genbank(edition, [(None, str(n)) for n in range(1, 2001)])
    many = {f"pmid:{n}": n for n in range(1, 2001)}
    lookup.holds = {**lookup.holds, **many}
    library.update(edition, answers, lookup.url)
    before = answers.read_text(), (tmp_path / "library-studies.json").read_text()
    lookup.holds = many
    with pytest.raises(SystemExit, match="0 of these papers of the studies, down from 100"):
        library.update(edition, answers, lookup.url)
    lookup.holds = {d: 1 for d in DOIS[:100]}
    with pytest.raises(SystemExit, match="0 of these papers of GenBank, down from 2,000"):
        library.update(edition, answers, lookup.url)
    assert (answers.read_text(), (tmp_path / "library-studies.json").read_text()) == before


def test_library_can_read_which_studies_a_paper_is_confirmed_for(edition, lookup, tmp_path):
    # Two DOIs of one work, as a preprint and its paper, list a study once. DOIS[399] is SRP1's, and SRP2's only probably.
    lookup.holds = {DOIS[0]: 7, DOIS[1]: 7, DOIS[399]: 8, DOIS[500]: 9}
    library.update(edition, tmp_path / "works.json", lookup.url)
    said = json.loads((tmp_path / "library-studies.json").read_text())
    study = {"id": "SRP1", "title": "Study SRP1", "samples": 3, "places": ["Ohio"], "released": 2020, "sampled": ["Soil and sediment"]}
    assert said["works"] == {"7": [study], "8": [study]}
    assert said["asked"] == json.loads((tmp_path / "works.json").read_text())["asked"]


def test_the_studies_of_one_paper_are_listed_with_the_largest_first(edition, lookup, tmp_path):
    with sqlite3.connect(edition / "datamine.sqlite") as db:
        db.execute("update study set facts = replace(facts, 'false', 'true')")
    lookup.holds = {DOIS[399]: 8}
    library.update(edition, tmp_path / "works.json", lookup.url)
    assert [s["id"] for s in json.loads((tmp_path / "library-studies.json").read_text())["works"]["8"]] == ["SRP2", "SRP1"]


def test_an_address_that_does_not_answer_is_given_up_soon(lookup, monkeypatch):
    """The first address takes no more connections, as Library's IPv6 address did, and the second is the lookup."""
    lookup.holds, real = {DOIS[0]: 7}, socket.getaddrinfo
    with socket.socket() as silent:
        silent.bind(("127.0.0.1", 0))
        silent.listen(0)
        waiting = [socket.socket() for _ in range(4)]
        try:
            for s in waiting:
                s.setblocking(False)
                s.connect_ex(silent.getsockname())
            monkeypatch.setattr(library, "SECONDS_TO_CONNECT", 0.5)
            monkeypatch.setattr(socket, "getaddrinfo", lambda host, port, *a, **k: real("127.0.0.1", silent.getsockname()[1], *a, **k) + real(host, port, *a, **k))
            began = time.monotonic()
            assert library.ask(DOIS[:2], lookup.url) == {DOIS[0]: 7}
            assert 0.4 < time.monotonic() - began < 10
        finally:
            for s in waiting:
                s.close()
