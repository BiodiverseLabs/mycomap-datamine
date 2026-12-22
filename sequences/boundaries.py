"""Find ITS boundaries from exact 16-base flanks, so the same DNA is always cut at the same base.

A flank is the 16 conserved bases beside a boundary: before the cut for the ends of SSU and 5.8S, after it for
the starts of 5.8S and LSU. flanks.tsv lists the known ones: boundary, flank, shift, support. shift moves the
cut to where the commonest similar flank has it. learn_flanks.py makes the file.
"""
import csv
from collections import namedtuple

from common import reverse_complement

K = 16
ORDER = ("ssu_end", "s58_start", "s58_end", "lsu_start")
BEFORE = {"ssu_end", "s58_end"}
S58_LENGTH = (130, 185)
MIN_REGION = 40
Placement = namedtuple("Placement", "status reversed cuts")


def load(path):
    flanks = {}
    with open(path) as f:
        for r in csv.DictReader(f, delimiter="\t"):
            flanks.setdefault(r["flank"], []).append((r["boundary"], int(r["shift"]), int(r["support"])))
    return flanks


def find_cuts(s, flanks):
    best = {}
    for i in range(len(s) - K + 1):
        for boundary, shift, support in flanks.get(s[i:i + K], ()):
            cut = i + (K if boundary in BEFORE else 0) + shift
            if 0 <= cut <= len(s) and support > best.get(boundary, (0,))[0]:
                best[boundary] = (support, cut)
    return {b: c for b, (_, c) in best.items()}


def consistent(cuts):
    found = [cuts[b] for b in ORDER if b in cuts]
    if found != sorted(found):
        return False
    if "s58_start" in cuts and "s58_end" in cuts:
        return S58_LENGTH[0] <= cuts["s58_end"] - cuts["s58_start"] <= S58_LENGTH[1]
    return True


def place(s, flanks):
    """Placement of a read as stored; cuts refer to its reverse complement when reversed is True."""
    forward, backward = find_cuts(s, flanks), find_cuts(reverse_complement(s), flanks)
    if len(forward) == len(backward) and forward:
        return Placement("conflict", None, {})
    rev = len(backward) > len(forward)
    cuts = backward if rev else forward
    if not cuts:
        return Placement("unplaced", None, {})
    if not consistent(cuts):
        return Placement("conflict", rev, {})
    missed = any("missed" in (left, right) for _, _, _, left, right in regions(len(s), cuts))
    return Placement("incomplete" if missed else "placed", rev, cuts)


def regions(n, cuts):
    """(region, start, end, left_edge, right_edge) of each ITS piece in an oriented read of n bases."""
    a, b, c, d = (cuts.get(x) for x in ORDER)
    out = []

    def add(name, start, end, left, right):
        if end - start >= MIN_REGION:
            out.append((name, start, end, left, right))

    if a is not None and b is not None:
        add("ITS1", a, b, "closed", "closed")
    elif b is not None:
        add("ITS1", 0, b, "open", "closed")
    elif a is not None and c is None and d is None:
        add("ITS1", a, n, "closed", "open")
    elif a is not None:                                    # 5.8S start must lie between, but was not recognised
        add("ITS1", a, c if c is not None else d, "closed", "missed")
    if c is not None and d is not None:
        add("ITS2", c, d, "closed", "closed")
    elif c is not None:
        add("ITS2", c, n, "closed", "open")
    elif d is not None:
        start = b if b is not None else a if a is not None else 0
        add("ITS2", start, d, "missed" if (a is not None or b is not None) else "open", "closed")
    if a is not None and d is not None:
        add("ITS", a, d, "closed", "closed")
    return out
