import json
import os
import sys

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import facts_data  # noqa: E402
from layout import checksum, write_manifest  # noqa: E402

OLD = {"status": [["ready", 2, 5, 0.1]], "reads": 7}
NEW = {"status": [["ready", 2, 5, 0.2]], "reads": 7, "raw_bytes": 200, "sources": [{"source": "SRA"}]}


@pytest.fixture
def old(tmp_path):
    folder = tmp_path / "old"
    (folder / "pages").mkdir(parents=True)
    (folder / "pages/facts.json").write_text(json.dumps(OLD))
    (folder / "datamine.sqlite").write_bytes(b"sequences")
    write_manifest(str(folder), "old", {"sequence": 1}, [{"id": "a"}], "2026-12-24", "2026-12-23")
    return folder


def test_a_new_edition_has_the_new_figures_and_shares_the_rest(old, tmp_path):
    (tmp_path / "facts.json").write_text(json.dumps(NEW))
    before, new = json.loads((old / "manifest.json").read_text()), tmp_path / "new"
    facts_data.add(old, tmp_path / "facts.json", new)
    said = json.loads((new / "manifest.json").read_text())
    assert (said["edition"], *(said[k] for k in ("counts", "checks", "catalog", "specimens"))) == ("new", *(before[k] for k in ("counts", "checks", "catalog", "specimens")))
    assert json.loads((new / "pages/facts.json").read_text()) == NEW and said["files"]["pages/facts.json"]["sha256"] == checksum(new / "pages/facts.json")
    assert os.path.samefile(old / "datamine.sqlite", new / "datamine.sqlite")
    assert json.loads((old / "pages/facts.json").read_text()) == OLD, "the old edition did not change"


@pytest.mark.parametrize("wrong", [{"reads": 8}, {"status": [["ready", 2, 6, 0.2]]}])
def test_figures_from_other_tables_are_refused(old, tmp_path, wrong):
    (tmp_path / "facts.json").write_text(json.dumps(NEW | wrong))
    with pytest.raises(SystemExit, match="other tables"):
        facts_data.add(old, tmp_path / "facts.json", tmp_path / "new")
    assert not (tmp_path / "new").exists()
