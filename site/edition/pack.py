"""The same edition with search files that take half the memory. For editions built before the index was packed (search/src/packed.rs).

    python pack.py EDITION NEW [--jobs 2]

The new edition shares every other file with the old one, which does not change. Sequences keep their numbers, and `its-search pack` compares
every entry before it writes a file. A job takes up to 4 GB of memory. A server from before the packed index cannot open the new edition, so install the program first.
"""
import argparse
import glob
import json
import os
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from build import prepare_vouchers  # noqa: E402
from layout import write_manifest  # noqa: E402
from refresh import link  # noqa: E402

OLD = b"ITSSEG01"


def pack(edition, target, jobs=2):
    """Makes the new edition in the folder `target`, whose name is the edition's."""
    if os.path.exists(target):
        sys.exit(f"{target} exists")
    edition, target = os.path.realpath(edition), os.path.abspath(target)
    with open(f"{edition}/manifest.json") as f:
        old = json.load(f)
    files = []
    for path in sorted(glob.glob(f"{edition}/*.seg")):
        with open(path, "rb") as f:
            if f.read(8) == OLD:
                files.append(os.path.basename(path))
    if not files:
        sys.exit("the search files are packed already; nothing changed")
    with tempfile.TemporaryDirectory(dir=os.path.dirname(target), prefix=".pack-") as work:
        made = f"{work}/edition"
        link(edition, made)

        def one(name):
            os.remove(f"{made}/{name}")  # a hard link to the old edition's
            subprocess.run([prepare_vouchers.TOOL, "pack", f"{edition}/{name}", f"{made}/{name}"], check=True)

        with ThreadPoolExecutor(jobs) as pool:
            list(pool.map(one, files))
        write_manifest(made, os.path.basename(target), old["counts"], old["checks"], old.get("catalog", old["edition"]), old.get("specimens"), old.get("changes_after"), edition)
        os.rename(made, target)
    size = [sum(os.path.getsize(p) for p in glob.glob(f"{e}/*.seg")) / 1e9 for e in (edition, target)]
    print(f"made {target}: {len(files)} files packed, search files from {size[0]:.1f} to {size[1]:.1f} GB")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("edition")
    p.add_argument("new")
    p.add_argument("--jobs", type=int, default=2)
    a = p.parse_args()
    pack(a.edition, a.new, a.jobs)
