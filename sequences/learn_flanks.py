"""Learn boundary flanks from pyitsx output.

  python learn_flanks.py --out flanks.tsv READS.fa=REGIONS.tsv [READS.fa=REGIONS.tsv ...]

REGIONS.tsv comes from `pyitsx delimit --mode best --format tsv`. Boundaries that pyitsx took from a single 5.8S
anchor are ignored, because then the same anchor closes both spacers and one of them is really 5.8S.
"""
import argparse
import csv
from collections import Counter, defaultdict

from boundaries import BEFORE, K, ORDER
from common import reverse_complement

MIN_SUPPORT = 2        # distinct reads that must show a flank
MAX_SHIFT = 6
MAX_MISMATCH = {True: 3, False: 1}     # same cut, moved cut


def span(x):
    return None if x == "-" else tuple(map(int, x.split("-")))


def trusted_cuts(row):
    g = {k: span(row[k]) for k in ("SSU", "ITS1", "5.8S", "ITS2", "LSU")}
    cuts = {}
    if g["SSU"] and g["ITS1"]:
        cuts["ssu_end"] = g["ITS1"][0] - 1
    if g["5.8S"] and 140 <= g["5.8S"][1] - g["5.8S"][0] + 1 <= 175:
        if g["ITS1"]:
            cuts["s58_start"] = g["5.8S"][0] - 1
        if g["ITS2"]:
            cuts["s58_end"] = g["ITS2"][0] - 1
    if g["ITS2"] and g["LSU"]:
        cuts["lsu_start"] = g["LSU"][0] - 1
    return cuts


def offset(flank, reference, boundary):
    """(mismatches, d): flank is the reference window moved d bases to the right."""
    best = None
    for d in range(-MAX_SHIFT, MAX_SHIFT + 1):
        a, b = (flank[:K - d], reference[d:]) if d >= 0 else (flank[-d:], reference[:K + d])
        mismatches = sum(x != y for x, y in zip(a, b))
        score = (4 * mismatches + abs(d), abs(d), d)
        if best is None or score < best[0]:
            best = (score, mismatches, d)
    return best[1], best[2]


def snap(counts, boundary):
    """Give flanks similar to a commoner one the same cut: {flank: (shift, support)}."""
    references, out = [], {}
    for flank, support in sorted(counts.items(), key=lambda x: (-x[1], x[0])):
        near = [(m, abs(d), i, d) for i, (m, d) in enumerate(offset(flank, r, boundary) for r in references)]
        near = [x for x in near if x[0] <= MAX_MISMATCH[x[3] == 0]]
        if near:
            out[flank] = (-min(near)[3], support)
        else:
            references.append(flank)
            out[flank] = (0, support)
    return out


def read_fasta(path):
    seqs, name = {}, None
    with open(path) as f:
        for line in f:
            if line.startswith(">"):
                name = line[1:].split()[0]
                seqs[name] = ""
            else:
                seqs[name] += line.strip().upper()
    return seqs


def collect(pairs):
    counts = defaultdict(Counter)
    for pair in pairs:
        fasta, regions = pair.split("=")
        seqs = read_fasta(fasta)
        with open(regions) as f:
            for row in csv.DictReader(f, delimiter="\t"):
                if row["chimeric"] == "True" or row["strand"] not in "+-":
                    continue
                s = seqs[row["seq_id"]]
                s = reverse_complement(s) if row["strand"] == "-" else s
                for boundary, cut in trusted_cuts(row).items():
                    flank = s[cut - K:cut] if boundary in BEFORE else s[cut:cut + K]
                    if cut >= 0 and len(flank) == K and not set(flank) - set("ACGT"):
                        counts[boundary][flank] += 1
    return counts


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--out", required=True)
    p.add_argument("pairs", nargs="+")
    a = p.parse_args()
    counts = collect(a.pairs)
    with open(a.out, "w") as f:
        f.write("boundary\tflank\tshift\tsupport\n")
        for boundary in ORDER:
            known = {x: n for x, n in counts[boundary].items() if n >= MIN_SUPPORT}
            for flank, (shift, support) in snap(known, boundary).items():
                f.write(f"{boundary}\t{flank}\t{shift}\t{support}\n")


if __name__ == "__main__":
    main()
