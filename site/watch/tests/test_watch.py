"""The code inside watch.yaml, against a small web server and stand-ins for AWS."""
import datetime
import http.server
import json
import pathlib
import sys
import textwrap
import threading
import types

import pytest

TEXT = (pathlib.Path(__file__).parent.parent / "watch.yaml").read_text()
CODE = textwrap.dedent(TEXT.split("ZipFile: |\n")[1].split("\n  # A failed run")[0])
GOOD = {"/healthz": '{"ok": true, "edition": "%s-specimens"}', "/": "<title>MycoMap DataMine</title>",
        "/api/v1/studies?searched=yes&limit=1": '{"studies": [{"id": "SRP1"}]}', "/api/v1/studies/SRP1/sequences?limit=1": '{"sequences": [{"id": "x"}]}'}


def test_fits_in_the_template():
    assert len(CODE) <= 4096


@pytest.fixture
def watch(monkeypatch):
    pages, sent, stored = dict(GOOD), [], {"Value": "{}"}
    pages["/healthz"] %= datetime.datetime.now(datetime.timezone.utc).date()

    class Site(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            page = pages.get(self.path, 404)
            headers = {"cf-mitigated": "challenge"} if page == "challenge" else {}
            self.send_response(403 if headers else page if isinstance(page, int) else 200)
            for header in headers.items():
                self.send_header(*header)
            self.end_headers()
            self.wfile.write(b"" if isinstance(page, int) else page.encode())

        def log_message(self, *_):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Site)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    aws = types.SimpleNamespace(get_parameter=lambda Name: {"Parameter": stored}, put_parameter=lambda Name, Value, Overwrite: stored.update(Value=Value),
                                publish=lambda TopicArn, Subject, Message: sent.append((Subject, Message)))
    monkeypatch.setitem(sys.modules, "boto3", types.SimpleNamespace(client=lambda _: aws))
    for name, value in {"SITE": f"http://127.0.0.1:{server.server_port}", "TOPIC": "t", "STATE": "s", "no_proxy": "*"}.items():
        monkeypatch.setenv(name, value)
    code = {}
    exec(compile(CODE, "index.py", "exec"), code)

    def run(times=1):
        sent.clear()
        for _ in range(times):
            code["handler"]({}, None)
        return [subject for subject, _ in sent]

    yield types.SimpleNamespace(run=run, pages=pages, sent=sent, server=server, stored=stored)
    server.shutdown()


def test_a_working_site_sends_nothing(watch):
    assert watch.run(5) == []


def test_a_restart_sends_nothing(watch):
    watch.pages["/healthz"] = 502
    assert watch.run(2) == []
    watch.pages.update(GOOD, **{"/healthz": '{"ok": true, "edition": "open"}'})
    assert watch.run(1) == []
    watch.pages["/"] = 502  # the count starts over
    assert watch.run(2) == []


def test_an_outage_sends_one_email_and_its_end_another(watch):
    good = dict(watch.pages)
    watch.pages["/healthz"] = 502
    assert watch.run(50) == ["DataMine is down"]
    assert "error 502" in watch.sent[0][1]
    watch.pages.update(good)
    assert watch.run(5) == ["DataMine is back"]


@pytest.mark.parametrize("path, page, says", [
    ("/", 500, "error 500"), ("/", "", "without its content"), ("/healthz", "<html>", "did not answer with data"), ("/healthz", '{"ok": false}', "not well"),
    ("/api/v1/studies?searched=yes&limit=1", '{"studies": []}', "empty"), ("/api/v1/studies/SRP1/sequences?limit=1", '{"sequences": []}', "missing"),
    ("/healthz", "challenge", "Cloudflare turned this check away")])
def test_what_counts_as_down(watch, path, page, says):
    watch.pages[path] = page
    assert watch.run(3) == ["DataMine is down"]
    assert says in watch.sent[0][1]


def test_no_server_at_all(watch):
    watch.server.shutdown()
    watch.server.server_close()
    assert watch.run(4) == ["DataMine is down"]
    assert "did not answer" in watch.sent[0][1]


def test_old_data_sends_one_email(watch):
    day = lambda ago: '{"ok": true, "edition": "%s-specimens"}' % (datetime.datetime.now(datetime.timezone.utc).date() - datetime.timedelta(ago))
    watch.pages["/healthz"] = day(3)
    assert watch.run(3) == []
    watch.pages["/healthz"] = day(4)
    assert watch.run(9) == ["DataMine's data is not being updated"]
    watch.pages["/healthz"] = 502  # an outage doesn't make it send that again
    assert watch.run(3) == ["DataMine is down"]
    watch.pages["/healthz"] = day(4)
    assert watch.run(3) == ["DataMine is back"]
    watch.pages["/healthz"] = day(-1)
    assert watch.run(3) == ["DataMine's data is up to date again"]
    assert json.loads(watch.stored["Value"]) == {"old": False}
