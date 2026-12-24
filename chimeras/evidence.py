"""Chimera evidence for exact sequences. It records what was seen; it never removes a sequence or lowers a count.

1. shape():  is one read built like a single ITS copy? No other sequence is needed.
2. fusions(): in one run, can a sequence be built exactly from the left end of one more abundant sequence and the
   right end of another?
3. verdict(): over many studies, how often does the sequence turn up with no possible parents in the run?
   parents_present() checks that against every sequence in the run, because a rare parent is still a parent.
4. Pairs: in a full-length read, do voucher specimens show this ITS1 with this ITS2? Finds joins inside 5.8S.
"""
import csv
from collections import namedtuple

import numba as nb
import numpy as np

K = 16                     # length of a flank in ../sequences/flanks-*.tsv
BEFORE = {"ssu_end", "s58_end"}
SAME_PLACE = 30            # two hits of one boundary closer than this are one boundary
SKEW = 2.0                 # a parent has at least this many times the copies of the suspect
MARGIN = 3                 # differences from the nearer parent below which a fusion looks like an error or a variant
MIN_STUDIES = 2            # studies without parents needed to outweigh a fusion

MISMATCH = 5.0             # percent from every known partner at which an ITS1 and ITS2 do not belong together

Fusion = namedtuple("Fusion", "left right join_from join_to margin")


# ---------------------------------------------------------------- 1. one read

def load_flanks(path):
    """{flank: [(boundary, cut offset from the start of the flank)]}, exact flanks only (reach 0)."""
    flanks = {}
    with open(path) as f:
        for r in csv.DictReader(f, delimiter="\t"):
            if r["boundary"] in {"ssu_end", "s58_start", "s58_end", "lsu_start"} and int(r["reach"]) == 0:
                offset = int(r["shift"]) + (K if r["boundary"] in BEFORE else 0)
                flanks.setdefault(r["flank"], []).append((r["boundary"], offset))
    return flanks


def reverse_complement(s):
    return s.translate(str.maketrans("ACGTURYSWKMBDHVN", "TGCAAYRSWMKVHDBN"))[::-1]


def boundaries(s, flanks):
    found = {}
    for i in range(len(s) - K + 1):
        for boundary, offset in flanks.get(s[i:i + K], ()):
            places = found.setdefault(boundary, [])
            if all(abs(i + offset - p) > SAME_PLACE for p in places):
                places.append(i + offset)
    return found


def shape(s, flanks):
    """ok, repeated (a boundary occurs twice), both strands, or no boundary."""
    forward, backward = boundaries(s, flanks), boundaries(reverse_complement(s), flanks)
    if forward and backward:
        return "both strands"
    found = forward or backward
    if not found:
        return "no boundary"
    return "repeated" if any(len(p) > 1 for p in found.values()) else "ok"


# ---------------------------------------------------------------- 2. one run

def pack(sequences):
    ends = np.cumsum([0] + [len(s) for s in sequences]).astype(np.int64)
    return np.frombuffer("".join(sequences).encode(), np.uint8), ends


@nb.njit(cache=True)
def edit_distance(a, b, most=1 << 30):
    """Edits between a and b, or most + 1 if there are more than `most`. Fast when there are few: it follows only the diagonals in reach."""
    n, m = len(a), len(b)
    limit = min(most, max(n, m))
    if abs(n - m) > limit:
        return most + 1
    # far[d + limit + 1]: how far into a the best path on diagonal d (place in b less place in a) gets with e edits
    far, last = np.full(2 * limit + 3, -2), np.full(2 * limit + 3, -2)
    for e in range(limit + 1):
        for d in range(max(-e, -n), min(e, m) + 1):
            c = d + limit + 1
            i = 0 if e == 0 else max(last[c] + 1, last[c - 1], last[c + 1] + 1)
            i = min(i, n, m - d)
            while i < n and i + d < m and a[i] == b[i + d]:
                i += 1
            far[c] = i
        if e >= abs(m - n) and far[m - n + limit + 1] == n:
            return e
        far, last = last, far
    return most + 1


@nb.njit(cache=True)
def _shared(bases, ends, order, backward):
    """How many bases each sequence shares with the one before it, for sequences sorted by their left ends (or right ends, if backward)."""
    n, step = len(order), -1 if backward else 1
    out = np.zeros(n + 1, np.int64)
    for p in range(1, n):
        i, j = order[p - 1], order[p]
        a, b = (ends[i + 1] - 1, ends[j + 1] - 1) if backward else (ends[i], ends[j])
        most, k = min(ends[i + 1] - ends[i], ends[j + 1] - ends[j]), 0
        while k < most and bases[a + step * k] == bases[b + step * k]:
            k += 1
        out[p] = k
    return out


