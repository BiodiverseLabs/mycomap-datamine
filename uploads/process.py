"""Cut, clean and count the reads of a pool: every read gets one outcome.

  python process.py cut POOL SHEET FASTQ_DIR --flanks flanks.tsv [--jobs 8]     # makes POOL/runs, with a run of ../sequences for each well
  python process.py count POOL [--known known.parquet] [--others others.parquet]    # after known.py, which looks the sequences up in DataMine

count writes, in POOL:

    pieces.parquet     each different ITS1 or ITS2 piece of a well: its reads, outcome, the sequence it counts toward and notes
    reads.parquet      each different read of a well: its copies and the outcome of its best piece
    outcomes.json      reads by outcome. They add up to the reads in the files

A piece is cut at both ends ("whole") or partial. The outcomes, best first:

    kept        exactly a sequence that cleaning kept in this well
    matched     exactly a sequence that DataMine lists without a likely-error flag, however few reads it has here
    placed      a kept sequence with a few read errors
    flagged     exactly a sequence that DataMine lists as a likely error
    repeated    read twice or more in this pool, and not in DataMine
    elsewhere   read once here, and also found in another private pool (pools.py)
    partial     part of one sequence of this well or pool
    shared      part of several, so it counts toward none
    singleton   whole, read once, and not in DataMine
    unmatched   part of no sequence here
    errors      more than 3% expected errors
    short       whole, but under 80 bases, or holding letters other than A, C, G and T
    edge        a boundary of the ITS was not recognised
    joined      two ITS copies in one read
    no ITS      no boundary found. "tiny" when the read is under 150 bases

The first eight count toward a sequence, except shared.
"""
import argparse
import json
import os
import sys
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
from multiprocessing import get_context
from pathlib import Path

import duckdb
import edlib
import pandas as pd

HERE = Path(__file__).parent
sys.path[:0] = [str(HERE.parent / "sequences"), str(HERE.parent / "chimeras")]
import boundaries  # noqa: E402
import consensus  # noqa: E402
import derive  # noqa: E402
import nanopore  # noqa: E402
import sheet  # noqa: E402
import write_run  # noqa: E402
from common import reverse_complement, sequence_id, write_table  # noqa: E402

ORDER = ("kept", "matched", "placed", "flagged", "repeated", "elsewhere", "partial", "shared", "singleton", "unmatched", "errors", "short", "edge", "joined",
         "no ITS", "tiny")
COUNTED = ("kept", "matched", "placed", "flagged", "repeated", "elsewhere", "partial")
REGIONS = ("ITS1", "ITS2")
TINY = 150
PARTIAL_LENGTH, PARTIAL_EDITS = 60, 0.03     # a partial piece must be this long, and may differ from the whole one by this share
COMMONER = 50                                # a sequence one base from one with this many times its reads may be an error of it


def dm(sequence):
    return "DM" + sequence_id(sequence)[:12].upper()


# ------------------------------------------------------------------------------------------------ cut

def cut_well(task):
    name, fastq, folder, flanks = task
    if not os.path.exists(f"{folder}/{name}.consensus_run.parquet"):
        write_run.write_run(name, folder, single=fastq)
        derive.derive(name, folder, flanks)
        consensus.make(name, folder, flanks)
    return name


def fault(path):
    """What is wrong with a FASTQ file, if anything."""
    name, n = os.path.basename(path), 0
    with open(path, "rb") as f:
        while head := f.readline():
            n += 1
            bases, plus, quality = f.readline().strip(), f.readline(), f.readline().strip()
            if not head.startswith(b"@") or not plus.startswith(b"+") or len(bases) != len(quality) or not bases.isalpha() and bases:
                return f"{name}: read {n} is not in FASTQ format, or the file is incomplete."


def check(sheet_path, fastqs):
    """(wells, problems, notes) of a sheet and a folder of files."""
    files = sorted(x for x in os.listdir(fastqs) if x.lower().endswith((".fastq", ".fq")))
    wells, problems, notes = sheet.read(sheet_path, files)
    return wells, problems + [x for x in (fault(f"{fastqs}/{f}") for f in files) if x], notes


