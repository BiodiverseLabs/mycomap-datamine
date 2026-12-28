import datetime
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[1]))
from update_due import due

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
