"""Chimera evidence for exact sequences. It records what was seen; it never removes a sequence or lowers a count.

1. shape():  is one read built like a single ITS copy? No other sequence is needed.
2. fusions(): in one run, can a sequence be built exactly from the left end of one more abundant sequence and the
   right end of another?
3. verdict(): over many studies, how often does the sequence turn up with no possible parents in the run?
   parents_present() checks that against every sequence in the run, because a rare parent is still a parent.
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
def longest_ends(q, bases, ends, copies, need, skip):
    """Longest exact left and right match of q among sequences with at least `need` copies (sorted, most first)."""
    left = right = 0
    a = b = -1
    for j in range(len(copies)):
        if copies[j] < need:
            break
        if j == skip:
            continue
        start, end = ends[j], ends[j + 1]
        m = min(end - start, len(q))
        k = 0
        while k < m and bases[start + k] == q[k]:
            k += 1
        if k == len(q) and end - start == len(q):
            continue                                   # the same sequence
        if k > left:
            left, a = k, j
        k = 0
        while k < m and bases[end - 1 - k] == q[len(q) - 1 - k]:
            k += 1
        if k > right:
            right, b = k, j
    return left, right, a, b


@nb.njit(parallel=True, cache=True)
def _scan(bases, ends, copies, skew):
    n = len(copies)
    out = np.empty((n, 4), np.int64)
    for i in nb.prange(n):
        q = bases[ends[i]:ends[i + 1]]
        out[i] = np.array(longest_ends(q, bases, ends, copies, copies[i] * skew, i))
    return out


@nb.njit(cache=True)
def edit_distance(a, b):
    row = np.arange(len(b) + 1)
    for i in range(1, len(a) + 1):
        diagonal, row[0] = row[0], i
        for j in range(1, len(b) + 1):
            diagonal, row[j] = row[j], min(row[j] + 1, row[j - 1] + 1, diagonal + (a[i - 1] != b[j - 1]))
    return row[-1]


def fusions(sequences, copies, skew=SKEW):
    """One Fusion or None per sequence. Input must be one run and one region, sorted by copies, most first.

    Any join between join_from and join_to gives the same bases, because the parents are identical there.
    margin is the edit distance to the nearer parent: 1 or 2 cannot be told from an error or a close variant.
    """
    copies = np.asarray(copies, float)
    if np.any(np.diff(copies) > 0):
        raise ValueError("sort by copies, most first")
    if skew <= 1:
        raise ValueError("skew must be above 1")
    bases, ends = pack(sequences)
    out = []
    for i, (left, right, a, b) in enumerate(_scan(bases, ends, copies, skew)):
        n = len(sequences[i])
        if a == b or a < 0 or b < 0 or left + right < n:
            out.append(None)
            continue
        q = bases[ends[i]:ends[i + 1]]
        margin = min(edit_distance(q, bases[ends[p]:ends[p + 1]]) for p in (a, b))
        out.append(Fusion(int(a), int(b), int(n - right), int(left), int(margin)))
    return out


def copies_of_suspects(sequences, copies, found):
    """Index of a more abundant suspect one edit away, or None, for each sequence that is not a suspect itself.

    fusions() needs an exact join, so it misses a chimera with a copying error on top. found is its output.
    """
    suspects = [i for i, f in enumerate(found) if f and f.margin >= MARGIN]
    packed = [np.frombuffer(s.encode(), np.uint8) for s in sequences]
    out = []
    for i, s in enumerate(sequences):
        out.append(None if found[i] and found[i].margin >= MARGIN else next(
            (j for j in suspects if copies[j] > copies[i] and abs(len(sequences[j]) - len(s)) <= 1
             and edit_distance(packed[i], packed[j]) == 1), None))
    return out


def parents_present(sequence, others, near=2):
    """Could any two sequences in this run, however rare, be its parents? Give every sequence, one-time ones too.

    Sequences within `near` edits of it are skipped: they are its own errors and variants, not parents.
    """
    q = np.frombuffer(sequence.encode(), np.uint8)
    others = [o for o in others if abs(len(o) - len(sequence)) > near
              or edit_distance(q, np.frombuffer(o.encode(), np.uint8)) > near]
    if len(others) < 2:
        return False
    bases, ends = pack(others)
    left, right, a, b = longest_ends(q, bases, ends, np.ones(len(others)), 1.0, -1)
    return a != b and left + right >= len(sequence)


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
