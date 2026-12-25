"""Learn boundary flanks for organisms the list hardly knows, from GenBank records of plants, animals and others.

  python learn_records.py RECORDS.tsv.gz [...] --fungi FUNGI.fa.gz [...] --old flanks-2026-12-23.tsv --date 2026-12-26+ --out flanks-2026-12-26.tsv

RECORDS come from ../uploads/genbank.py: accession, taxid, organism, title, sequence. pyitsx leaves many of these boundaries out, so
they are found by alignment instead. The WINDOW gene bases beside a cut that the old list makes are a template. Where the old list finds no
cut in a record, the record is cut where most of its closest templates end. The same is done for records the old list
does cut, without the templates that share their WINDOW bases. The numbers that come out at the same base are printed, and a boundary where
too few do is not learned from that group.

Every row of the old list stays as it is. New flanks get the date, so they only fill in missing boundaries (boundaries.py). FUNGI are
records of named fungi: a flank that sits inside an ITS1 or ITS2 the old list cuts from more than one of them is dropped.
"""
import argparse
import csv
import gzip
import random
from collections import Counter, defaultdict

import edlib

import boundaries
from boundaries import BEFORE, K, ORDER
from common import reverse_complement
from learn_flanks import MAX_STRAY_SHARE, appearances, window, write_extended

WINDOW = 40
TEMPLATES = 150         # for each boundary, spread over genera
MAX_EDITS = 10          # of WINDOW bases
VOTERS, MIN_SHARE = 7, 0.8
OFFSETS = range(0, 13)  # a flank this far inside the gene is learned too, so that a read error beside the cut does not lose it
PER_GENUS = 4
MIN_SUPPORT = 2
SAME_SHIFT = 0.95       # share of the records with a flank that must put the cut at the same distance from it
TRUSTED = 20, 0.9      # a boundary is learned from a group when this many test cuts, and this share of them, come out at the same base


def records(paths, most, rng):
    """At most PER_GENUS records of a genus, and at most `most` in all from each file: [(genus, sequence)]."""
    out = []
    for path in paths:
        genera = defaultdict(list)
        with gzip.open(path, "rt") as f:
            for line in f:
                _, _, organism, _, s = line.rstrip("\n").split("\t")
                if not set(s) - set("ACGT"):
                    genera[organism.split(" ")[0]].append(s)
        some = [(g, s) for g, all_ in sorted(genera.items()) for s in rng.sample(all_, min(PER_GENUS, len(all_)))]
        out += rng.sample(some, min(most, len(some)))
    return out


def beside(s, cut, boundary):
    """The WINDOW gene bases beside a cut, read away from it, so that every template starts at the cut."""
    w = s[max(cut - WINDOW, 0):cut][::-1] if boundary in BEFORE else s[cut:cut + WINDOW]
    return w if len(w) == WINDOW else None


def templates(cut, rng):
    """{boundary: [different bases beside the cut]}."""
    out = {}
    for boundary in ORDER:
        rows = sorted({w for s, cuts in cut if boundary in cuts and (w := beside(s, cuts[boundary], boundary))})
        out[boundary] = rng.sample(rows, min(TEMPLATES, len(rows)))
    return out


def vote(s, boundary, known, leave_out=None):
    """The cut that most of the closest templates agree on, or None."""
    text = s[::-1] if boundary in BEFORE else s
    found = []
    for w in known:
        if w != leave_out:
            a = edlib.align(w, text, mode="HW", task="locations", k=MAX_EDITS)
            if a["editDistance"] >= 0:
                found.append((a["editDistance"], {x or 0 for x, _ in a["locations"]}))
    found.sort(key=lambda x: x[0])
    closest = found[:VOTERS]
    if len(closest) < 3:
        return None
    votes = Counter(x for _, at in closest for x in at)
    at, n = votes.most_common(1)[0]
    if n < MIN_SHARE * len(closest):
        return None
    return len(s) - at if boundary in BEFORE else at


