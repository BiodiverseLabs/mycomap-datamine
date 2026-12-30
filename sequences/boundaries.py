"""Find ITS boundaries from exact 16-base flanks, so the same DNA is always cut at the same base.

A flank is the 16 conserved bases beside a boundary: before the cut for the ends of SSU and 5.8S, after it for
the starts of 5.8S and LSU. flanks.tsv lists the known ones: boundary, flank, reach, shift, support. shift moves the
cut to where the commonest similar flank has it. When no known flank is present, a flank one base away from a known one
is accepted, then an anchor: 16 bases further inside the gene that sit at a fixed distance (reach) from the cut. Rows named SSU, 5.8S and LSU hold 16-base pieces from inside those genes: an ITS piece whose contains
one runs into the gene, so its boundary was missed. learn_flanks.py makes the file.

Rows with a date in the "added" column were learned later. They are tried only on reads the other rows could not finish,
and only fill in missing boundaries, so adding rows never changes a cut or a piece that was already counted. For the same reason the rows
of a later date are tried only after those of the earlier ones.

A date with a + after it goes one step further: its flanks are also tried on pieces whose read ends before a boundary was found (an "open"
edge), and may cut those shorter. A piece like that can hold the end of a gene that the older rows don't know, as in most plants. Pieces cut at both
ends still never change.
"""
import csv
from bisect import bisect_left, bisect_right
from collections import namedtuple

import numpy as np

from common import reverse_complement

K = 16
ORDER = ("ssu_end", "s58_start", "s58_end", "lsu_start")
BEFORE = {"ssu_end", "s58_end"}
S58_LENGTH = (130, 230)        # mostly 158, and 199 to 208 in chanterelles, whose 5.8S has a piece more. Until rule set 3 the most was 185
MIN_REGION = 40
REPEAT_GAP = 50
RULES = 3                      # raise when the code here would place a read differently. Rule set 1 did not look for joined copies, and 2 refused the reads that `place` now tries again
Placement = namedtuple("Placement", "status reversed cuts")


def fingerprints(text):
    """A 22-bit number for each 16-base window of the text, the same for the same bases."""
    h = np.frombuffer(text.encode(), np.uint8).astype(np.uint32)
    for width, factor in ((1, 0x9E3779B1), (2, 0x85EBCA77), (4, 0xC2B2AE3D), (8, 0x27D4EB2F)):
        h = h[:-width] * np.uint32(factor) + h[width:]
    return h >> 10


class Flanks:
    def __init__(self, known, genes=(), anchors=None, added=None):
        """known and anchors: {flank: [(boundary, shift, support)]}; genes: {gene: set of 16-base pieces}.
        added: the same as known, or {date: such a table}, where a date can end in +."""
        self.known, self.genes, self.anchors = known, dict(genes), anchors or {}
        added = added or {}
        if added and not isinstance(next(iter(added.values())), dict):
            added = {"": added}
        self.added = [(added[d], d.endswith("+")) for d in sorted(added)]
        self.near = {}
        for flank, hits in known.items():
            for i in range(K):
                for base in "ACGT":
                    other = flank[:i] + base + flank[i + 1:]
                    if other not in known:
                        self.near.setdefault(other, []).extend(hits)
        self.listed = np.zeros(1 << 22, np.uint8)           # bit 1: a boundary flank or anchor, bit 2: inside a gene
        for bit, pieces in ((1, [*self.known, *self.near, *self.anchors, *(x for table, _ in self.added for x in table)]),
                            (2, [x for gene in self.genes.values() for x in gene])):
            if pieces:
                self.listed[fingerprints("".join(pieces))[::K]] |= bit

    def positions(self, s):
        """(flanks, genes): where s may hold a listed flank, and a gene piece. Includes every place that does and a few that
        do not, so look each one up."""
        if len(s) < K:
            return [], []
        found = self.listed[fingerprints(s)]
        at = found.nonzero()[0]
        kinds = found[at]
        return at[(kinds & 1) > 0].tolist(), at[kinds > 1].tolist()


def load(path):
    known, genes, anchors, added = {}, {}, {}, {}
    with open(path) as f:
        for r in csv.DictReader(f, delimiter="\t"):
            if r["boundary"] in ORDER:
                reach = int(r["reach"])
                shift = int(r["shift"]) + (reach if r["boundary"] in BEFORE else -reach)
                (anchors if reach else added.setdefault(r["added"], {}) if r.get("added") else known).setdefault(r["flank"], []).append((r["boundary"], shift, int(r["support"])))
            else:
                genes.setdefault(r["boundary"], set()).add(r["flank"])
    return Flanks(known, genes, anchors, added)


def scan(s, flanks, at, again=False):
    """(cuts, known, repeated): the best cut for each boundary, the boundaries whose exact flank is present, and whether
    one of those is found again more than REPEAT_GAP bases away, as in two ITS copies joined end to end. at: flanks.positions(s)[0].
    again: leave out ends of 5.8S just before its start, where ITS1 happens to end like 5.8S, as in Leotia."""
    best, seen, start = {}, {}, scan(s, flanks, at)[0].get("s58_start") if again else None
    for i in at:
        window = s[i:i + K]
        for table, rank in ((flanks.known, 2), (flanks.near, 1), (flanks.anchors, 0)):
            for boundary, shift, support in table.get(window, ()):
                cut = i + (K if boundary in BEFORE else 0) + shift
                if start is not None and boundary == "s58_end" and start - REPEAT_GAP <= cut < start:
                    continue
                if rank == 2:
                    seen.setdefault(boundary, []).append(cut)
                if 0 <= cut <= len(s) and (rank, support, -cut) > best.get(boundary, (-1,)):
                    best[boundary] = (rank, support, -cut)
    repeated = any(max(c) - min(c) > REPEAT_GAP for c in seen.values())
    return {b: -x[2] for b, x in best.items()}, set(seen), repeated


