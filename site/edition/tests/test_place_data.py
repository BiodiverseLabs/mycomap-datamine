import json
import os
import sys

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import place_data  # noqa: E402
from layout import checksum, write_manifest  # noqa: E402

OLD, NEW = {"names": ["Indiana", "Ohio"], "sites": [[1, 2]]}, {"names": ["Indiana", "Ohio"], "sites": [[1, 2], [3, 4]], "states": [["USA", "Indiana", 9], ["Costa Rica", "Costa Rica", 5]]}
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


LEADS = {"places": [["Indiana", "USA"], ["Ohio", "USA"]], "paths": ["M0 0", "M1 1"], "leads": [[0, 1, 5, 2, 90, 1, 10, "Indiana", [], 0, 0, 2]]}
STUDIES = {"studies": [["SRP1", "Soil"], ["SRP2", "Oak"]], "leads": [[0, 3, 1, 2]]}


def with_leads(tmp_path, leads=LEADS, studies=STUDIES):
    folder = data(tmp_path)
    for name, value in (("leads.json", leads), ("lead-studies.json", studies)):
        if value:
            (folder / name).write_text(json.dumps(value))
    return folder


def test_the_leads_come_along_and_stay_when_the_next_data_has_none(tmp_path):
    first, second = tmp_path / "2026-12-24-leads", tmp_path / "2026-12-25-places"
    folder = with_leads(tmp_path)
    place_data.add(edition(tmp_path), folder, first)
    assert json.loads((first / "pages/leads.json").read_text()) == LEADS and "pages/lead-studies.json" in json.loads((first / "manifest.json").read_text())["files"]
    for name in place_data.LEADS:
        (folder / name).unlink()
    place_data.add(first, folder, second)
    assert json.loads((second / "pages/lead-studies.json").read_text()) == STUDIES


def test_leads_can_name_a_country_that_is_listed_whole(tmp_path):
    leads = LEADS | {"places": [*LEADS["places"], ["Costa Rica", "Costa Rica", 27, 4437, 44, 0, "CR"]]}
    place_data.add(edition(tmp_path), with_leads(tmp_path, leads), tmp_path / "new")
    assert json.loads((tmp_path / "new/pages/leads.json").read_text()) == leads


@pytest.mark.parametrize("wrong, said", [
    ({"studies": None}, "only one of"),
    ({"studies": STUDIES | {"leads": [[0, 3]]}}, "not made together"),
    ({"studies": STUDIES | {"leads": []}}, "not made together"),
    ({"leads": LEADS | {"places": LEADS["places"][::-1]}}, "other places"),
    ({"leads": LEADS | {"places": [*LEADS["places"], ["Peru", "Peru"]]}}, "other places"),
    ({"leads": LEADS | {"paths": ["M0 0"]}}, "other places"),
])
def test_leads_that_do_not_fit_are_refused(tmp_path, wrong, said):
    with pytest.raises(SystemExit, match=said):
        place_data.add(edition(tmp_path), with_leads(tmp_path, **wrong), tmp_path / "new")
    assert not (tmp_path / "new").exists()
