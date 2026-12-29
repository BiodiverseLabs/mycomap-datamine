import datetime
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[1]))
from update_due import answer, due, quiet

WEDNESDAY = datetime.date(2027, 1, 6)
DAY = datetime.timedelta(days=1)


def test_due_with_only_the_first_copy():
    assert due(["genbank-copy", "north-america-2027-01-05", "genbank-extra-2027-01-05"], WEDNESDAY)


def test_an_extra_start_does_nothing_after_an_update():
    assert not due(["genbank-copy", "genbank-2027-01-06"], WEDNESDAY)
    assert not due(["genbank-2027-01-06", "genbank-2026-12-30"], WEDNESDAY + DAY)


def test_an_extra_start_makes_up_for_a_missed_one():
    assert due(["genbank-2026-12-30"], WEDNESDAY + DAY)


def test_due_every_wednesday_also_after_a_late_update():
    assert due(["genbank-2026-12-30"], WEDNESDAY)
    assert due(["genbank-2026-12-31"], WEDNESDAY)


def at(text):
    return datetime.datetime.fromisoformat(text + "+00:00")


def test_large_jobs_begin_at_night_or_on_weekends_in_the_east():
    assert not quiet(at("2027-01-07 01:59")) and quiet(at("2027-01-07 02:00"))  # 9 PM on Wednesday
    assert quiet(at("2027-01-06 08:59")) and not quiet(at("2027-01-06 09:00"))  # 4 AM
    assert quiet(at("2027-01-09 17:00")) and quiet(at("2027-01-10 17:00"))      # weekend
    assert quiet(at("2027-07-07 01:00")) and not quiet(at("2027-07-07 08:00"))  # summer time


def test_a_late_start_leaves_it_to_the_next_one():
    old = ["genbank-copy", "genbank-2026-12-30"]
    assert answer(old, at("2027-01-06 14:00")).startswith("NCBI")
    assert answer(old, at("2027-01-07 04:00")) == "yes"
    assert "already" in answer([*old, "genbank-2027-01-07"], at("2027-01-07 06:00"))
