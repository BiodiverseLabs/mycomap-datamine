"""What the raw reads of a run's specimens hold: their own variants, other organisms, and likely errors. Nothing is dropped.

  python wells.py fetch RUN                                       # RUN/reads.json says which files belong to which specimen
  python wells.py cut RUN --flanks flanks.tsv [--jobs 8]          # cleans each specimen's reads the way the eDNA pools are cleaned
  python wells.py sort RUN --flanks flanks.tsv [--jobs 8]
  python wells.py name RUN --references FOLDER --near NEAR         # as for the pools: see ../uploads/names.py

RUN/reads.json, made from MycoMap.org's lists of sequences and runs:

    {"run": "Run167", "reads_from": "saved" or "whole wells",
     "sequences": [{"id", "observation", "record_read", "flags": [], "trashed": false, "plate", "well", "bases", "fastq": [{"name", "url", "size", "md5"}]}],
     "wells": [{"plate", "well", "kind", "observation", "reads": [{"name", "url", "size", "md5"}]}]}       # only for whole wells

With saved reads, all files of one specimen are read together, and a read that is in two of them counts once.
With whole wells, each well is on its own, empty wells and controls included.

sort writes, in RUN:

    finds.parquet   each different whole ITS1 or ITS2 of a well, however few reads it has
    links.parquet   each ITS1 and ITS2 that one read holds
    wells.parquet   each well: its reads, how many had few enough errors, and whether its variants could be found

name writes names.parquet, with a tentative name and a likely group for each sequence that is not the specimen's own and was read 3 times or more.
A name never goes to the DM number or to the specimen.

`belongs` says whose a sequence is, by its distance from the specimen's validated sequence:
    own         within 3%: a variant of the specimen
    other       over 10%: another organism, found with the specimen
    unclear     in between. It may be a close relative, or two sequences joined, so it is in neither count
    unsorted    the well has no validated sequence of this region to compare with

`standing` says how good the evidence is within the well:
    kept        cleaning kept it, and it is not close to a much commoner sequence. Only these count
    doubtful    cleaning kept it, but it is within 2 bases of a sequence 5 times as common: a likely error until another specimen has it
    error       read 3 times or more, and cleaning took it for an error of another sequence
    joined      it looks like two sequences of the well, joined during PCR
    few         read once or twice, or in a well too noisy to clean

Reads of one well turn up in others, mostly on the same plate or at the same place on another plate. A find says:
    stray_of      the other specimens of the run that have exactly this as their validated sequence, or as the commonest one of their well, whatever it is
    carryover     it is the validated sequence of one that shares a plate, or a place on another plate, with this well, so it most likely came from there. The run's files and report keep
                  such a find, but it is not listed as found with the specimen. A specimen's own variant is never called carryover, nor is DNA in many wells
                  that this can't explain, such as a mold that is everywhere: see ../site/edition/carryover.py
    in_wells      how many other wells of the run have it 3 times or more without its being their own
    in_controls   how many empty wells and controls of the run have it
"""
import argparse
import gzip
import hashlib
import json
import os
import re
import sys
import time
import urllib.request
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from multiprocessing import get_context
from pathlib import Path

import duckdb
import edlib
import pandas as pd

sys.path[:0] = [str(Path(__file__).parent.parent / folder) for folder in ("uploads", "sequences", "chimeras")]
import boundaries  # noqa: E402
import consensus  # noqa: E402
import derive  # noqa: E402
import names  # noqa: E402
import nanopore  # noqa: E402
import process  # noqa: E402
from common import reverse_complement, write_table  # noqa: E402

sys.path += [str(Path(__file__).parent.parent / folder) for folder in ("site/edition", "edition")]  # last, because it has a names.py too. A release has it as edition
from carryover import near, wide  # noqa: E402

OWN, OTHER = 0.03, 0.10
REPEATED = 3
NEAR, COMMONER = 2, 5
MARKER = "CLUSTER_BOUNDARY"             # a record in many files of 2026 that is not a read
SOMETHING_ELSE = {"wrong", "contaminant"}
# The bases that a mixed letter of a consensus may stand for
MIXED = [(letter, base) for letter, bases in dict(R="AG", Y="CT", S="CG", W="AT", K="GT", M="AC", B="CGT", D="AGT", H="ACT", V="ACG", N="ACGT").items() for base in bases]
FINDS = "well observation region sequence reads used belongs standing differs error_of in_consensus stray_of carryover in_wells in_controls".split()
LINKS = "well observation its1 its2 reads".split()
WELLS = "well observation plate position kind files reads its1_whole its2_whole its1_status its2_status its1_error its2_error".split()