@nb.njit(cache=True)
def _links(rank, order, shared):
    """For each sequence, the nearest one before [0] and after [1] it in this order that has a lower rank, or -1, and how many bases the two
    share. Of all sequences with a lower rank, one of these two shares the most."""
    n = len(order)
    link, same = np.full((n, 2), -1), np.zeros((n, 2), np.int64)
    for side in range(2):
        for x in range(n):
            p = x if side == 0 else n - 1 - x
            i, q = order[p], p - 1 if side == 0 else p + 1
            j = order[q] if 0 <= q < n else -1
            k = shared[p] if side == 0 else shared[p + 1]
            while j >= 0 and rank[j] >= rank[i]:
                k, j = min(k, same[j, side]), link[j, side]
            link[i, side], same[i, side] = j, k if j >= 0 else 0
    return link, same


@nb.njit(cache=True)
def _longest(i, cut, link, same):
    """The longest end that sequence i shares with one of the first `cut` sequences, and on each side one that shares it, or -1."""
    best = np.zeros(2, np.int64)
    who = np.full(2, -1)
    for side in range(2):
        j, k = link[i, side], same[i, side]
        while j >= cut:
            k, j = min(k, same[j, side]), link[j, side]
        if j >= 0:
            best[side], who[side] = k, j
    k = best.max()
    return k, who[0] if best[0] == k else -1, who[1] if best[1] == k else -1


@nb.njit(cache=True)
def _first(k, before, after, link, same):
    """The commonest sequence that shares k bases: the lowest index among those reached from the two that _longest found."""
    out = -1
    for side, j in enumerate((before, after)):
        if j < 0:
            continue
        while link[j, side] >= 0 and same[j, side] >= k:
            j = link[j, side]
        if out < 0 or j < out:
            out = j
    return out


@nb.njit(cache=True)          # not parallel: flag_runs.py forks workers, and GNU OpenMP can't be used across a fork
def _scan(bases, ends, copies, skew, forward, backward):
    """One row for each sequence that two commoner ones make: itself, the two, the join and the edits to the nearer parent."""
    n = len(copies)
    # Two sets of links: by copies for the search, which would be slow among thousands of sequences with equal copies, and by index
    # for choosing among the few that share an end.
    fewer, index = -copies, np.arange(n).astype(np.float64)
    shared, rshared = _shared(bases, ends, forward, False), _shared(bases, ends, backward, True)
    links, same = _links(fewer, forward, shared)
    rlinks, rsame = _links(fewer, backward, rshared)
    ilinks, isame = _links(index, forward, shared)
    irlinks, irsame = _links(index, backward, rshared)
    out, found, cut = np.empty((n, 6), np.int64), 0, n
    for i in range(n - 1, -1, -1):
        while cut and copies[cut - 1] < copies[i] * skew:
            cut -= 1
        if cut < 2:
            break
        left, a0, a1 = _longest(i, cut, links, same)
        right, b0, b1 = _longest(i, cut, rlinks, rsame)
        length = ends[i + 1] - ends[i]
        if left == 0 or right == 0 or left + right < length:
            continue
        a, b = _first(left, a0, a1, ilinks, isame), _first(right, b0, b1, irlinks, irsame)
        if a == b:
            continue
        q = bases[ends[i]:ends[i + 1]]
        near = edit_distance(q, bases[ends[a]:ends[a + 1]])
        near = min(near, edit_distance(q, bases[ends[b]:ends[b + 1]], near))
        out[found] = i, a, b, length - right, left, near
        found += 1
    return out[:found]


def fusions(sequences, copies, skew=SKEW):
    """One Fusion or None per sequence. Input must be one run and one region, sorted by copies, most first, each sequence once.

    Any join between join_from and join_to gives the same bases, because the parents are identical there.
    margin is the edit distance to the nearer parent: 1 or 2 cannot be told from an error or a close variant.
    Time grows with the number of sequences and not with its square: in alphabetical order, the sequence that shares the longest
    left end is a neighbour, and the same goes for right ends when the bases are read backwards.
    """
    copies = np.asarray(copies, float)
    if np.any(np.diff(copies) > 0):
        raise ValueError("sort by copies, most first")
    if skew <= 1:
        raise ValueError("skew must be above 1")
    out = [None] * len(sequences)
    if len(sequences) < 3:
        return out
    turned = [s[::-1] for s in sequences]
    orders = [np.array(sorted(range(len(x)), key=x.__getitem__), np.int64) for x in (sequences, turned)]
    for i, *f in _scan(*pack(sequences), copies, skew, *orders).tolist():
        out[i] = Fusion(*f)
    return out


