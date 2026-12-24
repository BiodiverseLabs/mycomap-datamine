import json
import os
import sys

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import catalog_data  # noqa: E402
from layout import checksum, place_catalog, write_manifest  # noqa: E402

STUDIES = [{"id": "S1", "status": "ready", "samples": 5}]


def made(folder, facts, studies=STUDIES):
    folder.mkdir()
    for name in catalog_data.FILES:
        (folder / name).write_text(json.dumps({"facts.json": facts, "studies.json": studies}.get(name, [])))
    return folder


@pytest.fixture
def old(tmp_path):
    folder = tmp_path / "old"
    for d in ("pages", "downloads"):
        (folder / d).mkdir(parents=True)
    place_catalog(made(tmp_path / "first", {"reads": 7}), folder)
    (folder / "datamine.sqlite").write_bytes(b"sequences")
    write_manifest(str(folder), "old", {"sequence": 1}, [{"id": "a"}], "2026-12-24", "2026-12-23")
    return folder


def test_a_new_edition_has_the_new_figures_and_shares_the_rest(old, tmp_path):
    before, new = json.loads((old / "manifest.json").read_text()), tmp_path / "new"
    catalog_data.add(old, made(tmp_path / "made", {"reads": 6, "raw_bytes": 200}), new)
    said = json.loads((new / "manifest.json").read_text())
    assert (said["edition"], *(said[k] for k in ("counts", "checks", "catalog", "specimens"))) == ("new", *(before[k] for k in ("counts", "checks", "catalog", "specimens")))
    assert json.loads((new / "pages/facts.json").read_text()) == {"reads": 6, "raw_bytes": 200} and said["files"]["pages/facts.json"]["sha256"] == checksum(new / "pages/facts.json")
    assert os.path.samefile(old / "datamine.sqlite", new / "datamine.sqlite")
    assert json.loads((old / "pages/facts.json").read_text()) == {"reads": 7}, "the old edition did not change"


def test_a_catalog_of_other_tables_is_refused(old, tmp_path):
    with pytest.raises(SystemExit, match="1 studies differ"):
        catalog_data.add(old, made(tmp_path / "made", {}, [STUDIES[0] | {"samples": 6}]), tmp_path / "new")
    (tmp_path / "made/map.json").unlink()
    with pytest.raises(SystemExit, match="just what catalog.py writes"):
        catalog_data.add(old, tmp_path / "made", tmp_path / "new")
    assert not (tmp_path / "new").exists()
