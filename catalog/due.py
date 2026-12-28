"""Say which catalogs the weekly job (.github/workflows/weekly-catalog.yml) should update now, as JSON for its matrix.

The job starts more than once a week, because GitHub sometimes skips a start. A catalog released in the last few days is left out.
"""
import argparse
import datetime
import json
import re
from pathlib import Path

CATALOGS = [
    # Not "catalog": the live site takes the newest catalog-DATE release for its studies (site/edition/refresh.py), and since December 25, 2026 it lists
    # more than this one has: all of the Americas, NEON and other sources. Give a release that name only when it has every study of the site.
    {"name": "North America catalog", "tag": "north-america", "copy": "catalog-ena-copy", "scope": "north-america", "seed": "seed"},
    {"name": "World catalog", "tag": "world", "copy": "world-ena-copy", "scope": "world", "seed": "seed/world"},
]
MIN_DAYS = 6  # an update made on Tuesday is due again on Monday


def due(tags, today, every=False):
    """The catalogs without a release newer than MIN_DAYS, or all of them."""
    def recent(tag):
        dates = [m[1] for t in tags if (m := re.fullmatch(re.escape(tag) + r"-(\d{4}-\d\d-\d\d)", t))]
        return bool(dates) and (today - datetime.date.fromisoformat(max(dates))).days < MIN_DAYS
    return [c for c in CATALOGS if every or not recent(c["tag"])]


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("tags", type=Path, help="file with the names of the releases, one a line")
    p.add_argument("--all", action="store_true", help="every catalog, however new: for a start by hand")
    a = p.parse_args()
    print(json.dumps(due(a.tags.read_text().split(), datetime.datetime.now(datetime.timezone.utc).date(), a.all)))
