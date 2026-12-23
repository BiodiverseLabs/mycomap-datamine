"""Learn the flanks of the 18S and 28S windows from reference sequences.

  python learn_windows.py --yeast yeast.fa --references loci.fa [--reads uncut.fa] --out windows.tsv

yeast.fa holds the two yeast genes named in windows.py, 18S first, both in the gene's direction. loci.fa comes from
loci/references.py: names hold d:SSU or d:LSU. Each window's start and end is carried from yeast to every reference by lining up the
bases around it, and the 16 bases on each side are listed if two references share them. A flank that also turns up elsewhere in the
references is dropped.

uncut.fa holds reads that an earlier list could not cut, from groups the references lack; names begin with SSU or LSU. Their flanks
need more support, because reads can hold errors.
"""
import argparse
import re
from collections import Counter, defaultdict

import edlib

from boundaries import Flanks, K
from common import reverse_complement
from windows import NAMES, ORDER, WINDOWS

# Bases of yeast lined up on each side of a boundary. Outside the windows the genes are more alike. Where a read stops sooner after a
# window, the shorter stretches are tried
OUTSIDE, INSIDE = (60, 30, 18), 10
MOST_EDITS = {60: 22, 30: 7, 18: 3}
MIN_SUPPORT = 2          # references that must show a flank
MIN_READS = 10           # or distinct reads
MAX_STRAY_SHARE = 0.1
SLIDES = (1, 2, 3, 4)
NEAR = 8                 # a flank this close to where the alignment has it is in its place
GENES = ("18S", "28S")

# The primers of 28S_AGF, AGF-LSU-EnvS: GCGTTTRRCACCASTGTTGTT, and GTCAACATCCTAAGYGTAGGTA on the other strand. Few references hold these
# sites, so every reading of the 16 bases next to the window is listed.
CODES = {"R": "AG", "S": "CG"}
PRIMERS = {("28S_AGF", 0): ("TRRCACCASTGTTGTT", K), ("28S_AGF", 1): ("TACCTACRCTTAGGAT", 0)}


def readings(s):
    out = [""]
    for c in s:
        out = [x + base for x in out for base in CODES.get(c, c)]
    return out


def fasta(path):
    name = None
    with open(path) as f:
        for line in f:
            if line[0] == ">":
                if name:
                    yield name, "".join(parts).upper()
                name, parts = line[1:].strip(), []
            else:
                parts.append(line.strip())
    if name:
        yield name, "".join(parts).upper()


