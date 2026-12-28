"""Make RUN/reads.json for wells.py from the sorted wells of an old run: one FASTQ file for each well, as the lab's sorting program wrote them.

  python sorted_wells.py Run075 WELLS DOWNLOADS RUN --sorting "specimux, 2025-02-10"

WELLS      the folder with the files, named like ONT03.43-C06-iNat123456789.fastq: plate 3, place 43. More than one with --also. Subfolders are not read
DOWNLOADS  sequences.fasta.gz, names.tsv.gz and links.tsv.gz of MycoMap.org's nightly files (site/edition/voucher_files.py)

The files are used as they are. Which specimen a well holds is what MycoMap.org says today for that run, plate and place, because names and wells were
corrected since the run was sorted. The runs are matched by number (site/edition/carryover.py). Only where MycoMap.org has nothing for a place does the
number in the file's name count, and only if that specimen is public and nowhere else in the run. Any other well is read without a specimen, so that
strays from it can still be told, and nothing of it is shown.

The file names can hold people's initials and private specimens, so reads.json is not for publishing.
"""
import argparse
import csv
import gzip
import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

sys.path.append(str(Path(__file__).parent.parent / "site/edition"))
from carryover import run_of  # noqa: E402

NAME = re.compile(r"(?:sample_)?ONT0*(\d+)\.0*(\d+)-([A-H]\d\d)-+(.*)\.fastq(?:\.gz)?", re.I)
PLACES = 96


def table(path):
    with gzip.open(path, "rt", newline="") as f:
        yield from csv.DictReader(f, delimiter="\t", quoting=csv.QUOTE_NONE)


def bases_of(path, wanted):
    out, name = defaultdict(list), None
    with gzip.open(path, "rt") as f:
        for line in f:
            if line.startswith(">"):
                name = line[1:].split()[0].removeprefix("lcl|")
            elif name in wanted:
                out[name].append(line.strip().upper())
    return {name: "".join(parts) for name, parts in out.items()}


def files_in(folders):
    """({(plate, place): [(path, the number in its name)]}, names that are not one well's)"""
    wells, odd = defaultdict(list), []
    for folder in folders:
        for path in sorted(p for p in Path(folder).iterdir() if p.is_file() and re.search(r"\.fastq(\.gz)?$", p.name)):
            found = NAME.fullmatch(path.name)
            if not found or "_ONT" in found[4] or not 1 <= int(found[2]) <= PLACES:  # some files join the names of several wells
                odd.append(path.name)
                continue
            number = re.search(r"iNat[ _-]?(\d+)", found[4], re.I)
            wells[found[1], found[2]].append((path, f"inat:{number[1]}" if number else ""))
    return wells, odd


def main(run, folders, downloads, sorting):
    links = [r for r in table(f"{downloads}/links.tsv.gz") if r["observation"]]
    at, in_run = defaultdict(set), set()
    for r in links:
        if run_of(r["run_name"]) == run_of(run):
            in_run.add(r["observation"])
            if r["plate"] and r["well"]:
                at[r["plate"].lstrip("0"), r["well"].lstrip("0")].add(r["observation"])
    public = {r["observation"] for r in links}
    files, odd = files_in(folders)
    wells, said = [], Counter(files=sum(map(len, files.values())), not_one_well=len(odd))
    for place, held in sorted(files.items(), key=lambda w: (int(w[0][0]), int(w[0][1]))):
        named = {o for _, o in held if o}
        if len(at[place]) == 1:
            observation, = at[place]
            said["specimen from MycoMap.org"] += 1
            said["another one in the file's name"] += bool(named) and observation.startswith("inat:") and observation not in named
        elif not at[place] and len(named) == 1 and named <= public - in_run:
            observation, = named
            said["specimen from the file's name"] += 1
        else:
            observation = ""
            said["two specimens at one place" if at[place] else "no public specimen"] += 1
        wells.append({"plate": place[0], "well": place[1], "kind": "specimen", "observation": observation, "reads": [{"name": p.name, "url": p.resolve().as_uri(), "size": p.stat().st_size} for p, _ in held]})
    of = {w["observation"] for w in wells if w["observation"]}
    mine = {r["mm_id"]: r for r in links if r["observation"] in of}
    about = {r["mm_id"]: r for r in table(f"{downloads}/names.tsv.gz") if r["mm_id"] in mine}
    bases = bases_of(f"{downloads}/sequences.fasta.gz", about.keys())
    sequences, numbers = [], defaultdict(list)
    for name in sorted(about.keys() & bases.keys(), key=lambda m: int(m.removeprefix("MM"))):
        r, i = mine[name], int(name.removeprefix("MM"))
        numbers[r["observation"]].append(i)
        sequences.append({"id": i, "observation": r["observation"], "record_read": about[name]["record_read"] or None, "flags": [f.strip() for f in about[name]["flags"].split(",") if f.strip()],
                          "run": r["run_name"], "plate": r["plate"], "well": r["well"], "bases": bases[name], "fastq": []})
    for w in wells:
        w["sequences"] = numbers.get(w["observation"], [])
    return {"run": run, "reads_from": "whole wells", "sorting": sorting, "sequences": sequences, "wells": wells}, said, odd


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    for x in ("run", "wells", "downloads", "out"):
        p.add_argument(x)
    p.add_argument("--also", action="append", default=[], help="another folder of wells of the same run")
    p.add_argument("--sorting", required=True, help="which program sorted the wells, and when")
    a = p.parse_args()
    made, said, odd = main(a.run, [a.wells, *a.also], a.downloads, a.sorting)
    Path(a.out).mkdir(parents=True, exist_ok=True)
    (Path(a.out) / "reads.json").write_text(json.dumps(made))
    for k, n in said.items():
        print(f"{k}: {n:,}")
    print(f"{len(made['sequences']):,} public sequences of {len({w['observation'] for w in made['wells']} - {''}):,} specimens")