def one_edit_away(s, letters="ACGT"):
    for i in range(len(s)):
        yield s[:i] + s[i + 1:]
        for c in letters:
            if c != s[i]:
                yield s[:i] + c + s[i + 1:]
    for i in range(len(s) + 1):
        for c in letters:
            yield s[:i] + c + s[i:]


def copies_of_suspects(sequences, copies, found):
    """Index of a more abundant suspect one edit away, or None, for each sequence that is not a suspect itself.

    fusions() needs an exact join, so it misses a chimera with a copying error on top. found is its output.
    """
    suspects = [i for i, f in enumerate(found) if f and f.margin >= MARGIN]
    index = {s: i for i, s in enumerate(sequences)}
    letters = "".join(sorted(set("ACGT").union(*map(set, sequences)))) if suspects else ""
    out = [None] * len(sequences)
    done, rarest = set(suspects), min(copies, default=0)
    for j in suspects:
        if copies[j] <= rarest:
            break                                      # nothing is rarer than this one and those after it
        for v in one_edit_away(sequences[j], letters):
            i = index.get(v)
            if i is not None and i not in done and copies[j] > copies[i]:
                out[i] = j
                done.add(i)
    return out


@nb.njit(cache=True)
def _ends_beyond(q, bases, ends, near):
    """longest_ends() among sequences more than `near` edits from q."""
    left = right = 0
    a = b = -1
    for j in range(len(ends) - 1):
        start, end = ends[j], ends[j + 1]
        m = min(end - start, len(q))
        k = 0
        while k < m and bases[start + k] == q[k]:
            k += 1
        r = 0
        while r < m and bases[end - 1 - r] == q[len(q) - 1 - r]:
            r += 1
        if k <= left and r <= right:
            continue
        if abs(end - start - len(q)) <= near and edit_distance(q, bases[start:end], near) <= near:
            continue
        if k > left:
            left, a = k, j
        if r > right:
            right, b = r, j
    return left, right, a, b


def parents_present(sequence, others, near=2):
    """Could any two sequences in this run, however rare, be its parents? Give every sequence, one-time ones too.

    Sequences within `near` edits of it are skipped: they are its own errors and variants, not parents.
    others is a list of sequences, or the output of pack() when many are checked against the same run.
    """
    bases, ends = others if isinstance(others, tuple) else pack(others)
    left, right, a, b = _ends_beyond(np.frombuffer(sequence.encode(), np.uint8), bases, ends, near)
    return a != b and a >= 0 and b >= 0 and left + right >= len(sequence)


# ---------------------------------------------------------------- 3. many studies

def verdict(margins, without_parents=0, voucher_specimens=0):
    """Weigh one sequence over studies. The labels are provisional and the counts behind them must be kept.

    margins: the largest fusion margin in each study where parents explain it.
    without_parents: studies where parents_present() is False. Studies with parents present but not abundant enough
        belong in neither number.
    voucher_specimens: specimens with exactly these bases, not counting reads listed as chimeric.
    """
    if voucher_specimens >= 2:
        return "matches specimens"
    if not margins:
        return "no evidence"
    if max(margins) < MARGIN:
        return "too close to call"
    if without_parents >= MIN_STUDIES:
        return "seen without parents"
    return "disputed" if without_parents else "suspected"


# ---------------------------------------------------------------- 4. full-length reads

class Pairs:
    """Which ITS1 belongs with which ITS2, learned from full-length voucher reads. Exact look-ups.

    rows: (specimen, ITS1, ITS2). Leave out reads known to be chimeric or attached to the wrong specimen.
    """
    def __init__(self, rows):
        self.partners = {}
        for specimen, its1, its2 in rows:
            for side, own, other in ((1, its1, its2), (2, its2, its1)):
                self.partners.setdefault((side, own), {}).setdefault(other, set()).add(specimen)

    def distance(self, its1, its2, skip=frozenset()):
        """Percent difference from the nearest known partner. None if either half is unknown: that is no evidence."""
        known2 = [p for p, who in self.partners.get((1, its1), {}).items() if who - skip]
        known1 = [p for p, who in self.partners.get((2, its2), {}).items() if who - skip]
        if not known1 or not known2:
            return None
        return min(min(self._percent(its2, p) for p in known2), min(self._percent(its1, p) for p in known1))

    @staticmethod
    def _percent(a, b):
        if a == b:
            return 0.0
        x, y = (np.frombuffer(s.encode(), np.uint8) for s in (a, b))
        return 100 * int(edit_distance(x, y)) / max(len(a), len(b))
