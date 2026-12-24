"""An edition's search files packed, with everything else shared."""
import json
import os
import sys

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import pack  # noqa: E402
from layout import checksum, write_manifest  # noqa: E402


@pytest.fixture
def edition(tmp_path, monkeypatch):
    tool = tmp_path / "tool"
    tool.write_text(f"""#!{sys.executable}
import sys
assert sys.argv[1] == "pack"
old = open(sys.argv[2], "rb").read()
if b"broken" in old:
    sys.exit("the packed index does not hold the same entries")
open(sys.argv[3], "wb").write(b"ITSSEG02" + old[8:12])
""")
    tool.chmod(0o755)
    monkeypatch.setattr(pack.prepare_vouchers, "TOOL", str(tool))
    folder = tmp_path / "old"
    folder.mkdir()
    (folder / "samples.ITS2.seg").write_bytes(b"ITSSEG01and much more")
    (folder / "samples.18S_V4.seg").write_bytes(b"ITSSEG02 packed")
    (folder / "datamine.sqlite").write_bytes(b"counts")
    write_manifest(str(folder), "old", {"sequence": 1}, [{"id": "a"}], "2026-12-22", "2026-12-23", 7)
    return folder


def test_only_files_with_the_older_index_change(edition, tmp_path):
    before = {p.name: checksum(p) for p in edition.iterdir()}
    pack.pack(str(edition), str(tmp_path / "new"))
    new = tmp_path / "new"
    assert before == {p.name: checksum(p) for p in edition.iterdir()}
    assert (new / "samples.ITS2.seg").read_bytes() == b"ITSSEG02and "
    assert all(os.path.samefile(edition / n, new / n) for n in ("samples.18S_V4.seg", "datamine.sqlite"))
    was, now = (json.loads((e / "manifest.json").read_text()) for e in (edition, new))
    assert now["edition"] == "new" and all(now[k] == was[k] for k in ("counts", "checks", "catalog", "specimens", "changes_after"))
    assert now["files"]["samples.ITS2.seg"] == {"bytes": 12, "sha256": checksum(new / "samples.ITS2.seg")}
    with pytest.raises(SystemExit, match="packed already"):
        pack.pack(str(new), str(tmp_path / "again"))


def test_a_file_that_does_not_pack_leaves_nothing_behind(edition, tmp_path):
    (edition / "samples.ITS1.seg").write_bytes(b"ITSSEG01broken")
    with pytest.raises(Exception):
        pack.pack(str(edition), str(tmp_path / "new"))
    assert not (tmp_path / "new").exists() and not list(tmp_path.glob(".pack-*"))