def learn(old, rows, rng):
    """({(boundary, flank): (shift, support)}, report) from [(genus, sequence)]."""
    placed = [(s, boundaries.place(s, old)) for _, s in rows]
    cut = [(s, p.cuts) for s, p in placed if p.cuts and not p.reversed]
    known, report = templates(cut, rng), {}
    for boundary in ORDER:
        test = [(s, c[boundary]) for s, c in cut if boundary in c and beside(s, c[boundary], boundary)]
        moves = Counter()
        for s, at in rng.sample(test, min(400, len(test))):
            got = vote(s, boundary, known[boundary], beside(s, at, boundary))
            moves["none" if got is None else got - at] += 1
        report[boundary] = moves
        answered = sum(moves.values()) - moves["none"]
        if moves[0] < TRUSTED[0] or moves[0] < TRUSTED[1] * answered:
            known[boundary] = []
    reads, counts = [], defaultdict(Counter)
    for s, p in placed:
        if p.reversed or p.status not in ("placed", "incomplete", "unplaced"):
            continue
        cuts = dict(p.cuts)
        new = {b: v for b in ORDER if b not in cuts and (v := vote(s, b, known[b])) is not None}
        if not new or not boundaries.consistent(cuts | new):
            reads.append((s, cuts))
            continue
        reads.append((s, cuts | new))
        for b, at in new.items():
            for off in OFFSETS:
                if flank := window(s, at, b, off):
                    counts[b, flank][off if b in BEFORE else -off] += 1
    candidates = defaultdict(list)
    for (b, flank), shifts in counts.items():
        n, total = max(shifts.values()), sum(shifts.values())
        if n >= MIN_SUPPORT and n >= SAME_SHIFT * total and not any(flank in t for t in (old.known, old.near, old.anchors, *(x for x, _ in old.added))):
            candidates[flank].append(b)
    candidates = {f: b for f, b in candidates.items() if len(b) == 1}
    right, stray = Counter(), Counter()
    for s, cuts in reads:
        for b, flank, at_boundary in appearances(s, cuts, candidates):
            near = at_boundary or b in cuts and flank in s[max(cuts[b] - K - OFFSETS[-1], 0):cuts[b] + K + OFFSETS[-1]]
            (right if near else stray)[b, flank] += 1
    out = {}
    for flank, (b,) in sorted(candidates.items()):
        if stray[b, flank] <= MAX_STRAY_SHARE * (right[b, flank] + stray[b, flank]):
            out[b, flank] = counts[b, flank].most_common(1)[0]
    return out, report


def inside_fungi(old, paths, flanks, most, rng):
    """The flanks that sit inside a whole ITS1 or ITS2 of two or more of the fungi."""
    seen = Counter()
    for path in paths:
        with gzip.open(path, "rt") as f:
            sequences = ["".join(r.split("\n")[1:]).upper() for r in f.read().split(">")[1:]]
        for s in rng.sample(sequences, min(most, len(sequences))):
            p = boundaries.place(s, old)
            s = reverse_complement(s) if p.reversed else s
            for name, i, j, left, right in boundaries.regions(s, p.cuts, old):
                if name != "ITS" and left == right == "closed":
                    seen.update({s[x:x + K] for x in range(i, j - K + 1)} & flanks)
    return {f for f, n in seen.items() if n > 1}


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("records", nargs="+")
    p.add_argument("--fungi", nargs="+", required=True)
    p.add_argument("--old", required=True)
    p.add_argument("--date", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--most", type=int, default=6000, help="records used from each file")
    a = p.parse_args()
    rng = random.Random(1)
    old, added = boundaries.load(a.old), {}
    for path in a.records:                       # each group by itself, so that its templates are its own
        new, report = learn(old, records([path], a.most, rng), rng)
        print(path, len(new), "flanks")
        for b, moves in report.items():
            print("  ", b, "same base", moves[0], "other", {k: n for k, n in moves.items() if k not in (0, "none")}, "no answer", moves["none"], flush=True)
        for key, (shift, n) in new.items():
            if key in added and added[key][0] != shift:
                added[key] = None
            elif key not in added or added[key]:
                added[key] = shift, n + (added[key][1] if key in added else 0)
    added = {k: v for k, v in added.items() if v}
    wrong = inside_fungi(old, a.fungi, {flank for _, flank in added}, 40000, rng)
    print(len(added), "flanks,", len(wrong), "dropped because they sit inside the ITS of fungi")
    write_extended(a.old, a.date, {k: v for k, v in added.items() if k[1] not in wrong}, a.out)


if __name__ == "__main__":
    main()
