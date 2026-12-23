"""Find runs that hold many samples pooled together, each marked by a barcode before the primer.

  python find_pooled.py 'reads/*.parquet' > pooled.csv

The archive lists such a run as one sample. Reads are saved untrimmed, so the barcodes are still
there. A run is reported when at least 4 different prefixes of one length sit before the same primer
and together make up most of the reads that have a prefix, with none holding more than half.
Random bases and spacers added by some protocols fail this: they spread over too many prefixes,
or over several lengths, or the prefixes differ only at a few random bases beside a fixed spacer. Tuned on the 318 pilot runs, where every run found came from a study with
three or fewer runs, so only such studies need checking.
"""
import argparse
import collections
import re
import sys

from boundaries import load
from common import reverse_complement

PRIMERS = {
    "ITS1F": "CTTGGTCATTTAGAGGAAGTAA", "ITS5": "GGAAGTAAAAGTCGTAACAAGG", "ITS1": "TCCGTAGGTGAACCTGCGG",
    "ITS9F": "GAACGCAGCRAAIIGYGA", "ITS2": "GCTGCGTTCTTCATCGATGC", "ITS3": "GCATCGATGAAGAACGCAGC",
    "ITS7": "GTGARTCATCGAATCTTTG", "gITS7": "GTGARTCATCGARTCTTTG", "ITS86F": "GTGAATCATCGAATCTTTGAA",
    "ITS4": "TCCTCCGCTTATTGATATGC",
}
CODES = {"R": "[AG]", "Y": "[CT]", "I": "[ACGT]"}
PATTERNS = [(name, len(p), re.compile("".join(CODES.get(c, c) for c in p[-13:]))) for name, p in PRIMERS.items()]
SHORTEST, LONGEST = 4, 24   # bases a barcode may have, with any sequencing key before it
MIN_BARCODES = 4
MIN_READS = 200
MIN_VARIED = 4              # bases at which the barcodes of a run must differ. Fewer are random bases, as in AAAAA + NNN


def prefix(end):
    """(primer, bases before it) for the outermost primer near the start of a read end."""
    found = []
    for name, length, pattern in PATTERNS:
        m = pattern.search(end[:75])
        if m and m.end() >= length:
            found.append((m.end() - length, -length, name))
    if not found:
        return None
    start, _, name = min(found)
    return name, end[:start]


def count_prefixes(rows):
    """rows of (sequence, copies, both_ends) -> reads, and reads per prefix for each primer."""
    total, by_primer = 0, collections.defaultdict(collections.Counter)
    for sequence, copies, both_ends in rows:
        total += copies
        for end in (sequence[:75], reverse_complement(sequence[-75:]) if both_ends else None):
            hit = prefix(end) if end else None
            if hit and SHORTEST <= len(hit[1]) <= LONGEST:
                by_primer[hit[0]][hit[1]] += copies
    return total, by_primer


def is_gene(before, primer, gene_pieces):
    """The bases before an internal primer are often the rRNA gene itself, read through."""
    bases = "".join({"R": "A", "Y": "C", "I": "T"}.get(c, c) for c in PRIMERS[primer])
    text, k = before + bases, len(before)
    return any(text[i:i + 16] in gene_pieces for i in range(max(0, k - 14), max(0, k - 3)))


def barcodes(total, prefixes, primer, gene_pieces):
    """The barcodes before one primer as (list, share of prefixed reads, share of all reads), or None."""
    prefixes = {p: v for p, v in prefixes.items() if not is_gene(p, primer, gene_pieces)}
    n = sum(prefixes.values())
    if n < max(MIN_READS, 0.1 * total):
        return None
    top = sorted(((v, p) for p, v in prefixes.items() if v >= 0.004 * n), reverse=True)
    if not top:
        return None
    lengths = collections.Counter()
    for v, p in top:
        lengths[len(p)] += v
    length = lengths.most_common(1)[0][0]
    keep = []
    for v, p in top:
        # a rare prefix one base from a common one is a misread barcode
        if len(p) == length and not any(v < 0.1 * w and sum(a != b for a, b in zip(p, q)) <= 1 for w, q in keep):
            keep.append((v, p))
    share = sum(v for v, _ in keep) / n
    if len(keep) < MIN_BARCODES or share < 0.6 or keep[0][0] > 0.5 * n:
        return None
    if sum(len(set(column)) > 1 for column in zip(*(p for _, p in keep))) < min(MIN_VARIED, length):
        return None
    return [p for _, p in keep], share, n / total


def main():
    import duckdb
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("reads", help="reads files, as a DuckDB glob")
    ap.add_argument("--runs", nargs="*", help="check only these runs")
    ap.add_argument("--flanks", default=__file__.replace("find_pooled.py", "flanks-2026-12-22.tsv"))
    a = ap.parse_args()
    pieces = set().union(*load(a.flanks).genes.values())
    pieces |= {reverse_complement(p) for p in pieces}
    con = duckdb.connect()
    runs = a.runs or [r for r, in con.execute("select distinct run from read_parquet(?) order by 1", [a.reads]).fetchall()]
    print("run,primer,barcodes,share_of_prefixed,share_of_reads,sequences")
    for run in runs:
        rows = con.execute("select sequence, copies, kind in ('joined', 'single') from read_parquet(?) "
                           "where run = ? and kind <> 'r2'", [a.reads, run]).fetchall()
        total, by_primer = count_prefixes(rows)
        for primer, prefixes in sorted(by_primer.items()):
            hit = barcodes(total, prefixes, primer, pieces)
            if hit:
                print(run, primer, len(hit[0]), round(hit[1], 2), round(hit[2], 2), " ".join(hit[0]), sep=",")
                sys.stdout.flush()


if __name__ == "__main__":
    main()
