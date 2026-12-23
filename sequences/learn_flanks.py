"""Learn boundary flanks from pyitsx output.

  python learn_flanks.py --out flanks.tsv READS.fa=REGIONS.tsv [READS.fa=REGIONS.tsv ...]

REGIONS.tsv comes from `pyitsx delimit --mode best --format tsv`. Boundaries that pyitsx took from a single 5.8S
anchor are ignored, because then the same anchor closes both spacers and one of them is really 5.8S.

  python learn_flanks.py --out new.tsv --extend flanks.tsv --date 2026-12-23 READS.fa=REGIONS.tsv [...]

copies flanks.tsv and adds flanks it lacks, marked with the date, so that no existing cut moves (see boundaries.py). Give it
reads the old list could not finish, and some that it could: a flank that also turns up elsewhere in those is dropped.
"""
import argparse
import csv
from collections import Counter, defaultdict

from boundaries import BEFORE, K, ORDER, load
from common import reverse_complement

MIN_GENE_SUPPORT = 5
MIN_SUPPORT = 2        # distinct reads that must show a flank
REACH = range(4, 41, 4)  # how far inside the gene an anchor may sit
MIN_ANCHOR_SUPPORT = 5
MIN_ANCHOR_SHARE = 0.95
MAX_SHIFT = 6
MAX_MISMATCH = {True: 3, False: 1}     # same cut, moved cut
MIN_ADDED_SUPPORT = 5
MAX_STRAY_SHARE = 0.02   # of an added flank's appearances, how many may be away from its boundary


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


def gene_pieces(s, row, genes, spacers):
    """Count 16-base pieces inside trusted genes, and note every piece seen inside a spacer."""
    cuts = trusted_cuts(row)
    a, b, c, d = (cuts.get(x) for x in ORDER)
    inside = {"SSU": (0, a), "LSU": (d, len(s))}
    if b is not None and c is not None:
        inside["5.8S"] = (b, c)
    for gene, (start, end) in inside.items():
        if start is not None and end is not None:
            genes[gene].update({s[i:i + K] for i in range(start, end - K + 1)})
    for start, end in ((a, b), (c, d)):
        if start is not None and end is not None:
            spacers.update(s[i:i + K] for i in range(start, end - K + 1))


def window(s, cut, boundary, reach=0):
    start = cut - K - reach if boundary in BEFORE else cut + reach
    w = s[start:start + K] if start >= 0 else ""
    return w if len(w) == K and not set(w) - set("ACGT") else None


def collect(pairs):
    counts, genes, spacers, cuts = defaultdict(Counter), defaultdict(Counter), Counter(), []
    for pair in pairs:
        fasta, regions = pair.split("=")
        seqs = read_fasta(fasta)
        with open(regions) as f:
            for row in csv.DictReader(f, delimiter="\t"):
                if row["chimeric"] == "True" or row["strand"] not in "+-":
                    continue
                s = seqs[row["seq_id"]]
                s = reverse_complement(s) if row["strand"] == "-" else s
                gene_pieces(s, row, genes, spacers)
                for boundary, cut in trusted_cuts(row).items():
                    if flank := window(s, cut, boundary):
                        counts[boundary][flank] += 1
                        cuts.append((s, boundary, cut, flank))
    for gene in genes:
        genes[gene] = {x: n for x, n in genes[gene].items() if n >= MIN_GENE_SUPPORT and x not in spacers}
    return counts, genes, cuts


def anchors(cuts, snapped):
    """{(boundary, piece): (reach, support)} for pieces that nearly always sit at one distance from the snapped cut."""
    seen = defaultdict(Counter)
    for s, boundary, cut, flank in cuts:
        if flank in snapped[boundary]:
            cut += snapped[boundary][flank][0]
            for reach in range(REACH[0] - 3, REACH[-1] + 1):
                if w := window(s, cut, boundary, reach):
                    seen[boundary, w][reach] += 1
    out = {}
    for key, c in seen.items():
        (reach, n), total = c.most_common(1)[0], sum(c.values())
        if reach in REACH and total >= MIN_ANCHOR_SUPPORT and n / total >= MIN_ANCHOR_SHARE:
            out[key] = (reach, n)
    return out


