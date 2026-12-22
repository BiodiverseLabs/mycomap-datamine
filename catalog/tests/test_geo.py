import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import geo  # noqa: E402


@pytest.mark.parametrize("text,expected", [
    ("43.35 N 85.17 W", (43.35, -85.17)), ("40.01 -105.27", (40.01, -105.27)), ("40.01, -105.27", (40.01, -105.27)),
    ("0 N 0 E", None), ("not collected", None), ("95 N 10 W", None), (None, None),
])
def test_pair(text, expected):
    assert geo.parse_pair(text) == expected


@pytest.mark.parametrize("text,expected", [
    ("USA: Michigan", "USA"), ("United States of America", "USA"), ("Canada", "Canada"), ("China: Beijing", None), (None, None),
])
def test_country(text, expected):
    assert geo.country_from_text(text) == expected


def test_state():
    states = {"USA": ({"michigan": "Michigan", "virginia": "Virginia", "west virginia": "West Virginia"}, {"MI": "Michigan"})}
    assert geo.state_from_text("USA: Michigan, Ann Arbor", "USA", states) == "Michigan"
    assert geo.state_from_text("USA: Ann Arbor, MI", "USA", states) == "Michigan"
    assert geo.state_from_text("USA: southern West Virginia", "USA", states) == "West Virginia"
    assert geo.state_from_text("USA", "USA", states) is None
