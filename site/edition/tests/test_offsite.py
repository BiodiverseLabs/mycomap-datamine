import datetime
import http.client
import http.server
import os
import sys
import threading

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "deploy"))
import backup  # noqa: E402
import offsite  # noqa: E402
import originals  # noqa: E402

NOW = datetime.datetime(2027, 1, 20, 9, 30, tzinfo=datetime.timezone.utc)
SETTINGS = {"DATAMINE_OFFSITE_BUCKET": "example", "DATAMINE_OFFSITE_REGION": "us-east-1", "DATAMINE_OFFSITE_KEY": "AKIDEXAMPLE", "DATAMINE_OFFSITE_SECRET": "made-up"}


@pytest.fixture
def s3(tmp_path, monkeypatch):
    """A storage that takes new names only, like the key's policy. `refuse` makes it refuse everything."""
    class S3(http.server.BaseHTTPRequestHandler):
        files, asked, refuse = {}, [], False

        def do_PUT(self):
            body = self.rfile.read(int(self.headers["content-length"]))
            S3.asked.append(dict(self.headers))
            status = 403 if S3.refuse else 412 if self.path in S3.files else 200
            if status == 200:
                S3.files[self.path] = body
            self.send_response(status)
            self.end_headers()
            if status == 403:
                self.wfile.write(b"<Error><Code>AccessDenied</Code><Message>AKIDEXAMPLE may not</Message></Error>")

        def log_message(self, *a):
            pass

    server = http.server.HTTPServer(("127.0.0.1", 0), S3)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setattr(offsite, "connect", lambda host: http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=10))
    monkeypatch.setattr(backup, "FOLDER", str(tmp_path))
    for date in ("2027-01-10", "2027-01-19", "2027-01-20"):
        (tmp_path / f"searches-{date}.sqlite.gz").write_bytes(date.encode())
    yield S3
    server.shutdown()


def test_the_copies_of_the_last_days_are_sent_encrypted_and_only_as_new_files(s3):
    assert offsite.main(SETTINGS, NOW) == 0
    assert s3.files == {"/searches-2027-01-19.sqlite.gz": b"2027-01-19", "/searches-2027-01-20.sqlite.gz": b"2027-01-20"}
    for asked in s3.asked:
        asked = {k.lower(): v for k, v in asked.items()}
        assert asked["if-none-match"] == "*" and asked["x-amz-server-side-encryption"] == "AES256" and asked["host"] == "example.s3.us-east-1.amazonaws.com"
    assert offsite.main(SETTINGS, NOW) == 0, "what is there already is no failure"


def test_a_refusal_fails_the_run_without_writing_the_key_to_the_log(s3, capsys):
    s3.refuse = True
    assert offsite.main(SETTINGS, NOW) == 1
    said = capsys.readouterr()
    assert "403 AccessDenied" in said.err and "AKIDEXAMPLE" not in said.err + said.out


def test_a_day_without_a_new_copy_fails_the_run(s3):
    assert offsite.main(SETTINGS, NOW + datetime.timedelta(days=1)) == 1


def test_the_original_files_of_a_run_are_sent_into_their_folder_and_deleted_only_then(s3, tmp_path, capsys):
    folder, settings = tmp_path / "originals", SETTINGS | {"DATAMINE_OFFSITE_FOLDER": "specimen-runs/incoming"}
    folder.mkdir()
    (folder / "run-12-version-1-abc.tar").write_bytes(b"reads")
    (folder / ".run-13-version-1-abc.tar").write_bytes(b"not finished")
    assert originals.main(folder, SETTINGS, NOW) == 1 and not s3.asked, "the folder must be named"
    s3.refuse = True
    assert originals.main(folder, settings, NOW) == 1 and (folder / "run-12-version-1-abc.tar").exists()
    s3.refuse = False
    assert originals.main(folder, settings, NOW) == 0
    assert s3.files == {"/specimen-runs/incoming/run-12-version-1-abc.tar": b"reads"} and [p.name for p in folder.iterdir()] == [".run-13-version-1-abc.tar"]
    said = capsys.readouterr()
    assert "AKIDEXAMPLE" not in said.err + said.out


def test_missing_settings_are_named(s3, capsys):
    assert offsite.main({**SETTINGS, "DATAMINE_OFFSITE_SECRET": ""}, NOW) == 1
    assert "DATAMINE_OFFSITE_SECRET" in capsys.readouterr().err and not s3.asked


def test_the_signature_is_the_one_that_amazons_own_library_makes():
    headers = offsite.signed("PUT", "example.s3.us-east-1.amazonaws.com", "/searches-2027-01-20.sqlite.gz", {"if-none-match": "*", "x-amz-server-side-encryption": "AES256"},
                             "0" * 64, "us-east-1", "AKIDEXAMPLE", "made-up", NOW)
    assert headers["authorization"].endswith("Signature=363725b8098da9d482147e816aa7442a99a65b13756c8b3b2a864df9479b3cae")