def cut(pool, sheet_path, fastqs, flanks, jobs):
    wells, problems, notes = check(sheet_path, fastqs)
    if problems:
        raise SystemExit("\n".join(problems))
    runs = Path(pool) / "runs"
    runs.mkdir(parents=True, exist_ok=True)
    rows = [dict(w._asdict(), run=f"W{i:04}") for i, w in enumerate(wells, 1)]
    (Path(pool) / "wells.json").write_text(json.dumps({"wells": rows, "notes": notes, "flanks": Path(flanks).stem}, indent=1))
    tasks = [(w["run"], f"{fastqs}/{w['file']}", str(runs), str(flanks)) for w in rows if w["file"]]
    tasks = [t for t in tasks if os.path.getsize(t[1])]
    tasks.sort(key=lambda t: -os.path.getsize(t[1]))
    with ProcessPoolExecutor(jobs, mp_context=get_context("spawn")) as ex:
        for n, _ in enumerate(ex.map(cut_well, tasks), 1):
            if n % 50 == 0 or n == len(tasks):
                print(f"{n} of {len(tasks)} wells cut", flush=True)


# ------------------------------------------------------------------------------------------------ count

def pieces_of_well(pool, run, flanks):
    """(reads, pieces, kept). reads: {read_no: (copies, status, length)}. pieces: [read_no, region, sequence, left, right, share of errors, copies],
    the errors being 0 where a file holds no real qualities.
    kept: {region: [(sequence, {read_no})]}, most reads first."""
    d, con = f"{pool}/runs/{run}", duckdb.connect()
    quality = dict(con.execute(f"select read_no, quality7 from '{d}.read_quality.parquet'").fetchall())
    reads, pieces = {}, []
    for no, s, copies, status, rev, *cuts in con.execute(f"""select read_no, sequence, copies, status, reversed, ssu_end, s58_start, s58_end, lsu_start
            from '{d}.reads.parquet' r join '{d}.placements.parquet' p using (read_no) order by read_no""").fetchall():
        cuts = {b: c for b, c in zip(boundaries.ORDER, cuts) if c is not None}
        reads[no] = copies, status, len(s)
        oriented = reverse_complement(s) if rev else s
        for region, i, j, left, right in boundaries.regions(oriented, cuts, flanks) if cuts else ():
            if region in REGIONS:
                pieces.append([no, region, oriented[i:j], left, right, derive.region_errors(quality[no], i, j, bool(rev)) / (j - i) if no in quality else 0, copies])
    kept = {r: [] for r in REGIONS}
    members = defaultdict(set)
    for region, key, no in con.execute(f"select region::varchar, sequence_key, read_no from '{d}.consensus_reads.parquet'").fetchall():
        members[region, key].add(no)
    for region, key, s in con.execute(f"select region::varchar, sequence_key, sequence from '{d}.consensus.parquet' order by reads_used desc, sequence").fetchall():
        if region in kept:
            kept[region].append((s, members[region, key]))
    return reads, pieces, kept


def whole(p):
    return p[3] == p[4] == "closed"


def usable(p):
    return len(p[2]) >= consensus.MIN_LENGTH and set(p[2]) <= set("ACGT")


class Whole:
    """The whole sequences that partial pieces are compared with, by region."""
    def __init__(self, sequences):
        self.sequences = {r: sorted(s) for r, s in sequences.items()}

    def fits(self, piece, region, left, right):
        """The sequences this piece is part of, with the fewest edits."""
        limit = best = int(PARTIAL_EDITS * len(piece))
        out = []
        for s in self.sequences.get(region, ()):
            if len(piece) > len(s) + limit:
                continue
            if left == "closed":                              # the start of the sequence: its end is free
                edits = edlib.align(piece, s, mode="SHW", k=best)["editDistance"]
            elif right == "closed":
                edits = edlib.align(piece[::-1], s[::-1], mode="SHW", k=best)["editDistance"]
            else:
                edits = edlib.align(piece, s, mode="HW", k=best)["editDistance"]
            if edits >= 0:
                if edits < best:
                    best, out = edits, []
                out.append(s)
        return out


