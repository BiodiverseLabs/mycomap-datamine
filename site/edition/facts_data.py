"""New catalog figures for the pages of an edition, when catalog.py has learned to say more of the same tables.

    python facts_data.py EDITION facts.json NEW  # a new edition with them, in the folder NEW

facts.json is what catalog.py wrote from the tables the edition was made with. It has to count the same studies, samples and reads as the edition's own.
The new edition shares every other file with the old one, which does not change.
"""
import json
import os
import shutil
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))  # python -I leaves it out
from layout import write_manifest  # noqa: E402
from refresh import link  # noqa: E402


def counted(facts):
    """What both files have to agree on: everything but sizes, which may be worked out in another way."""
    return {k: v for k, v in facts.items() if k not in ("raw_bytes", "sources")} | {"status": [s[:3] for s in facts["status"]]}


def add(edition, new, target):
    """Makes the new edition in the folder `target`, whose name is the edition's."""
    if os.path.exists(target):
        sys.exit(f"{target} exists")
    edition, target = os.path.realpath(edition), os.path.abspath(target)
    with open(new) as f, open(f"{edition}/pages/facts.json") as g:
        said, had = counted(json.load(f)), counted(json.load(g))
    if differ := sorted(k for k in said.keys() | had.keys() if said.get(k) != had.get(k)):
        sys.exit(f"{new} was made from other tables than the edition ({', '.join(differ)} differ); nothing changed")
    with open(f"{edition}/manifest.json") as f:
        old = json.load(f)
    with tempfile.TemporaryDirectory(dir=os.path.dirname(target), prefix=".facts-") as work:
        made = f"{work}/edition"
        link(edition, made)
        os.remove(f"{made}/pages/facts.json")  # a hard link to the old edition's: never write into it
        shutil.copyfile(new, f"{made}/pages/facts.json")
        os.chmod(f"{made}/pages/facts.json", 0o644)
        write_manifest(made, os.path.basename(target), old["counts"], old["checks"], old.get("catalog", old["edition"]), old.get("specimens"), old.get("changes_after"), edition)
        os.rename(made, target)
    print(f"made {target}")


if __name__ == "__main__":
    if len(sys.argv) != 4:
        sys.exit(__doc__)
    add(*sys.argv[1:])
