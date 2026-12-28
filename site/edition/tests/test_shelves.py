"""The search files of a finished edition, split so that likely errors can stay on the disk."""
import json
import os
import sqlite3
import struct
import sys

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import build  # noqa: E402
import shelves  # noqa: E402
from layout import checksum, write_manifest  # noqa: E402


@pytest.fixture
def old(tmp_path, monkeypatch):
    tool = tmp_path / "tool"  # writes the numbers that go on each shelf
    tool.write_text(f"""#!{sys.executable}
import sys
_, split, whole, names, out = sys.argv
on = sys.stdin.buffer.read()
for i, name in enumerate(names.split(",")):
    held = [str(n) for n, shelf in enumerate(on) if shelf == i]
    open(f"{{out}}.{{name}}.seg", "w").write(",".join(held))
    open(f"{{out}}.{{name}}.places", "w").write(str(len(on)))
    print(name, len(held), sep="\\t")
""")
    tool.chmod(0o755)
    monkeypatch.setattr(build.prepare_vouchers, "TOOL", str(tool))
    folder = tmp_path / "old"
    folder.mkdir()
    for name, length in (("ITS1", 3), ("ITS2", 4), ("ITS2.1", 5), ("ITS2.2", 2), ("18S_V4", 6)):
        (folder / f"samples.{name}.seg").write_bytes(b"ITSSEG02" + struct.pack("<Q", length))
    (folder / "vouchers.ITS2.seg").write_bytes(b"ITSSEG02" + struct.pack("<Q", 1))
    db = sqlite3.connect(folder / "datamine.sqlite")
    db.execute("create table likely_error (region int, number int)")
    db.executemany("insert into likely_error values (?, ?)", [(1, 0), (2, 1), (2, 3), (2, build.PART + 4)])
    db.commit()
    db.close()
    db = sqlite3.connect(folder / "one_sample.sqlite")
    db.execute("create table one_likely_error (region int, number int)")
    db.execute("insert into one_likely_error values (2, ?)", [2 * build.PART])
    db.commit()
    db.close()
    write_manifest(str(folder), "old", {"sequence": 1}, [{"id": "a"}], specimens="2026-12-26")
    return folder


def test_each_file_is_split_by_its_own_flags_and_the_rest_is_shared(old, tmp_path):
    before = {p: checksum(p) for p in old.iterdir()}
    new = tmp_path / "new"
    shelves.main(str(old), str(new), 2)
    assert before == {p: checksum(p) for p in old.iterdir()}
    held = {p.name[8:-4]: p.read_text() for p in new.glob("samples.ITS*.seg")}
    assert held == {"ITS1.main": "1,2", "ITS1.likely_errors": "0", "ITS2.main": "0,2", "ITS2.likely_errors": "1,3", "ITS2.1.main": "0,1,2,3", "ITS2.1.likely_errors": "4",
                    "ITS2.2.main": "1", "ITS2.2.likely_errors": "0"}, "the flags of one_sample.sqlite count too, and no whole file is left"
    assert all(os.path.samefile(old / n, new / n) for n in ("samples.18S_V4.seg", "vouchers.ITS2.seg", "datamine.sqlite", "one_sample.sqlite"))
    manifest = json.loads((new / "manifest.json").read_text())
    assert (manifest["edition"], manifest["shelves"], manifest["counts"], manifest["specimens"]) == ("new", ["main", "likely_errors"], {"sequence": 1}, "2026-12-26")
    assert set(manifest["files"]) == {p.name for p in new.iterdir()} - {"manifest.json"} and "samples.ITS2.1.main.places" in manifest["files"]
    write_manifest(str(new), "newer", {}, [], old=str(new))
    assert json.loads((new / "manifest.json").read_text())["shelves"] == ["main", "likely_errors"], "an edition made from it keeps them"


def test_what_is_likely_not_a_fungus_gets_a_shelf_unless_it_is_a_likely_error(old, tmp_path):
    (old / "pages").mkdir()
    (old / "pages/likely-groups.json").write_text('{"names": ["unclear", "fungus", "nematode", "plant"]}')
    for name, groups in (("ITS1", [2, 0, 3]), ("ITS2", [1, 2, 3, 0]), ("ITS2.1", [0, 1, 2, 3, 3])):
        (old / f"samples.{name}.seg.groups").write_bytes(bytes(groups))
    write_manifest(str(old), "old", {}, [])
    with pytest.raises(SystemExit, match="samples.ITS2.2.seg"):
        shelves.main(str(old), str(tmp_path / "new"))
    (old / "samples.ITS2.2.seg.groups").write_bytes(bytes([2, 1]))
    write_manifest(str(old), "old", {}, [])
    new = tmp_path / "new"
    shelves.main(str(old), str(new))
    held = {p.name[8:-4]: p.read_text() for p in new.glob("samples.ITS*.seg")}
    assert held == {"ITS1.main": "1", "ITS1.likely_errors": "0", "ITS1.other": "2", "ITS2.main": "0", "ITS2.likely_errors": "1,3", "ITS2.other": "2",
                    "ITS2.1.main": "0,1", "ITS2.1.likely_errors": "4", "ITS2.1.other": "2,3", "ITS2.2.main": "1", "ITS2.2.likely_errors": "0", "ITS2.2.other": ""}
    assert json.loads((new / "manifest.json").read_text())["shelves"] == ["main", "likely_errors", "other"]
    assert (new / "samples.ITS2.1.seg.groups").exists(), "the site still says what each is"


def test_it_is_not_split_twice_nor_without_flags(old, tmp_path):
    shelves.main(str(old), str(tmp_path / "new"))
    with pytest.raises(SystemExit, match="split already"):
        shelves.main(str(tmp_path / "new"), str(tmp_path / "newer"))
    db = sqlite3.connect(old / "datamine.sqlite")
    db.execute("drop table likely_error")
    db.commit()
    with pytest.raises(SystemExit, match="likely errors"):
        shelves.main(str(old), str(tmp_path / "other"))
    assert not (tmp_path / "other").exists()