def appearances(s, cuts, candidates):
    """(boundary, flank, whether it sits at its boundary) for every candidate on either strand of an oriented read."""
    for strand, text in ((1, s), (-1, reverse_complement(s))):
        for i in range(len(text) - K + 1):
            for boundary in candidates.get(text[i:i + K], ()):
                cut = i + (K if boundary in BEFORE else 0)
                if strand == 1 and boundary in cuts:
                    yield boundary, text[i:i + K], abs(cut - cuts[boundary]) <= MAX_SHIFT
                elif strand == -1 or any((ORDER.index(b) < ORDER.index(boundary)) != (x < cut) for b, x in cuts.items()):
                    yield boundary, text[i:i + K], False


def extend(old, reads):
    """{(boundary, flank): (shift, support)} for flanks the old list lacks. reads: [(oriented read, trusted cuts)]."""
    counts = defaultdict(Counter)
    for s, cuts in reads:
        for boundary, cut in cuts.items():
            flank = window(s, cut, boundary)
            if flank and flank not in old.known and flank not in old.near:
                counts[boundary][flank] += 1
    candidates = defaultdict(list)
    for boundary in ORDER:
        for flank, n in counts[boundary].items():
            if n >= MIN_ADDED_SUPPORT:
                candidates[flank].append(boundary)
    right, stray = Counter(), Counter()
    for s, cuts in reads:
        if cuts:
            for boundary, flank, at_boundary in appearances(s, cuts, candidates):
                (right if at_boundary else stray)[boundary, flank] += 1
    out = {}
    for boundary in ORDER:
        references = [(flank, shift) for support, flank, shift in
                      sorted(((n, f, x) for f, hits in old.known.items() for b, x, n in hits if b == boundary), reverse=True)]
        for flank, n in sorted(counts[boundary].items(), key=lambda x: (-x[1], x[0])):
            key = boundary, flank
            if boundary not in candidates.get(flank, ()) or stray[key] > MAX_STRAY_SHARE * (stray[key] + right[key]):
                continue
            near = [(m, abs(d), i, shift - d) for i, (m, d, shift) in
                    enumerate((*offset(flank, r, boundary), shift) for r, shift in references) if m <= MAX_MISMATCH[d == 0]]
            out[key] = (min(near)[3] if near else 0, n)
            references.append((flank, out[key][0]))
    return out


def oriented_reads(pairs):
    for pair in pairs:
        fasta, regions = pair.split("=")
        seqs = read_fasta(fasta)
        with open(regions) as f:
            for row in csv.DictReader(f, delimiter="\t"):
                if row["chimeric"] != "True" and row["strand"] in ("+", "-"):
                    s = seqs[row["seq_id"]]
                    yield (reverse_complement(s) if row["strand"] == "-" else s), trusted_cuts(row)


def write_extended(old_path, date, added, out):
    with open(old_path) as f:
        rows = list(csv.DictReader(f, delimiter="\t"))
    with open(out, "w") as f:
        f.write("boundary\tflank\treach\tshift\tsupport\tadded\n")
        for r in rows:
            f.write("\t".join((r["boundary"], r["flank"], r["reach"], r["shift"], r["support"], r.get("added") or "")) + "\n")
        for (boundary, flank), (shift, support) in added.items():
            f.write(f"{boundary}\t{flank}\t0\t{shift}\t{support}\t{date}\n")


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--out", required=True)
    p.add_argument("--extend")
    p.add_argument("--date")
    p.add_argument("pairs", nargs="+")
    a = p.parse_args()
    if a.extend:
        if not a.date:
            p.error("--extend needs --date")
        write_extended(a.extend, a.date, extend(load(a.extend), list(oriented_reads(a.pairs))), a.out)
        return
    counts, genes, cuts = collect(a.pairs)
    snapped = {b: snap({x: n for x, n in counts[b].items() if n >= MIN_SUPPORT}, b) for b in ORDER}
    with open(a.out, "w") as f:
        f.write("boundary\tflank\treach\tshift\tsupport\n")
        for boundary in ORDER:
            for flank, (shift, support) in snapped[boundary].items():
                f.write(f"{boundary}\t{flank}\t0\t{shift}\t{support}\n")
        for (boundary, piece), (reach, support) in sorted(anchors(cuts, snapped).items()):
            f.write(f"{boundary}\t{piece}\t{reach}\t0\t{support}\n")
        for gene in ("SSU", "5.8S", "LSU"):
            for piece, support in sorted(genes[gene].items(), key=lambda x: (-x[1], x[0])):
                f.write(f"{gene}\t{piece}\t0\t0\t{support}\n")


if __name__ == "__main__":
    main()
