"""The names that MycoMap.org no longer uses and what it files their records under today, from the list it publishes for the other MycoMap sites.

pages/synonymy.json    as_of, and `names`: each earlier name as `key` writes it, with its current names (two where the list sends it two ways)

It only says what a name on a GenBank record would be on MycoMap now. It names no sequence. Used by update_specimens.py and from_genbank.py.
"""
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))  # python -I leaves it out
import catalog  # noqa: E402

ADDRESS = "https://mycomap.org/api/species/synonymy"
PAGE = "pages/synonymy.json"
SMALLEST_SHARE = 0.9  # a list that lost more is a failed export


def key(name):
    """A name as names are matched: without quotes, in small letters. `key_of` in site/server/src/edition/genbank.rs does the same."""
    return " ".join(re.sub("[\"'‘’“”]", "", name).lower().split())


def read(answer):
    """The list as the site keeps it, from MycoMap.org's answer."""
    names = {}
    for one in answer["names"]:
        for writing in {one["earlierName"], *one["writings"]}:
            current = [n for n in one["currentNames"] if key(n) != key(writing)]
            if current:
                names.setdefault(key(writing), current)
    return {"as_of": answer["generatedAt"], "names": dict(sorted(names.items()))}


def update(edition, fetch, address=ADDRESS):
    """Puts today's list in an edition. If it can't be had, the edition keeps the one it has."""
    path = f"{edition}/{PAGE}"
    try:
        with fetch(address) as r:
            made = read(json.load(r))
        if os.path.exists(path):
            with open(path) as f:
                before = len(json.load(f)["names"])
            if len(made["names"]) < SMALLEST_SHARE * before:
                raise ValueError(f"it has {len(made['names']):,} names, down from {before:,}")
            os.remove(path)  # it may be a hard link to the old edition's
        catalog.dump(path, made)
    except Exception as e:  # noqa: BLE001
        print(f"MycoMap.org's list of current names is not used: {e}", file=sys.stderr)
