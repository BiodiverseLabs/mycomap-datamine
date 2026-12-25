"""New data for the Places page, without building an edition again.

    python place_data.py EDITION PLACES NEW  # a new edition with them, in the folder NEW

PLACES holds places.json (the samples of the catalog) and accumulation.json (the exact sequences found as samples are added), as build.py --places wants them.
It can also hold leads.json and lead-studies.json, the species whose DNA was found where MycoMap has no specimen of them and the studies that found it.
site/web/assets/leads.js says what is in them. Without them the edition keeps the ones it has.
The new edition shares every other file with the old one, which does not change. The species counts (place-genera.json) stay: they belong to the
edition's specimens.
"""
import json
import os
import shutil
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from layout import write_manifest  # noqa: E402
from refresh import link  # noqa: E402

FILES = ("places.json", "accumulation.json")
LEADS = ("leads.json", "lead-studies.json")  # both or neither: a line of one belongs to the same line of the other


def add(edition, places, target):
    """Makes the new edition in the folder `target`, whose name is the edition's."""
    if os.path.exists(target):
        sys.exit(f"{target} exists")
    edition, target = os.path.realpath(edition), os.path.abspath(target)
    new = {}
    leads = [name for name in LEADS if os.path.exists(f"{places}/{name}")]
    if len(leads) == 1:
        sys.exit(f"{places} has only one of {' and '.join(LEADS)}; nothing changed")
    for name in (*FILES, *leads):
        with open(f"{places}/{name}") as f:
            new[name] = json.load(f)
    if not new["places.json"].get("sites") or not new["accumulation.json"].get("ITS2", {}).get("soil"):
        sys.exit(f"{places} does not hold the data the Places page reads; nothing changed")
    with open(f"{edition}/pages/places.json") as f:
        if json.load(f).get("names") != new["places.json"]["names"]:
            sys.exit("the states and provinces are in another order than the edition has; nothing changed")
    if leads:
        said, found = new["leads.json"], new["lead-studies.json"]
        names = new["places.json"]["names"]
        whole = {s[1] for s in new["places.json"].get("states", []) if s[0] == s[1]}  # countries, after the states and without an outline
        if [p[0] for p in said["places"][:len(names)]] != names or len(said["paths"]) != len(names) or not {p[0] for p in said["places"][len(names):]} <= whole:
            sys.exit("leads.json has other places than places.json; nothing changed")
        if [line[11] for line in said["leads"]] != [len(line) // 2 for line in found["leads"]]:
            sys.exit("leads.json and lead-studies.json were not made together; nothing changed")
    with open(f"{edition}/manifest.json") as f:
        old = json.load(f)
    with tempfile.TemporaryDirectory(dir=os.path.dirname(target), prefix=".place-data-") as work:
        made = f"{work}/edition"
        link(edition, made)
        for name in new:
            if os.path.exists(f"{made}/pages/{name}"):
                os.remove(f"{made}/pages/{name}")  # a hard link to the old edition's: never write into it
            shutil.copyfile(f"{places}/{name}", f"{made}/pages/{name}")
            os.chmod(f"{made}/pages/{name}", 0o644)
        write_manifest(made, os.path.basename(target), old["counts"], old["checks"], old.get("catalog", old["edition"]), old.get("specimens"), old.get("changes_after"), edition)
        os.rename(made, target)
    print(f"made {target}")


if __name__ == "__main__":
    if len(sys.argv) != 4:
        sys.exit(__doc__)
    add(*sys.argv[1:])
