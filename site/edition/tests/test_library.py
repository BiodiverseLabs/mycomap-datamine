import http.server
import json
import os
import sqlite3
import subprocess
import sys
import threading

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import library  # noqa: E402

DOIS = [f"10.1/{n:04}" for n in range(620)]


@pytest.fixture
def edition(tmp_path):
    """Two studies that share a paper, one without papers, and a paper without a DOI."""
    folder = tmp_path / "2026-12-22"
    folder.mkdir()
    with sqlite3.connect(folder / "datamine.sqlite") as db:
        db.execute("create table study (id text primary key, facts text)")
        for study, dois in (("SRP1", DOIS[:400]), ("SRP2", [*DOIS[399:], None]), ("SRP3", [])):
            db.execute("insert into study values (?, ?)", (study, json.dumps({"id": study, "papers": [{"doi": d} for d in dois]})))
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


def works(path):
    return json.loads(path.read_text())["works"]


def test_every_paper_is_asked_about_once_and_no_request_is_larger_than_library_takes(edition, lookup, tmp_path):
    lookup.holds = {DOIS[0]: 7, DOIS[619]: 9}
    assert library.update(edition, tmp_path / "works.json", lookup.url) == (620, 2)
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
    assert sorted(p.name for p in tmp_path.iterdir()) == ["2026-12-22", "current", "works.json"], "nothing is left behind"
    lookup.holds = {d: 1 for d in DOIS[:50]}
    library.update(edition, answers, lookup.url)
    assert len(works(answers)) == 50


def test_the_server_can_run_it_isolated_and_the_site_can_read_the_answers(edition, lookup, tmp_path):
    lookup.holds = {DOIS[3]: 7}
    run = subprocess.run([sys.executable, "-I", f"{HERE}/../library.py", edition, tmp_path / "works.json", lookup.url], capture_output=True, text=True)
    assert run.stdout == "asked about 620 papers, Library holds 1\n", run.stderr
    assert os.stat(tmp_path / "works.json").st_mode & 0o777 == 0o644
