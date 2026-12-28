import datetime
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[1]))
from due import due

MONDAY = datetime.date(2027, 1, 4)


def tags(*names, **kw):
    return [c["tag"] for c in due(names, kw.pop("today", MONDAY), **kw)]


def test_first_run():
    assert tags("genbank-copy", "catalog-ena-copy", "world-ena-copy") == ["north-america", "world"]


def test_every_monday():
    assert tags("north-america-2026-12-28", "world-2026-12-29") == ["north-america", "world"]


def test_only_what_is_missing():
    assert tags("north-america-2027-01-04", "world-2026-12-28") == ["world"]
    assert tags("north-america-2027-01-04", "world-2027-01-04", today=datetime.date(2027, 1, 5)) == []


def test_by_hand():
    assert tags("north-america-2027-01-04", "world-2027-01-04", every=True) == ["north-america", "world"]
