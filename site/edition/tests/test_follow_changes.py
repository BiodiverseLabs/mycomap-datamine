"""Following MycoMap.org's list of changed sequences: the site has to say the same as with the next day's edition."""
import http.server
import json
import os
import sqlite3
import sys
import threading
import urllib.parse

import pytest

sys.path[:0] = [os.path.dirname(__file__), os.path.join(os.path.dirname(__file__), "..")]

import follow_changes  # noqa: E402
import update_specimens  # noqa: E402
from test_specimens_update import FIRST, NEXT, content, its, live, night  # noqa: E402, F401

KEY = "k" * 40


def entry(n, bases, name, seen, good):
    """A sequence as MycoMap.org's list describes it, with the values that night() gives it."""
    place = {"country": "US", "state": "Indiana", "latitude": 39.3, "longitude": -86.4, "coordinates_obscured": True} if good else dict.fromkeys(("country", "state", "latitude", "longitude", "coordinates_obscured"))
    return {"id": n, "removed": False, "changed_at": "2026-12-23T00:00:00Z", "bases": bases, "name": name, "genus": name.split()[0], "family": None, "order": None, "on_validated_record": good,
            "in_reference_set": good, "flags": [], "genbank_accession": None, "observation": seen, "validation": "verified" if good else "not_assessed", "in_blast_db": True, "record_number": f"X{n}",
            "scientific_name": None, "observed_on": None, "fungarium_specimen": None, **place}


CHANGED = [entry(*x) for x in NEXT if x not in FIRST] + [{"id": 9, "removed": True, "changed_at": "2026-12-23T00:00:00Z"}]


@pytest.fixture
def mycomap(monkeypatch):
    """A MycoMap.org whose list gives two changes at a time. `list` can grow, `status` can be an error."""
    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            after = int(urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)["after"][0])
            self.server.asked.append(after)
            status = self.server.status if self.headers["X-DataMine-Key"] == KEY else 401
            if len(self.server.asked) == self.server.fail_at:
                status = 503
            page = self.server.list[after - 10:after - 8]
            self.send_response(status)
            self.end_headers()
            self.wfile.write(json.dumps({"changes": page, "next": str(after + len(page)), "more": after - 10 + len(page) < len(self.server.list)}).encode())

        def log_message(self, *a):
            pass

    server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
    server.asked, server.status, server.fail_at, server.list = [], 200, None, list(CHANGED)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setenv("DATAMINE_KEY", KEY)
    monkeypatch.setenv("no_proxy", "127.0.0.1")
    server.url = f"http://127.0.0.1:{server.server_port}"
    yield server
    server.shutdown()


def day_of(specimens, live, tmp_path):  # noqa: F811
    """The edition of a day whose files go up to place 10 in the list, and an empty folder for the changes."""
    url = night(tmp_path / "today", "2026-12-23", specimens)
    listed = json.loads((tmp_path / "today/list.json").read_text())
    listed["latest"]["sequenceChanges"] = {"after": "10"}
    (tmp_path / "today/list.json").write_text(json.dumps(listed))
    made = update_specimens.update(str(live), str(live.parent), url)
    (tmp_path / "changes").mkdir()
    return made, str(tmp_path / "changes")


@pytest.fixture
def day(live, tmp_path):  # noqa: F811
    return day_of(FIRST, live, tmp_path)


def shown(edition, changes=None):
    """What the site would show: each record's facts and the bases it goes with, by the rules of `with_news` in edition.rs."""
    own = sqlite3.connect(f"{edition}/specimens.sqlite")
    hidden, sources = set(), [own]
    if changes:
        news = sqlite3.connect(f"{changes}/current/news.sqlite")
        hidden, sources = {r for r, in news.execute("select record from hidden")}, [own, news]
    records, numbers = {}, set()
    for db in sources:
        for number, record, facts in db.execute("select number, id, facts from record").fetchall():
            if db is own and number in hidden:
                continue
            assert record not in records and number not in numbers, "nothing is there twice"
            numbers.add(number)
            linked = sorted((region, i.hex()) for region, i in db.execute("select s.region, s.id from link l join sequence s using (region, number) where l.record = ?", (number,)))
            records[record] = (json.loads(facts), linked)
    return records