# ------------------------------------------------------------------------------------------------ fetch

def fetch_one(folder, file):
    """Gets a file from its storage address, unless it is here already with the right size."""
    path = f"{folder}/{local_name(file)}"
    if os.path.exists(path):
        return path
    for wait in (2, 10, 60, None):
        try:
            with urllib.request.urlopen(urllib.request.Request(file["url"], headers={"User-Agent": "datamine"}), timeout=120) as r:
                data = r.read()
            if file.get("size") not in (None, len(data)):
                raise OSError(f"{file['name']} has {len(data)} bytes, not {file['size']}")
            if file.get("md5") and hashlib.md5(data).hexdigest() != file["md5"]:
                raise OSError(f"{file['name']} does not match its checksum")
            break
        except OSError:
            if wait is None:
                raise
            time.sleep(wait)
    with open(f"{path}.part", "wb") as f:
        f.write(data)
    os.replace(f"{path}.part", path)
    return path


def local_name(file):
    """Two sequences may have files of one name, so the address decides. A signed address changes, but not what comes before its question mark."""
    return hashlib.sha256(file["url"].split("?")[0].encode()).hexdigest()[:24] + (".fastq.gz" if file["name"].endswith(".gz") else ".fastq")


def files_of(info):
    return [f for w in wells_of(info) for f in w["files"]]


def fetch(run, jobs):
    folder = Path(run) / "files"
    folder.mkdir(exist_ok=True)
    files = files_of(json.loads((Path(run) / "reads.json").read_text()))
    with ThreadPoolExecutor(jobs) as ex:
        list(ex.map(lambda f: fetch_one(folder, f), files))
    print(f"{len(files)} files")


# ------------------------------------------------------------------------------------------------ cut

def wells_of(info):
    """[{well, observation, plate, position, kind, sequences, files}], sequences being the numbers of its public ones. A saved file on the wrong specimen or in the Trash is not read as that specimen's."""
    if info["reads_from"] == "whole wells":
        return [dict(well=f"W{i:04}", observation=w.get("observation") or "", plate=str(w["plate"]), position=w["well"], kind=w["kind"], sequences=w.get("sequences") or [], files=w["reads"])
                for i, w in enumerate(info["wells"], 1) if w.get("reads")]
    by = defaultdict(list)
    for s in info["sequences"]:
        if s["observation"] and s["fastq"] and not s.get("trashed") and "wrong" not in s["flags"]:
            by[s["observation"]].append(s)
    out = []
    for i, (observation, held) in enumerate(sorted(by.items()), 1):
        files = {f["url"]: f for s in held for f in s["fastq"]}
        places = {(str(s.get("plate") or ""), s.get("well") or "") for s in held}
        plate, position = places.pop() if len(places) == 1 else ("", "")
        out.append(dict(well=f"W{i:04}", observation=observation, plate=plate, position=position, kind="specimen", sequences=[s["id"] for s in held], files=list(files.values())))
    return out


def records(path):
    """(head, bases, quality) of each record of a FASTQ file, and None for each place where lines are missing or mixed up, as when two programs wrote to
    it at once: Run162 has 3 such files of 1,920. Reading goes on at the next line from which a whole record follows."""
    with (gzip.open if path.endswith(".gz") else open)(path, "rt") as f:
        lines = [line.rstrip("\r\n") for line in f]

    def fits(i):
        return i + 3 < len(lines) and lines[i].startswith("@") and lines[i + 2].startswith("+") and len(lines[i + 1]) == len(lines[i + 3]) and re.fullmatch("[A-Za-z]*", lines[i + 1])
    i, lost = 0, False
    while i < len(lines):
        if fits(i):
            yield lines[i], lines[i + 1], lines[i + 3]
            i, lost = i + 4, False
        else:
            if not lost and lines[i]:
                yield None
                lost = True
            i += 1


# The sort can put one read into two wells at the same place, if their plate barcodes are much alike. In 16 runs of 2026, 99.6% of such reads resembled the
# other reads of the well on the first plate of these pairs, and 0.4% those of the second (/specimens/README.md).
HOME = {("4", "10"), ("11", "6")}


