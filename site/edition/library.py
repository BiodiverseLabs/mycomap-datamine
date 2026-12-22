"""Ask MycoMap Library which of the live edition's papers it holds, and save the answer for the site.

    python library.py EDITION ANSWERS_FILE [LOOKUP_URL]

Library only answers a question here; nothing is written to it. The answers go in a file beside the editions, because an edition
never changes: {"asked": time, "works": {DOI: Library's number for the paper}}. The site reads the file again when it changes
(server/src/library.rs). If anything goes wrong the file stays as it was, so the links people have keep working.
"""
import contextlib
import datetime
import json
import os
import sqlite3
import sys
import tempfile
import urllib.request

LOOKUP = "https://library.mycomap.org/api/works/lookup"
MOST_ASKED = 500  # Library refuses more in one request
# Losing this many at once is more likely a fault in Library than papers taken out of it.
SMALLEST_SHARE = 0.5


def papers(edition):
    """The DOI of every paper on the site's pages."""
    with contextlib.closing(sqlite3.connect(f"file:{os.path.realpath(edition)}/datamine.sqlite?mode=ro&immutable=1", uri=True)) as db:
        return sorted({p["doi"] for (facts,) in db.execute("select facts from study") for p in json.loads(facts)["papers"] if p.get("doi")})


def ask(dois, url):
    body = json.dumps({"ids": dois}).encode()
    request = urllib.request.Request(url, body, {"Content-Type": "application/json", "User-Agent": "datamine-server"})
    with urllib.request.urlopen(request, timeout=60) as r:
        works = json.load(r)["works"]
    if not all(doi in dois and type(number) is int and number > 0 for doi, number in works.items()):
        raise ValueError("Library's answer is not a list of its papers")
    return works


def update(edition, answers, url=LOOKUP):
    """Returns how many papers were asked about and how many Library holds."""
    dois = papers(edition)
    works = {}
    for i in range(0, len(dois), MOST_ASKED):
        works |= ask(dois[i:i + MOST_ASKED], url)
    if os.path.exists(answers):
        with open(answers) as f:
            before = len(json.load(f)["works"].keys() & set(dois))
        if len(works) < SMALLEST_SHARE * before:
            sys.exit(f"Library now holds {len(works):,} of these papers, down from {before:,}. If that is right, remove {answers} and run this again")
    now = datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")
    with tempfile.NamedTemporaryFile("w", dir=os.path.dirname(answers), prefix=".library-", delete=False) as f:
        json.dump({"asked": now, "works": works}, f)
    os.chmod(f.name, 0o644)
    os.replace(f.name, answers)
    return len(dois), len(works)


if __name__ == "__main__":
    if len(sys.argv) not in (3, 4):
        sys.exit(__doc__)
    print("asked about {:,} papers, Library holds {:,}".format(*update(*sys.argv[1:])))
