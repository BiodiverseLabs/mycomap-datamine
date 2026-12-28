"""Splits the search files of a finished edition over shelves, so that what is rarely wanted can stay on the server's disk.

  python shelves.py EDITION NEW [--jobs 4]

EDITION  the folder of an edition, with everything else added already (one_sample.py comes before this)
NEW      the edition this makes: hard links to all that stays the same

samples.ITS1.3.seg becomes samples.ITS1.3.main.seg and samples.ITS1.3.likely_errors.seg, each with a .places file that says which sequences it
holds. Every sequence is on one shelf and keeps its number, so nothing else in the edition changes (search/src/shelves.rs). DATAMINE_ON_DISK in the
server's settings says which shelves are left on the disk and searched only when someone asks. With "none" the site answers as if nothing were
split. 18S and 28S have no likely errors, so their files stay as they are.

Each job holds one file and what it makes of it in memory, about 12 GB for one of 1.1 GB.
"""
import argparse
import concurrent.futures
import json
import os
import re
import sqlite3
import struct
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import build  # noqa: E402
from layout import write_manifest  # noqa: E402
from one_sample import FILE  # noqa: E402
from refresh import link  # noqa: E402

# The first holds what isn't on another. The names are part of the files' names, of the setting and of the API's options.
# The last one is for an edition that says the likely groups of its sequences (groups.py): what is likely a plant, an animal or other life that
# isn't a fungus. What is unclear stays on the first, and a likely error is on its own shelf whatever it is.
SHELVES = ["main", "likely_errors", "other"]
FUNGUS = 1  # as groups.py numbers them: 0 is unclear, and what is above 1 isn't a fungus
WHOLE = re.compile(r"samples\.(ITS[12])(?:\.(\d+))?\.seg")


def flagged(edition, manifest, region, part):
    """The places in one search file of the sequences that are flagged as likely errors."""
    asked = [("datamine.sqlite", "likely_error")] + ([(FILE, "one_likely_error")] if FILE in manifest["files"] else [])
    for name, table in asked:
        db = sqlite3.connect(f"file:{edition}/{name}?immutable=1", uri=True)
        yield from (n for (n,) in db.execute(f"select number - ? from {table} where region = ? and number >= ? and number < ?",
                                             (part * build.PART, region, part * build.PART, (part + 1) * build.PART)))
        db.close()


def split(edition, manifest, shelves, name, out):
    region, part = WHOLE.fullmatch(name).groups()
    with open(f"{edition}/{name}", "rb") as f:
        length = struct.unpack("<8xQ", f.read(16))[0]
    shelf_of = bytearray(length)
    if len(shelves) > 2:
        with open(f"{edition}/{name}.groups", "rb") as f:
            shelf_of = bytearray(f.read().translate(bytes(2 if group > FUNGUS else 0 for group in range(256))))
        if len(shelf_of) != length:
            sys.exit(f"{name}.groups is for another file")
    for at in flagged(edition, manifest, int(region[-1]), int(part or 0)):
        shelf_of[at] = 1
    done = subprocess.run([build.prepare_vouchers.TOOL, "split", f"{edition}/{name}", ",".join(shelves), f"{out}/{name.removesuffix('.seg')}"], input=bytes(shelf_of), stdout=subprocess.PIPE, check=True)
    held = {shelf: int(n) for shelf, n in (line.split("\t") for line in done.stdout.decode().splitlines())}
    if held != {shelf: shelf_of.count(i) for i, shelf in enumerate(shelves)}:
        sys.exit(f"{name} was split into {held}")
    return name, held


def main(edition, target, jobs=4):
    if os.path.exists(target):
        sys.exit(f"{target} exists")
    edition, target = os.path.realpath(edition), os.path.abspath(target)
    with open(f"{edition}/manifest.json") as f:
        old = json.load(f)
    if old.get("shelves"):
        sys.exit("that edition is split already: use the one it was made from")
    db = sqlite3.connect(f"file:{edition}/datamine.sqlite?immutable=1", uri=True)
    if not db.execute("select 1 from sqlite_master where name = 'likely_error'").fetchone():
        sys.exit("the edition does not say which sequences are likely errors")
    db.close()
    names = [n for n in old["files"] if WHOLE.fullmatch(n)]
    shelves = SHELVES if "pages/likely-groups.json" in old["files"] else SHELVES[:2]
    if len(shelves) > 2 and (without := [n for n in names if f"{n}.groups" not in old["files"]]):
        sys.exit(f"groups.py has not been run for {', '.join(without)}")
    with tempfile.TemporaryDirectory(dir=os.path.dirname(target), prefix=".shelves-") as work:
        made = f"{work}/edition"
        link(edition, made)
        for name in names:
            os.remove(f"{made}/{name}")
        with concurrent.futures.ThreadPoolExecutor(jobs) as pool:
            for name, held in pool.map(lambda n: split(edition, old, shelves, n, made), names):
                print(name, *(f"{shelf} {n:,}" for shelf, n in held.items()), flush=True)
        write_manifest(made, os.path.basename(target), old["counts"], old["checks"], old.get("catalog", old["edition"]), old.get("specimens"), old.get("changes_after"), edition, shelves)
        os.rename(made, target)
    print(f"made {target}")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("edition")
    p.add_argument("new")
    p.add_argument("--jobs", type=int, default=4)
    a = p.parse_args()
    main(a.edition, a.new, a.jobs)