def consistent(cuts):
    found = [cuts[b] for b in ORDER if b in cuts]
    if found != sorted(found):
        return False
    if "s58_start" in cuts and "s58_end" in cuts:
        return S58_LENGTH[0] <= cuts["s58_end"] - cuts["s58_start"] <= S58_LENGTH[1]
    return True


def place_known(s, flanks, again=False):
    """The placement without the added flanks. again: see scan."""
    other = reverse_complement(s)
    at, other_at = flanks.positions(s), flanks.positions(other)
    forward, forward_known, forward_twice = scan(s, flanks, at[0], again)
    backward, backward_known, backward_twice = scan(other, flanks, other_at[0], again)
    if forward_twice or backward_twice or (forward_known and backward_known):
        return Placement("joined", None, {})
    if len(forward) == len(backward) and forward:
        return Placement("conflict", None, {})
    rev = len(backward) > len(forward)
    cuts = backward if rev else forward
    if not cuts:
        return Placement("unplaced", None, {})
    if not consistent(cuts):
        return Placement("conflict", rev, {})
    pieces = regions(other, cuts, flanks, other_at[1]) if rev else regions(s, cuts, flanks, at[1])
    missed = any("missed" in (left, right) for _, _, _, left, right in pieces)
    return Placement("incomplete" if missed else "placed", rev, cuts)


def place(s, flanks):
    """Placement of a read as stored; cuts refer to its reverse complement when reversed is True."""
    placement = place_known(s, flanks)
    if placement.status in ("joined", "conflict"):
        second = place_known(s, flanks, again=True)
        placement = placement if second.status in ("joined", "conflict") else second
    for table, shorten in flanks.added:
        if placement.status in ("unplaced", "incomplete") or shorten and placement.status == "placed" and len(placement.cuts) < len(ORDER):
            placement = place_added(s, flanks, table, shorten, placement)
    return placement


def place_added(s, flanks, table, shorten, first):
    """The placement `first` with the missing boundaries that the flanks of this table show, if they fit."""
    options = [(s, False), (reverse_complement(s), True)]
    filled = []
    for oriented, rev in options if first.reversed is None else [options[first.reversed]]:
        cuts, twice = fill(oriented, first.cuts, flanks, table)
        if twice:
            return first
        if len(cuts) > len(first.cuts) and consistent(cuts):
            filled.append((oriented, rev, cuts))
    if len(filled) != 1:
        return first
    oriented, rev, cuts = filled[0]
    pieces, before = regions(oriented, cuts, flanks), whole(regions(oriented, first.cuts, flanks))
    if not {p for p in before if not (shorten and "open" in p[3:])} <= set(whole(pieces)):
        return first
    return Placement("incomplete" if len(whole(pieces)) < len(pieces) else "placed", rev, cuts)


def whole(pieces):
    """The pieces that are counted: those that do not run into a gene."""
    return [p for p in pieces if "missed" not in p[3:]]


def fill(s, cuts, flanks, table):
    """(cuts plus the missing boundaries that an added flank shows, whether one is found twice as in joined copies)."""
    seen, best = {}, {}
    for i in flanks.positions(s)[0]:
        for boundary, shift, support in table.get(s[i:i + K], ()):
            cut = i + (K if boundary in BEFORE else 0) + shift
            seen.setdefault(boundary, [cuts[boundary]] if boundary in cuts else []).append(cut)
            if boundary not in cuts and 0 <= cut <= len(s) and (support, -cut) > best.get(boundary, (-1,)):
                best[boundary] = (support, -cut)
    return cuts | {b: -x[1] for b, x in best.items()}, any(max(c) - min(c) > REPEAT_GAP for c in seen.values())


# The gene an ITS piece would run into if the boundary at that edge was missed.
NEIGHBOURS = {("ITS1", "left"): "SSU", ("ITS1", "right"): "5.8S", ("ITS2", "left"): "5.8S", ("ITS2", "right"): "LSU"}


def holds_gene(s, start, end, gene, flanks, at):
    known = flanks.genes.get(gene)
    return bool(known) and any(s[i:i + K] in known for i in at[bisect_left(at, start):bisect_right(at, end - K)])


def regions(s, cuts, flanks, at=None):
    """(region, start, end, left_edge, right_edge) of each ITS piece in an oriented read. at: flanks.positions(s)[1], if known."""
    at = flanks.positions(s)[1] if at is None else at
    n = len(s)
    a, b, c, d = (cuts.get(x) for x in ORDER)
    out = []

    def add(name, start, end, left, right):
        if name != "ITS" and holds_gene(s, start, end, NEIGHBOURS[name, "left"], flanks, at):
            left = "missed"
        if name != "ITS" and holds_gene(s, start, end, NEIGHBOURS[name, "right"], flanks, at):
            right = "missed"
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
