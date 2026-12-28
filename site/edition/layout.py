"""How an edition is laid out on the disk, shared by build.py and refresh.py."""
import datetime
import hashlib
import json
import os
import shutil


def checksum(path):
    with open(path, "rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def write_manifest(out, name, counts, checks, catalog=None, specimens=None, changes_after=None, old=None, shelves=None):
    """`catalog` is the date of the weekly catalog release the studies come from, if they come from one, and `specimens` that of
    the nightly files from MycoMap.org that the specimens come from. `changes_after` is the place in MycoMap.org's list of changed
    sequences that those files go up to (follow_changes.py). `old` is the edition this one was made from: a file that is a hard
    link to one there keeps the checksum it has there, because reading tens of gigabytes again takes minutes. `shelves` are the names
    that shelves.py split the search files by. An edition made from one that has them keeps them."""
    files, known = {}, {}
    if old:
        with open(f"{old}/manifest.json") as f:
            before = json.load(f)
        known, shelves = before["files"], shelves or before.get("shelves")
    for folder, _, names in os.walk(out):
        for n in names:
            path = os.path.join(folder, n)
            if (rel := os.path.relpath(path, out)) != "manifest.json":
                shared = rel in known and os.path.exists(f"{old}/{rel}") and os.path.samefile(path, f"{old}/{rel}")
                files[rel] = known[rel] if shared else {"bytes": os.path.getsize(path), "sha256": checksum(path)}
    manifest = {"edition": name, "format": 1, "made": datetime.datetime.now(datetime.UTC).strftime("%Y-%m-%d"), "counts": counts, "checks": checks, "files": dict(sorted(files.items()))}
    if shelves:
        manifest["shelves"] = shelves
    if catalog:
        manifest["catalog"] = catalog
    if specimens:
        manifest["specimens"] = specimens
    if changes_after:
        manifest["changes_after"] = changes_after
    with open(f"{out}/manifest.json", "w") as f:
        json.dump(manifest, f, indent=1)


def place_catalog(made, out):
    """Puts what catalog.py wrote where the site looks for it."""
    # Editions of 2026-12-26 to 28 have the likely groups of sequences (groups.py) in groups.json, which is the catalog's.
    if os.path.exists(f"{out}/pages/groups.json"):
        with open(f"{out}/pages/groups.json") as f:
            if "names" in json.load(f):
                os.rename(f"{out}/pages/groups.json", f"{out}/pages/likely-groups.json")
    for n in sorted(os.listdir(made)):
        target = f"{out}/{'pages' if n.endswith('.json') else 'downloads'}/{n}"
        if os.path.exists(target):
            os.remove(target)  # it may be a hard link to an older edition's file
        shutil.copy(f"{made}/{n}", target)
