"""Say whether GenBank's weekly update (.github/workflows/weekly-genbank.yml) is due: "yes", or else why not.

The job starts many times a week, because GitHub begins a scheduled job hours late, or not at all. A start does nothing when a release genbank-DATE is
newer than MIN_DAYS, or at an hour when NCBI doesn't want large jobs: it asks for them on weekends, or between 9 PM and 5 AM Eastern time.
"""
import datetime
import re
import sys
from pathlib import Path
from zoneinfo import ZoneInfo

MIN_DAYS = 6  # an update made on Thursday is due again on Wednesday
EASTERN = ZoneInfo("America/New_York")


def due(tags, today):
    dates = [m[1] for t in tags if (m := re.fullmatch(r"genbank-(\d{4}-\d\d-\d\d)", t))]
    return not dates or (today - datetime.date.fromisoformat(max(dates))).days >= MIN_DAYS


def quiet(now):
    """Whether a large job may begin at NCBI: until 4 AM, so that the fetching is over by 5."""
    now = now.astimezone(EASTERN)
    return now.weekday() >= 5 or now.hour >= 21 or now.hour < 4


def answer(tags, now):
    if not due(tags, now.astimezone(datetime.timezone.utc).date()):
        return "This week's update is already out"
    return "yes" if quiet(now) else "NCBI wants large jobs at night or on weekends: a later start will do it"


if __name__ == "__main__":  # python3 update_due.py FILE, with the names of the releases in it, one a line
    print(answer(Path(sys.argv[1]).read_text().split(), datetime.datetime.now(datetime.timezone.utc)))