def test_the_changes_in_front_of_an_edition_say_the_same_as_the_next_days_edition(day, mycomap, tmp_path, capsys):
    edition, changes = day
    before = content(tmp_path / "editions")
    follow_changes.main(edition, changes, mycomap.url)
    assert mycomap.asked == [10, 12], "every page is read, from the place that the edition's files go up to"
    next_day = update_specimens.update(edition, str(tmp_path / "editions"), night(tmp_path / "next", "2026-12-24", NEXT))
    now = shown(edition, changes)
    later = shown(next_day)
    assert {k: (x, later.get(k)) for k, x in now.items() if x != later.get(k)} == {} and len(now) == len(later)
    assert now["MM5"][0]["name"] == "Psathyrella renamed" and "MM201" in now and "MM9" not in now
    assert "latitude" not in json.dumps([x[0] for x in now.values()])
    assert {k: v for k, v in content(tmp_path / "editions").items() if not str(k).startswith("2026-12-24")} == before, "the edition itself never changes"
    marks = dict(sqlite3.connect(f"{changes}/current/news.sqlite").execute("select n.marks, count(*) from marks n group by 1"))
    assert marks[follow_changes.GONE] >= 2, "the bases of a record that is gone match nothing"

    # Nothing new: nothing is written, and it says so once.
    made = os.path.realpath(f"{changes}/current")
    capsys.readouterr()
    follow_changes.main(edition, changes, mycomap.url)
    assert (mycomap.asked[-1], os.path.realpath(f"{changes}/current"), capsys.readouterr().out) == (14, made, "")

    # The next edition holds these changes, so it starts from its own place.
    follow_changes.main(next_day, changes, mycomap.url)
    assert "before MycoMap.org kept a list" in capsys.readouterr().out
    assert json.load(open(f"{changes}/current/news.json"))["edition"] == os.path.basename(edition), "the site sees that these go with another edition"


def test_a_record_that_did_not_change_itself_is_validated_with_its_specimen(day, mycomap, tmp_path):
    edition, changes = day
    new = (300, its(300), "Psathyrella candolleana", "inat:11", True)  # MM11 is of the same observation, and not validated
    mycomap.list[:] = [entry(*new)]
    assert not shown(edition)["MM11"][0]["marks"]
    follow_changes.main(edition, changes, mycomap.url)
    now = shown(edition, changes)
    assert now["MM11"][0]["marks"] and now["MM11"][0]["state"] == "Indiana"
    assert now == shown(update_specimens.update(edition, str(tmp_path / "editions"), night(tmp_path / "next", "2026-12-24", [*FIRST, new])))


def test_the_others_of_an_observation_follow_the_place_of_its_listed_sequence(day, mycomap):
    edition, changes = day
    second = entry(300, its(300), "Psathyrella candolleana", "inat:2", False)  # MM2 is of the same observation, and listed
    mycomap.list[:] = [second]

    def states():
        follow_changes.main(edition, changes, mycomap.url)
        records = shown(edition, changes)
        return [records[i][0].get("state") for i in ("MM2", "MM300")]

    assert states() == ["Indiana"] * 2
    mycomap.list.append(entry(2, its(2), "Psathyrella candolleana", "inat:2", True) | {"state": "Ohio", "latitude": None, "longitude": None})
    assert states() == ["Ohio"] * 2, "nor does the old spot stay on the map"
    assert "map" not in shown(edition, changes)["MM300"][0]
    mycomap.list.append(second | {"flags": ["contaminant"]})
    assert states() == ["Ohio", None]
    mycomap.list += [second, entry(2, its(2), "Psathyrella candolleana", "inat:2", False)]
    assert states() == [None] * 2, "a record that is no longer validated takes its place with it"