def in_two_wells(wells):
    """{the name of a read that lies in more than one well: the well it is read in, or None}, wells being [(plate, place, paths)]."""
    first, twice = {}, {}
    for i, (_, _, paths) in enumerate(wells):
        for path in paths:
            for found in records(path):
                name = found and MARKER not in found[0] and found[0][1:].split()[:1]
                if name and first.setdefault(name[0], i) != i:
                    twice.setdefault(name[0], {first[name[0]]}).add(i)

    def home(held):
        for a in held if len(held) == 2 else ():
            (b,) = held - {a}
            if (wells[a][0], wells[b][0]) in HOME and wells[a][1] == wells[b][1]:
                return a
    return {name: home(held) for name, held in twice.items()}


def together(paths, out, leave=frozenset()):
    """One FASTQ of several, each read once and without the marker, and without the reads named in leave. Returns the number of reads, and of damaged places."""
    seen, damaged = set(), 0
    with open(out, "w") as o:
        for path in paths:
            good, broken = 0, 0
            for found in records(path):
                if not found:
                    broken += 1
                    continue
                good += 1
                head, bases, quality = found
                name = head[1:].split()[0] if head[1:].split() else ""
                if MARKER in head or not bases or name and (name in seen or name in leave):
                    continue
                seen.add(name)
                o.write(f"@{name}\n{bases}\n+\n{quality}\n")
            if broken and not good:
                raise ValueError(f"{path} is not a FASTQ file")
            damaged += broken
    return len(seen), damaged


def cut(run, flanks, jobs, apart=False):
    """With apart, a read that lies in the files of two wells is read in one of them only (HOME), or in neither if nothing says whose it is."""
    run = Path(run)
    wells = wells_of(json.loads((run / "reads.json").read_text()))
    for folder in ("fastq", "runs"):
        (run / folder).mkdir(exist_ok=True)
    tasks = []
    twice = in_two_wells([(w["plate"], w["position"], [f"{run}/files/{local_name(f)}" for f in w["files"]]) for w in wells]) if apart else {}
    if twice:
        print(f"{len(twice)} reads lie in more than one well. {sum(i is None for i in twice.values())} are read in none, the others in one")
    for i, w in enumerate(wells):
        leave = {name for name, home in twice.items() if home != i}
        w["reads"], w["damaged"] = together([f"{run}/files/{local_name(f)}" for f in w["files"]], f"{run}/fastq/{w['well']}.fastq", leave)
        w["files"] = len(w["files"])
        if w["reads"]:
            tasks.append((w["well"], f"{run}/fastq/{w['well']}.fastq", f"{run}/runs", str(flanks)))
    if damaged := [w for w in wells if w["damaged"]]:
        print(f"{len(damaged)} wells have damaged files, and are read around {sum(w['damaged'] for w in damaged)} places")
    (run / "wells.json").write_text(json.dumps({"flanks": Path(flanks).stem, "wells": wells, "in_two_wells": len(twice), "read_in_none": sum(i is None for i in twice.values())}))
    tasks.sort(key=lambda t: -os.path.getsize(t[1]))
    with ProcessPoolExecutor(jobs, mp_context=get_context("spawn")) as ex:
        for n, _ in enumerate(ex.map(process.cut_well, tasks), 1):
            if n % 200 == 0 or n == len(tasks):
                print(f"{n} of {len(tasks)} wells cut", flush=True)


# ------------------------------------------------------------------------------------------------ sort

def distance(a, b):
    """The share of bases that differ. A mixed letter of a consensus agrees with each base it stands for."""
    return edlib.align(a, b, additionalEqualities=MIXED)["editDistance"] / max(len(a), len(b))


def commoner(sequence, reads, counts):
    """The commonest sequence that this one may be an error of: within NEAR bases, and COMMONER times as common."""
    for other, n in counts.most_common():
        if n < COMMONER * reads:
            return ""
        if other != sequence and abs(len(other) - len(sequence)) <= NEAR and edlib.align(sequence, other, k=NEAR)["editDistance"] >= 0:
            return other
    return ""