def carry(yeast, position, is_end, s):
    """(place in s of a boundary on yeast, bases that agree less three for each edit), or None if the surroundings differ too much."""
    for outside in OUTSIDE:
        before, after = (INSIDE, outside) if is_end else (outside, INSIDE)
        low = max(0, position - before)
        around = yeast[low:position + after]            # cut short where the gene ends, and then fewer edits are allowed
        found = edlib.align(around, s, mode="HW", task="path", k=MOST_EDITS[outside] * len(around) // (outside + INSIDE))
        if found["editDistance"] >= 0:
            first, last = found["locations"][0]
            if outside == OUTSIDE[0] or (len(s) - last if is_end else first) <= OUTSIDE[0] - outside:
                break
    else:
        return None
    i, j = low, found["locations"][0][0]
    for n, op in re.findall(r"(\d+)(.)", found["cigar"]):
        for _ in range(int(n)):
            if i == position and op in "=X":
                return j, len(around) - 3 * found["editDistance"]
            i += op in "=XI"
            j += op in "=XD"
    return None


def fits(b, j, at):
    """Whether boundary b can lie at j, given the boundaries whose places are known."""
    i = ORDER.index(b)
    return all(at[c] is None or (at[c] <= j + NEAR if ORDER.index(c) < i else j <= at[c] + NEAR) for c in at if c != b)


def place(yeast, boundaries, s):
    """The strand of s that fits yeast better, and where the boundaries lie on it: the best set that keeps their order."""
    options = []
    for t in (s, reverse_complement(s)):
        best = [(0, None, None)]                # (agreement, places so far, last place)
        for b in boundaries:
            found = carry(yeast[WINDOWS[b[0]][0]], WINDOWS[b[0]][1 + b[1]], b[1], t)
            if found:
                j, score = found
                before = max((x for x in best if x[2] is None or x[2] <= j), key=lambda x: x[0])
                best.append((before[0] + max(score, 1), (before[1] or ()) + ((b, j),), j))
        options.append((max(best, key=lambda x: x[0]), t))
    (_, places, _), t = max(options, key=lambda x: x[0][0])
    return t, {b: None for b in boundaries} | dict(places or ())


def settled(support):
    """support: {(boundary, flank, shift): times seen}. Where the alignments put a boundary a few bases apart in the same bases, only the
    commonest place is kept, so that the same bases are always cut in one place."""
    beside = defaultdict(list)
    for (b, flank, shift), n in support.items():
        for d in SLIDES:
            beside[b, shift, d, flank[:-d]].append((n, flank))
            beside[b, shift, -d, flank[d:]].append((n, flank))
    return {(b, flank, shift): n for (b, flank, shift), n in support.items()
            if not any(other > (n, flank) for d in SLIDES
                       for other in beside.get((b, shift, d, flank[d:]), []) + beside.get((b, shift, -d, flank[:-d]), []))}


def learn(yeast, references, reads=()):
    """yeast: {gene: sequence}; references: sequences; reads: [(gene, sequence)]. Returns [(boundary, flank, shift, support)]."""
    learned = [b for b in ORDER if b not in PRIMERS]
    placed, counts, in_reads = [], Counter(), Counter()
    # A reference of one gene often runs into the next, so look for every boundary. A read holds one gene
    for n, (gene, s) in enumerate([*((None, s) for s in references), *reads]):
        t, at = place(yeast, [b for b in learned if gene in (None, WINDOWS[b[0]][0])], s)
        for b, j in at.items():
            if j is not None:
                for flank, shift in ((t[max(0, j - K):j], K), (t[j:j + K], 0)):
                    if len(flank) == K and set(flank) <= set("ACGT"):
                        (counts if n < len(references) else in_reads)[b, flank, shift] += 1
        if n < len(references):
            placed.append((t, at))
    listed = defaultdict(list)
    enough = {hit: counts[hit] + in_reads[hit] for hit in counts | in_reads if counts[hit] >= MIN_SUPPORT or in_reads[hit] >= MIN_READS}
    for (b, flank, shift), n in settled(enough).items():
        listed[flank].append((b, shift, n))
    # A flank must not turn up where its boundary cannot be, itself or one base away
    near = Flanks({flank: [(b, shift, n) for b, shift, n in hits] for flank, hits in listed.items()}).near
    where = defaultdict(set)
    for flank, hits in listed.items():
        for other in [flank, *(flank[:i] + c + flank[i + 1:] for i in range(K) for c in "ACGT")]:
            if other == flank or other in near:
                where[other] |= {(b, flank, shift) for b, shift, _ in hits}
    right, stray = Counter(), Counter()
    for t, at in placed:
        for s, here in ((t, True), (reverse_complement(t), False)):
            for i in range(len(s) - K + 1):
                for hit in where.get(s[i:i + K], ()):
                    b, _, shift = hit
                    if not here or not (fits(b, i + shift, at) if at[b] is None else abs(i + shift - at[b]) <= NEAR):
                        stray[hit] += 1
                    else:
                        right[hit] += 1
    out = [(b, flank, shift, n) for flank, hits in listed.items() for b, shift, n in hits
           if stray[b, flank, shift] <= MAX_STRAY_SHARE * (right[b, flank, shift] + stray[b, flank, shift])]
    out += [(b, flank, shift, 1) for b, (primer, shift) in PRIMERS.items() for flank in readings(primer)]
    return sorted(out, key=lambda x: (ORDER.index(x[0]), -x[2], -x[3], x[1]))


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    for name in ("yeast", "references", "out"):
        p.add_argument(f"--{name}", required=True)
    p.add_argument("--reads")
    a = p.parse_args()
    yeast = dict(zip(GENES, (s for _, s in fasta(a.yeast))))
    references = [s for name, s in fasta(a.references) if "d:SSU," in name or "d:LSU," in name]
    references += yeast.values()             # whole genes, where a flank that is stray in a far part shows
    reads = [({"SSU": "18S", "LSU": "28S"}[name[:3]], s) for name, s in fasta(a.reads)] if a.reads else []
    rows = learn(yeast, references, reads)
    with open(a.out, "w") as f:
        f.write("boundary\tflank\tshift\tsupport\n")
        for b, flank, shift, n in rows:
            f.write(f"{NAMES[b]}\t{flank}\t{shift}\t{n}\n")
    print(f"{len(references):,} references, {len(rows):,} flanks:", dict(Counter(NAMES[r[0]] for r in rows)))


if __name__ == "__main__":
    main()
