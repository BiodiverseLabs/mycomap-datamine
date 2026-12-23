"""Cut 18S and 28S reads into fixed windows, so that studies reading different parts of a gene can be compared.

These genes have no natural start and end as ITS does. Each window runs between two conserved places, clear of the common primer
sites, because the bases under a primer come from the primer and not from the organism. Every window is a region of its own: never
add counts across windows, or to ITS.

windows-*.tsv lists the exact 16 bases seen on either side of each window's start and end: boundary, flank, shift, support. shift is
where the cut lies, counted from the flank's first base: 16 when the flank is before the cut, 0 when it is after it. A flank one base away is accepted too.
learn_windows.py makes the file.
"""
import csv

import boundaries
from boundaries import K, MIN_REGION, Placement
from common import reverse_complement

# Start and end on the 18S and 25S genes of yeast (NC_001144.5, 455933-457732 and 451786-455181, reverse strand), counted from 0
WINDOWS = {
    "18S_V2": ("18S", 104, 360),
    "18S_V4": ("18S", 642, 789),
    "18S_V5": ("18S", 860, 1082),
    "18S_V5S": ("18S", 1000, 1082),    # the end of V5, for studies whose reads start too late for the whole of it
    "18S_V7V8": ("18S", 1336, 1626),
    "18S_V9": ("18S", 1667, 1769),
    "28S_D1": ("28S", 110, 298),
    "28S_D2": ("28S", 423, 635),
    "28S_AGF": ("28S", 446, 596),     # between the two primers for anaerobic gut fungi, which lie inside D2. Placed on yeast only roughly
}
ORDER = [(w, end) for gene in ("18S", "28S") for _, w, end in sorted((x[1 + end], w, end) for w, x in WINDOWS.items() for end in (0, 1) if x[0] == gene)]
NAMES = {b: f"{b[0]} {('start', 'end')[b[1]]}" for b in ORDER}
RULES = 2                      # raise when the code here would place a read differently


def load(path):
    known = {}
    with open(path) as f:
        for r in csv.DictReader(f, delimiter="\t"):
            known.setdefault(r["flank"], []).append((r["boundary"], int(r["shift"]), int(r["support"])))
    return boundaries.Flanks(known)


def is_list(path):
    """Whether a flank list is one of windows rather than of ITS boundaries."""
    with open(path) as f:
        return any(line.split("\t")[0] in NAMES.values() for line in f)


def place(s, flanks):
    """Placement of a read as stored: placed, unplaced (no window in it), conflict, or joined (two copies in one read)."""
    other = reverse_complement(s)
    forward, forward_known, forward_twice = boundaries.scan(s, flanks, flanks.positions(s)[0])
    backward, backward_known, backward_twice = boundaries.scan(other, flanks, flanks.positions(other)[0])
    if forward_twice or backward_twice or (forward_known and backward_known):
        return Placement("joined", None, {})
    if len(forward) == len(backward):
        return Placement("conflict" if forward else "unplaced", None, {})
    rev = len(backward) > len(forward)
    cuts = backward if rev else forward
    found = [cuts[NAMES[b]] for b in ORDER if NAMES[b] in cuts]
    if found != sorted(found):
        return Placement("conflict", rev, {})
    oriented = other if rev else s
    return Placement("placed" if regions(oriented, cuts) else "unplaced", rev, cuts)


def regions(s, cuts):
    """(region, start, end, left_edge, right_edge) of each window in an oriented read. A window that must run on past a boundary
    that was not recognised is left out."""
    out = []
    at = {b: cuts.get(NAMES[b]) for b in ORDER}
    for window in WINDOWS:
        start, end = at[window, 0], at[window, 1]
        i, j = ORDER.index((window, 0)), ORDER.index((window, 1))
        if start is None and end is None:
            continue
        # A boundary found further out means that the missing one is in the read too.
        if start is None and any(at[b] is not None for b in ORDER[:i]) or end is None and any(at[b] is not None for b in ORDER[j + 1:]):
            continue
        if window == "28S_D2" and (start is None or end is None) and (at["28S_AGF", 0] is not None or at["28S_AGF", 1] is not None):
            continue                                        # what is left of D2 would be the primer and what 28S_AGF already holds
        a, b = 0 if start is None else start, len(s) if end is None else end
        if b - a >= MIN_REGION:
            out.append((window, a, b, "open" if start is None else "closed", "open" if end is None else "closed"))
    return out