def sort_well(task):
    """(finds, links, reads with few errors by region) of a well. own: {region: validated sequences}, held: {region: all its public consensus sequences}.
    The finds have the columns up to in_consensus: the others need the whole run."""
    run, well, observation, own, held, flanks_path = task
    flanks = derive.flank_list(flanks_path, os.stat(flanks_path).st_mtime_ns)[1]
    reads, pieces, kept = process.pieces_of_well(run, well, flanks)
    counts, by_read = {r: Counter() for r in process.REGIONS}, defaultdict(dict)
    for p in pieces:
        no, region, sequence, *_, error, copies = p
        if process.whole(p) and process.usable(p) and error <= consensus.READ_ERROR:
            counts[region][sequence] += copies
            by_read[no][region] = sequence
    finds = []
    for region in process.REGIONS:
        members = {s: len(nos) for s, nos in kept[region]}
        found = list(members.items())
        fused = {found[i][0] for i in nanopore.fused_calls(found)} if len(found) > 2 else set()
        for sequence in sorted(set(counts[region]) | set(members), key=lambda s: (-counts[region][s], s)):
            n = counts[region][sequence]
            differs = min((distance(sequence, s) for s in own.get(region, ())), default=None)
            belongs = "unsorted" if differs is None else "own" if differs <= OWN else "other" if differs > OTHER else "unclear"
            error_of = commoner(sequence, n, counts[region])
            standing = "joined" if sequence in fused else "doubtful" if sequence in members and error_of else "kept" if sequence in members else \
                "error" if n >= REPEATED and members else "few"
            finds.append((well, observation, region, sequence, n, members.get(sequence, 0), belongs, standing, differs, error_of if standing in ("doubtful", "error") else "",
                          sequence in held.get(region, ())))
    links = Counter()
    for no, has in by_read.items():
        if len(has) == 2:
            links[has["ITS1"], has["ITS2"]] += reads[no][0]
    return finds, [(well, observation, *pair, n) for pair, n in links.items()], {r: sum(counts[r].values()) for r in counts}


def cut_consensus(sequences, flanks):
    """{(id, region): bases} for every whole piece of the consensus sequences. They have no qualities, and may hold mixed letters."""
    out = {}
    for s in sequences:
        bases = re.sub("[^A-Z]", "", (s.get("bases") or "").upper())
        if not bases:
            continue
        p = boundaries.place(bases, flanks)
        oriented = reverse_complement(bases) if p.reversed else bases
        for region, i, j, left, right in boundaries.regions(oriented, p.cuts, flanks) if p.cuts else ():
            if region in process.REGIONS and left == right == "closed":
                out[s["id"], region] = oriented[i:j]
    return out


def places_of(info):
    """{specimen: {(plate, place on it)}} of all its wells in the run."""
    out = defaultdict(set)
    for w in info["wells"] if info["reads_from"] == "whole wells" else info["sequences"]:
        if w.get("observation") and w.get("plate") and w.get("well"):
            out[w["observation"]].add((str(w["plate"]), w["well"]))
    return out


def with_strays(finds, wells, mains, places):
    """The finds with the columns that say where else in the run a sequence is. mains: {(region, sequence): the specimens it is the validated sequence of}."""
    wells = {w["well"]: w for w in wells}
    tops, sources, seen = defaultdict(int), defaultdict(set), defaultdict(set)
    for well, _, region, _, reads, _, _, standing, *_ in finds:
        if standing == "kept":
            tops[well, region] = max(tops[well, region], reads)
    for key, specimens in mains.items():
        sources[key] |= specimens
    for well, observation, region, sequence, reads, _, belongs, standing, *_ in finds:
        if observation and standing == "kept" and reads == tops[well, region]:
            sources[region, sequence].add(observation)
        if reads >= REPEATED and belongs != "own":
            seen[region, sequence].add(well)

    def at(well):
        w = wells[well]
        return w["observation"], places.get(w["observation"]) or {(w["plate"], w["position"])}
    there = {key: {o: places.get(o, set()) for o in found} for key, found in mains.items()}
    everywhere = {key for key, among in seen.items() if wide([at(w) for w in among], there.get(key, {}))}
    out = []
    for find in finds:
        well, observation, region, sequence, reads, _, belongs, standing = find[:8]
        strays, others = sources[region, sequence] - {observation}, seen[region, sequence] - {well}
        # Without a validated sequence, a well's commonest DNA may well be the specimen itself.
        itself = belongs == "own" or belongs == "unsorted" and standing == "kept" and reads == tops[well, region]
        carryover = not itself and (region, sequence) not in everywhere and near(*at(well), there.get((region, sequence), {}))
        out.append((*find, ",".join(sorted(strays)), carryover, len(others), sum(wells[w]["kind"] not in ("specimen", "edna") for w in others)))
    return out


