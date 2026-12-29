"""Do a run's original files come from the sort that gave its sequences? Some runs were sorted into wells more than once, and an older sort may be the one that was kept.

    DATAMINE_KEY=... python same_sort.py 29,30 [--each 4]

MycoMap.org keeps the reads that each saved sequence was made from. This draws a few wells of each plate and looks for those reads, by their names, in the
well's original file. In the final sort they are all there. In another sort some are missing, or are in other wells. Prints one JSON object for each run:

    fits      yes: every plate has at least 99% of the reads. doubtful: every plate has 90%. no: some plate has fewer. unknown: a plate had nothing to compare
    plates    {plate: [wells compared, reads looked for, reads found, reads in the original files]}
    sequences_without_reads    wells of the list that have sequences and no original file
    reads_without_sequences    wells that have an original file and no public sequence

It can't tell a sort that let the same reads in and more besides, such as one that allowed more errors in the barcodes.
"""
import argparse
import json
import os
import random
import sys
import tempfile
import urllib.request
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path[:0] = [str(Path(__file__).parent)]
import new_runs  # noqa: E402
import wells  # noqa: E402

FITS, DOUBTFUL = 0.99, 0.90


def names_in(path):
    """The names of a file's reads."""
    heads = (r[0][1:].split() for r in wells.records(str(path)) if r and wells.MARKER not in r[0])
    return {h[0] for h in heads if h}


def get(url):
    with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "datamine-server"}), timeout=120) as r:
        return r.read()


def saved_reads(site, sequence, folder):
    """The names of the reads that a public sequence was made from."""
    names = set()
    for i, file in enumerate(json.loads(get(f"{site}/api/sequences/{sequence}/fastq"))["files"]):
        path = Path(folder) / f"{sequence}_{i}.fastq"
        path.write_bytes(get(site + file["downloadUrl"]))
        names |= names_in(path)
    return names


def draw(entry, each, seed=1):
    by = defaultdict(list)
    for w in entry["wells"]:
        if w.get("reads") and w.get("sequences"):
            by[str(w["plate"])].append(w)
    chance = random.Random(seed)
    return [w for plate in sorted(by) for w in chance.sample(by[plate], min(each, len(by[plate])))]


def verdict(plates, expected):
    shares = [found / wanted for _, wanted, found, _ in plates.values() if wanted]
    if shares and min(shares) < DOUBTFUL:
        return "no"
    if not shares or len(shares) < expected:
        return "unknown"
    return "yes" if min(shares) >= FITS else "doubtful"


def check(entry, each=4, site=new_runs.SITE):
    def one(well):
        with tempfile.TemporaryDirectory() as folder:
            held = set().union(*(names_in(wells.fetch_one(folder, f)) for f in well["reads"]))
            saved = saved_reads(site, max(well["sequences"]), folder)
        return str(well["plate"]), len(saved), len(saved & held), len(held)
    plates = {}
    with ThreadPoolExecutor(2) as ex:
        for plate, wanted, found, held in ex.map(one, draw(entry, each)):
            plates[plate] = [a + b for a, b in zip(plates.get(plate, [0] * 4), (1, wanted, found, held))]
    listed = entry["wells"]
    return {"run": entry["id"], "name": entry["name"], "version": entry["version"], "fits": verdict(plates, len({str(w["plate"]) for w in listed if w.get("reads")})),
            "wanted": sum(p[1] for p in plates.values()), "found": sum(p[2] for p in plates.values()), "plates": plates,
            "sequences_without_reads": sum(bool(w.get("sequences")) and not w.get("reads") for w in listed),
            "reads_without_sequences": sum(bool(w.get("reads")) and not w.get("sequences") for w in listed)}


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("runs", help="numbers on MycoMap.org, with commas between them")
    p.add_argument("--each", type=int, default=4, help="wells of each plate")
    p.add_argument("--site", default=new_runs.SITE)
    a = p.parse_args()
    for run in a.runs.split(","):
        entry = new_runs.ask(a.site, int(run), os.environ.get("DATAMINE_KEY", ""))
        if not entry:
            print(json.dumps({"run": int(run), "fits": "unknown", "why": "MycoMap.org did not answer"}), flush=True)
            continue
        print(json.dumps(check(entry, a.each, a.site)), flush=True)