def one_base(a, b):
    return abs(len(a) - len(b)) <= 1 and edlib.align(a, b, k=1)["editDistance"] == 1


# What every well is compared with. Set before the processes start, so that they share it: sending it with each of 3,000 wells took longer than the work.
POOL_WIDE = ({}, set(), {}, set())


def count_well(task):
    """The outcome of every piece and read of a well. POOL_WIDE has listed: {(region, sequence): flagged}; repeated: {(region, sequence)} seen twice in the pool;
    everywhere: {region: sequences kept or matched in the pool}; and elsewhere: {(region, sequence)} that other private pools hold, not as a likely error."""
    pool, run, flanks_path = task
    listed, repeated, everywhere, elsewhere = POOL_WIDE
    flanks = derive.flank_list(flanks_path, os.stat(flanks_path).st_mtime_ns)[1]
    reads, pieces, kept = pieces_of_well(pool, run, flanks)
    names = {r: {s for s, _ in kept[r]} for r in REGIONS}
    placed = {(r, no): s for r in REGIONS for s, nos in kept[r] for no in nos}
    here = {r: set(names[r]) for r in REGIONS}
    copies = Counter()
    for p in pieces:
        if whole(p) and usable(p) and p[5] <= consensus.READ_ERROR:
            copies[p[1], p[2]] += p[6]
            if listed.get((p[1], p[2])) is False:
                here[p[1]].add(p[2])
    near, far = Whole(here), Whole(everywhere)
    rows, best, fitted = Counter(), {}, {}
    for p in pieces:
        no, region, s, left, right, error, n = p
        target = ""
        if "missed" in (left, right):
            outcome = "edge"
        elif error > consensus.READ_ERROR:
            outcome = "errors"
        elif whole(p):
            if not usable(p):
                outcome = "short"
            elif s in names[region]:
                outcome, target = "kept", s
            elif listed.get((region, s)) is False:
                outcome, target = "matched", s
            elif (region, s) in repeated and not listed.get((region, s)):
                outcome, target = "repeated", s
            elif (region, no) in placed:
                outcome, target = "placed", placed[region, no]
            elif listed.get((region, s)):
                outcome, target = "flagged", s
            elif (region, s) in elsewhere:
                outcome, target = "elsewhere", s
            else:
                outcome = "singleton"
        else:
            key = region, s, left, right
            if key not in fitted:
                found = [] if len(s) < PARTIAL_LENGTH else near.fits(s, region, left, right) or far.fits(s, region, left, right)
                fitted[key] = ("partial", found[0]) if len(found) == 1 else ("shared", "") if found else ("unmatched", "")
            outcome, target = fitted[key]
        rows[region, s, left, right, outcome, target] += n
        rank = ORDER.index(outcome)
        if no not in best or rank < best[no]:
            best[no] = rank
    outcomes = []
    for no, (n, status, length) in reads.items():
        if no in best:
            outcome = ORDER[best[no]]
        elif status == "joined":
            outcome = "joined"
        else:
            outcome = "tiny" if length < TINY else "no ITS"
        outcomes.append((run, no, n, length, status, outcome))
    commonest = {r: Counter({s: copies[r, s] for s in names[r]}) for r in REGIONS}
    neighbour = {}
    for (r, s), n in copies.items():                          # may it be an error of a commoner sequence in the same well?
        if (n > 1 or listed.get((r, s)) is False or (r, s) in elsewhere) and s not in names[r]:
            for other, m in commonest[r].most_common():
                if m < COMMONER * n:
                    break
                if one_base(s, other):
                    neighbour[r, s] = other
                    break
    found = [(s, len(nos)) for r in REGIONS for s, nos in kept[r]]
    chimeras = {}
    for r in REGIONS:
        found = [(s, len(nos)) for s, nos in kept[r]]
        for i, c in nanopore.fused_calls(found).items() if len(found) > 2 else ():
            chimeras[r, found[i][0]] = f"{dm(found[c.left][0])}+{dm(found[c.right][0])}"
    return [(run, *k, n, neighbour.get(k[:2], "") if k[4] in ("matched", "repeated", "elsewhere") else "", chimeras.get((k[0], k[5]), "")) for k, n in rows.items()], outcomes


