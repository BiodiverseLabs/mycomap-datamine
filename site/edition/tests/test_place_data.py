import json
import os
import sys

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import place_data  # noqa: E402
from layout import checksum, write_manifest  # noqa: E402

OLD, NEW = {"names": ["Indiana", "Ohio"], "sites": [[1, 2]]}, {"names": ["Indiana", "Ohio"], "sites": [[1, 2], [3, 4]]}
CURVE = {"ITS2": {"soil": {"r": {}}}, "ITS1": {}}


def edition(tmp_path):
    folder = tmp_path / "2026-12-24"
    (folder / "pages").mkdir(parents=True)
    (folder / "pages/places.json").write_text(json.dumps(OLD))
    (folder / "pages/accumulation.json").write_text('{"curve": []}')
    (folder / "datamine.sqlite").write_bytes(b"sequences")
    write_manifest(str(folder), "2026-12-24", {"sequence": 1}, [{"id": "a"}])
    return folder


def data(tmp_path, places=NEW, curve=CURVE):
    folder = tmp_path / "places"
    folder.mkdir()
    (folder / "places.json").write_text(json.dumps(places))
    (folder / "accumulation.json").write_text(json.dumps(curve))
    return folder


def test_a_new_edition_has_the_new_files_and_shares_the_rest(tmp_path):
    old = edition(tmp_path)
    before = json.loads((old / "manifest.json").read_text())
    (tmp_path / "current").symlink_to(old)
    new = tmp_path / "2026-12-24-places"
    place_data.add(tmp_path / "current", data(tmp_path), new)
    said = json.loads((new / "manifest.json").read_text())
    assert (said["edition"], said["counts"], said["checks"]) == ("2026-12-24-places", before["counts"], before["checks"])
    assert json.loads((new / "pages/places.json").read_text()) == NEW and json.loads((new / "pages/accumulation.json").read_text()) == CURVE
    assert said["files"]["pages/places.json"]["sha256"] == checksum(new / "pages/places.json")
    assert os.path.samefile(old / "datamine.sqlite", new / "datamine.sqlite")
    assert json.loads((old / "pages/places.json").read_text()) == OLD and json.loads((old / "manifest.json").read_text()) == before, "the old edition did not change"


@pytest.mark.parametrize("wrong, said", [({"curve": {"curve": [[1, 2]]}}, "does not hold"), ({"places": NEW | {"names": ["Ohio", "Indiana"]}}, "another order")])
def test_data_of_another_shape_is_refused(tmp_path, wrong, said):
    old = edition(tmp_path)
    with pytest.raises(SystemExit, match=said):
        place_data.add(old, data(tmp_path, **wrong), tmp_path / "new")
    assert not (tmp_path / "new").exists()