def sort(run, flanks, jobs):
    run = Path(run)
    info, made = json.loads((run / "reads.json").read_text()), json.loads((run / "wells.json").read_text())
    if made["flanks"] != Path(flanks).stem:
        raise SystemExit(f"the run was cut with {made['flanks']}")
    public = [s for s in info["sequences"] if not s.get("trashed")]
    pieces = cut_consensus(public, derive.flank_list(str(flanks), os.stat(flanks).st_mtime_ns)[1])
    own, held, mains = defaultdict(lambda: defaultdict(set)), defaultdict(lambda: defaultdict(set)), defaultdict(set)
    for s in public:
        for region in process.REGIONS:
            if bases := pieces.get((s["id"], region)):
                held[s["observation"]][region].add(bases)
                if s["record_read"] in ("main", "second") and not SOMETHING_ELSE & set(s["flags"]):
                    own[s["observation"]][region].add(bases)
                    if s["record_read"] == "main":
                        mains[region, bases].add(s["observation"])
    wells = [w for w in made["wells"] if os.path.exists(f"{run}/runs/{w['well']}.consensus_run.parquet")]
    tasks = [(str(run), w["well"], w["observation"], dict(own[w["observation"]]), dict(held[w["observation"]]), str(flanks)) for w in wells]
    finds, links, rows = [], [], []
    with ProcessPoolExecutor(jobs, mp_context=get_context("spawn")) as ex:
        for w, (f, l, whole) in zip(wells, ex.map(sort_well, tasks, chunksize=4)):
            finds += f
            links += l
            status = dict((r, (s, e)) for r, s, e in duckdb.execute(f"select region::varchar, status::varchar, read_error from '{run}/runs/{w['well']}.consensus_run.parquet'").fetchall())
            one, two = (status.get(r, ("", None)) for r in process.REGIONS)
            rows.append((w["well"], w["observation"], w["plate"], w["position"], w["kind"], w["files"], w["reads"], whole["ITS1"], whole["ITS2"], one[0], two[0], one[1], two[1]))
    finds = with_strays(finds, wells, mains, places_of(info))
    con = duckdb.connect()
    for name, table, columns in (("finds", finds, FINDS), ("links", links, LINKS), ("wells", rows, WELLS)):
        con.register(name, pd.DataFrame(table, columns=columns))
        write_table(con, name, f"{run}/{name}.parquet")
    return con.execute("select belongs, standing, count(*), sum(reads)::int from finds where not in_consensus group by all order by all").fetchall()


def name(run, references, near):
    con = duckdb.connect()
    con.execute(f"create table asked as select distinct region, sequence from '{run}/finds.parquet' where belongs <> 'own' and (standing <> 'few' or reads >= {REPEATED}) order by all")
    references, called = names.References(references, near), {}
    for region in process.REGIONS:
        sequences = [s for s, in con.execute("select sequence from asked where region = ? order by 1", [region]).fetchall()]
        found = references.matches({str(i): s for i, s in enumerate(sequences)}, region)
        called.update({(region, s): found.get(str(i), []) for i, s in enumerate(sequences)})
    con.register("called", names.table(called))
    write_table(con, "called", f"{run}/names.parquet")
    return con.execute("select region, level, group_, count(*) from called group by all order by all").fetchall()


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("action", choices=("fetch", "cut", "sort", "name"))
    p.add_argument("run")
    p.add_argument("--flanks")
    p.add_argument("--references")
    p.add_argument("--near")
    p.add_argument("--jobs", type=int, default=os.cpu_count())
    a = p.parse_args()
    if a.action == "fetch":
        fetch(a.run, a.jobs)
    elif a.action == "name":
        if not (a.references and a.near):
            p.error("--references and --near are needed")
        for row in name(a.run, a.references, a.near):
            print(*row, sep="\t")
    elif not a.flanks:
        p.error("--flanks is needed")
    elif a.action == "cut":
        cut(a.run, a.flanks, a.jobs)
    else:
        for row in sort(a.run, a.flanks, a.jobs):
            print(*row, sep="\t")


if __name__ == "__main__":
    main()