def sequences_to_look_up(pool, jobs=1):
    """{(region, sequence): reads} of every whole piece with few errors, and every kept sequence, of the pool."""
    info = json.loads((Path(pool) / "wells.json").read_text())
    runs = [w["run"] for w in info["wells"] if os.path.exists(f"{pool}/runs/{w['run']}.consensus_run.parquet")]
    out, con = Counter(), duckdb.connect()
    for run in runs:
        d = f"{pool}/runs/{run}"
        for region, s, n in con.execute(f"""select region::varchar, sequence, sum(copies)::int from '{d}.observations.parquet'
                where region::varchar in {REGIONS} and left_edge::varchar = 'closed' and right_edge::varchar = 'closed' and length(sequence) >= {consensus.MIN_LENGTH}
                    and coalesce(ee_min, 0) <= {consensus.READ_ERROR} * length(sequence) group by 1, 2""").fetchall():
            if set(s) <= set("ACGT"):
                out[region, s] += n
        for region, s in con.execute(f"select region::varchar, sequence from '{d}.consensus.parquet' where region::varchar in {REGIONS}").fetchall():
            out[region, s] += 0
    return runs, info, out


def count(pool, flanks, known, jobs, others=None):
    global POOL_WIDE
    runs, info, found = sequences_to_look_up(pool)
    if Path(flanks).stem != info["flanks"]:
        raise SystemExit(f"the pool was cut with {info['flanks']}")
    listed = {}
    if known:
        for region, s, flagged in duckdb.execute(f"select region, sequence, neighbour_copies is not null from '{known}'").fetchall():
            if (region, s) in found:
                listed[region, s] = flagged
    repeated = {k for k, n in found.items() if n > 1}
    elsewhere = set(duckdb.execute(f"select region, sequence from '{others}' where not error").fetchall()) if others else set()
    everywhere = {r: set() for r in REGIONS}
    con = duckdb.connect()
    for run in runs:
        for region, s in con.execute(f"select region::varchar, sequence from '{pool}/runs/{run}.consensus.parquet' where region::varchar in {REGIONS}").fetchall():
            everywhere[region].add(s)
    POOL_WIDE = listed, repeated, everywhere, elsewhere
    tasks = [(str(pool), run, str(flanks)) for run in runs]
    pieces, reads = [], []
    with ProcessPoolExecutor(jobs, mp_context=get_context("fork")) as ex:
        for p, r in ex.map(count_well, tasks):
            pieces += p
            reads += r
    pieces = pd.DataFrame(pieces, columns="run region sequence left_edge right_edge outcome target reads error_of chimera_of".split())
    reads = pd.DataFrame(reads, columns="run read_no copies length status outcome".split())
    for name, table in (("pieces", pieces), ("reads", reads)):
        con.register(name, table)
        write_table(con, name, f"{pool}/{name}.parquet")
    totals = reads.groupby("outcome")["copies"].sum()
    totals = {o: int(totals.get(o, 0)) for o in ORDER}
    Path(pool, "outcomes.json").write_text(json.dumps(totals, indent=1))
    return totals


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="action", required=True)
    a = sub.add_parser("cut")
    a.add_argument("pool")
    a.add_argument("sheet")
    a.add_argument("fastqs")
    a.add_argument("--check", action="store_true", help="only print what is wrong with the sheet and the files, and fail if anything is")
    b = sub.add_parser("count")
    b.add_argument("pool")
    b.add_argument("--known")
    b.add_argument("--others", help="what other private pools hold of it, from pools.py")
    for x in (a, b):
        x.add_argument("--flanks", required=True)
        x.add_argument("--jobs", type=int, default=os.cpu_count())
    a = p.parse_args()
    if a.action == "cut" and a.check:
        problems = check(a.sheet, a.fastqs)[1]
        print("\n".join(problems[:100]), end="")
        raise SystemExit(1 if problems else 0)
    if a.action == "cut":
        cut(a.pool, a.sheet, a.fastqs, a.flanks, a.jobs)
    else:
        print(json.dumps(count(a.pool, a.flanks, a.known, a.jobs, a.others)))


if __name__ == "__main__":
    main()