def test_a_sequence_the_list_does_not_name_follows_the_listed_one_of_its_observation(live, mycomap, tmp_path):  # noqa: F811
    edition, changes = day_of([*FIRST, (300, its(300), "Psathyrella candolleana", "inat:2", False)], live, tmp_path)
    assert shown(edition)["MM300"][0]["state"] == "Indiana"
    for good, state in ((True, "Ohio"), (False, None)):
        mycomap.list[:] = [*mycomap.list[:0 if good else 1], entry(2, its(2), "Psathyrella candolleana", "inat:2", good) | {"state": state}]
        follow_changes.main(edition, changes, mycomap.url)
        assert shown(edition, changes)["MM300"][0].get("state") == state


def test_a_sequence_the_list_calls_a_records_other_keeps_the_place_it_came_with(day, mycomap):
    edition, changes = day
    place = {"country": "US", "state": "Ohio", "latitude": 40, "longitude": -83, "coordinates_obscured": True, "scientific_name": "Psathyrella nova"}
    other = entry(1, its(1), "Psathyrella candolleana", "inat:1", False) | place | {"record_read": "other"}
    mycomap.list[:] = [other, other | {"id": 3, "flags": ["contaminant"]}, other | {"id": 5, "observation": "inat:2"}]
    follow_changes.main(edition, changes, mycomap.url)
    now = {k: v[0] for k, v in shown(edition, changes).items()}
    assert now["MM1"]["state"] == "Ohio" and now["MM1"]["map"]
    assert now["MM1"]["approximate"], "a spot that is not the true one says so"
    assert now["MM5"]["state"] == "Ohio", "it goes by its record, not by the listed sequence of its observation"
    assert "MM3" not in now or not now["MM3"].get("state")


def test_a_record_can_change_again_and_old_folders_are_removed(day, mycomap):
    edition, changes = day
    for name in ("Psathyrella prima", "Psathyrella secunda", "Psathyrella tertia", "Psathyrella quarta"):
        mycomap.list.append(entry(5, its(5), name, "inat:5", False))
        follow_changes.main(edition, changes, mycomap.url)
        assert shown(edition, changes)["MM5"][0]["name"] == name
    assert len([n for n in os.listdir(changes) if n.startswith("made-")]) == follow_changes.KEPT
    assert not [n for n in os.listdir(changes) if n.startswith(".")]


def test_when_the_list_stops_half_way_nothing_is_lost_and_what_was_read_shows(day, mycomap, capsys):
    edition, changes = day
    mycomap.fail_at = 2
    follow_changes.main(edition, changes, mycomap.url)
    assert "not ready" in capsys.readouterr().out
    follow_changes.main(edition, changes, mycomap.url)
    assert mycomap.asked == [10, 12, 12]
    now = shown(edition, changes)
    assert "MM201" in now and "MM9" not in now


@pytest.mark.parametrize("status, says", [(410, "wait for the next daily update"), (503, "not ready")])
def test_a_list_that_is_not_there_changes_nothing_and_is_no_failure(day, mycomap, capsys, status, says):
    edition, changes = day
    mycomap.status = status
    for _ in range(2):
        follow_changes.main(edition, changes, mycomap.url)
    assert capsys.readouterr().out.count(says) == 1, "said once, not every minute"
    assert not os.path.exists(f"{changes}/current")


def test_a_key_that_is_refused_is_a_failure_and_the_key_is_not_in_it(day, mycomap, monkeypatch):
    monkeypatch.setenv("DATAMINE_KEY", "wrong-key")
    with pytest.raises(SystemExit, match="401") as e:
        follow_changes.main(*day, mycomap.url)
    assert "wrong-key" not in str(e.value)


def test_a_repair_of_the_whole_collection_waits_for_the_daily_update(day, mycomap, monkeypatch, capsys):
    monkeypatch.setattr(follow_changes, "MOST", 2)
    follow_changes.main(*day, mycomap.url)
    assert "too many to follow" in capsys.readouterr().out and not os.path.exists(f"{day[1]}/current")
