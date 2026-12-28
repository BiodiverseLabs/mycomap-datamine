"""Say whether GenBank's weekly update (.github/workflows/weekly-genbank.yml) is due: "yes", or nothing when a release genbank-DATE is newer than MIN_DAYS.

The job starts more than once a week, because GitHub sometimes skips a start.
"""
import datetime
import re
import sys
from pathlib import Path

MIN_DAYS = 6  # an update made on Thursday is due again on Wednesday


def due(tags, today):
    dates = [m[1] for t in tags if (m := re.fullmatch(r"genbank-(\d{4}-\d\d-\d\d)", t))]
    return not dates or (today - datetime.date.fromisoformat(max(dates))).days >= MIN_DAYS


if __name__ == "__main__":  # python3 update_due.py FILE, with the names of the releases in it, one a line
    if due(Path(sys.argv[1]).read_text().split(), datetime.datetime.now(datetime.timezone.utc).date()):
        print("yes")
