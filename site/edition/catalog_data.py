"""The catalog part of a finished edition made anew, when catalog.py has learned to say more, or something else, of the same tables.

    python catalog_data.py EDITION MADE NEW  # a new edition with it, in the folder NEW

MADE is the folder that catalog.py wrote from the tables the edition was made with. It has to list the same studies with the same samples.
The new edition shares every other file with the old one, which does not change.
"""
import json
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))  # python -I leaves it out
from layout import place_catalog, write_manifest  # noqa: E402
from refresh import link  # noqa: E402

FILES = {"studies.json", "groups.json", "facts.json", "map.json", "datamine-studies.csv", "datamine-runs.csv.gz"}


def listed(path):
    with open(path) as f:
        return {(s["id"], s["status"], s["samples"]) for s in json.load(f)}


def add(edition, new, target):
    """Makes the new edition in the folder `target`, whose name is the edition's."""
    if os.path.exists(target):
        sys.exit(f"{target} exists")
    edition, target = os.path.realpath(edition), os.path.abspath(target)
    if set(os.listdir(new)) != FILES:
        sys.exit(f"{new} does not hold just what catalog.py writes; nothing changed")
    if differ := listed(f"{new}/studies.json") ^ listed(f"{edition}/pages/studies.json"):
        sys.exit(f"{new} was made from other tables than the edition ({len({s[0] for s in differ})} studies differ); nothing changed")
    with open(f"{edition}/manifest.json") as f:
        old = json.load(f)
    with tempfile.TemporaryDirectory(dir=os.path.dirname(target), prefix=".catalog-") as work:
        made = f"{work}/edition"
        link(edition, made)
        place_catalog(new, made)
        write_manifest(made, os.path.basename(target), old["counts"], old["checks"], old.get("catalog", old["edition"]), old.get("specimens"), old.get("changes_after"), edition)
        os.rename(made, target)
    print(f"made {target}")


if __name__ == "__main__":
    if len(sys.argv) != 4:
        sys.exit(__doc__)
    add(*sys.argv[1:])
