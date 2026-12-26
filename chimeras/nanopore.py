"""Chimera test for Nanopore reads, where nearly every read is unique because of its own errors.

1. consensus(): inside one run, group similar reads, then split a group wherever its reads consistently differ.
   A consensus is inferred from reads. Keep it apart from exact sequences and never add its reads to exact counts.
2. Parents.test(): does a read fit the left end of one commoner consensus and the right end of another clearly better
   than it fits any single one?

Reads must be cut to the same region and strand first, and hold only A, C, G and T. No per-base quality is used. Leaving
out reads with a mean error above about 3% saves time, if the archive holds qualities.
"""
import re
from collections import Counter, defaultdict, namedtuple
from multiprocessing import get_context

import edlib
import numba as nb
import numpy as np
from scipy.stats import binom

K = 7
ERROR = 0.008              # typical share of wrong bases in a read
MIN_READS = 5              # reads behind a consensus
SAME = 0.05                # a read further than this from every consensus belongs to none
SHARE = 0.20               # one difference alone splits a group if this share of its reads carry it
LINKED = 0.08              # two or more differences found in the same reads need only this share
LONG_RUN = 4               # differences in the length of single-base runs this long are ignored: a typical Nanopore error
BETTER = 10                # edits by which two parents must beat one
FIT = 0.04                 # and the two together may differ from the read by at most this share of its length
END = 30                   # a join closer to an end than this can't be seen
CODE = {"A": 0, "C": 1, "G": 2, "T": 3}

Call = namedtuple("Call", "one two join left right")      # edits to the best single parent and to the best pair


def encode(s):
    return np.frombuffer(s.encode(), np.uint8)


# ---------------------------------------------------------------- nearest sequence, by shared words then edit distance

@nb.njit(cache=True)
def words(q):
    out = np.empty(max(0, len(q) - K + 1), np.int64)
    h = 0
    for i in range(len(q)):
        c = 0 if q[i] == 65 else 1 if q[i] == 67 else 2 if q[i] == 71 else 3
        h = ((h << 2) | c) & (4 ** K - 1)
        if i >= K - 1:
            out[i - K + 1] = h
    return out


@nb.njit(cache=True)
def shared(table, n, w):
    out = np.zeros(n, np.int32)
    for x in range(n):
        t = 0
        for c in w:
            t += table[x, c]
        out[x] = t
    return out


def word_table(sequences):
    table = np.zeros((len(sequences), 4 ** K), np.uint8)
    for i, s in enumerate(sequences):
        table[i, words(encode(s))] = 1
    return table


def nearest(s, sequences, table, n, limit, tries=8):
    """(index, edits) of the nearest sequence within limit edits, or (-1, limit + 1)."""
    count = shared(table, n, words(encode(s)))
    best = (-1, limit + 1)
    for x in (np.argsort(-count, kind="stable")[:tries] if n > tries else range(n)):
        if best[1] == 0:
            break
        d = edlib.align(s, sequences[x], k=best[1] - 1)["editDistance"]
        if d >= 0:
            best = (int(x), d)
    return best


# ---------------------------------------------------------------- 1. consensus

def alignment(consensus, reads):
    """One row per read, two columns per base: what was inserted before it (0 = nothing), then the base (4 = missing)."""
    out = np.full((len(reads), 2 * len(consensus) + 1), -1, np.int8)
    for row, r in zip(out, reads):
        i = j = 0
        row[0::2] = 0
        for n, op in re.findall(r"(\d+)([=XID])", edlib.align(r, consensus, task="path")["cigar"]):
            n = int(n)
            if op in "=X":
                row[2 * j + 1:2 * (j + n):2] = [CODE[b] for b in r[i:i + n]]
                i += n
                j += n
            elif op == "I":
                row[2 * j] = 5 + CODE[r[i]] + 4 * min(n - 1, 3)
                i += n
            else:
                row[2 * j + 1:2 * (j + n):2] = 4
                j += n
    return out


def polish(draft, reads):
    """The commonest base, gap or insertion of the reads at each place of the draft."""
    bases = [Counter() for _ in draft]
    inserted = [Counter() for _ in range(len(draft) + 1)]
    for r in reads:
        i = j = 0
        for n, op in re.findall(r"(\d+)([=XID])", edlib.align(r, draft, task="path")["cigar"]):
            n = int(n)
            if op in "=X":
                for k in range(n):
                    bases[j + k][r[i + k]] += 1
                i += n
                j += n
            elif op == "I":
                inserted[j][r[i:i + n]] += 1
                i += n
            else:
                for k in range(n):
                    bases[j + k][""] += 1
                j += n
    out = []
    for j in range(len(draft) + 1):
        if inserted[j]:
            s, n = inserted[j].most_common(1)[0]
            if n > len(reads) / 2:
                out.append(s)
        if j < len(draft):
            out.append(bases[j].most_common(1)[0][0] if bases[j] else draft[j])
    return "".join(out)


def run_lengths(s):
    out = np.empty(len(s), int)
    i = 0
    while i < len(s):
        j = i
        while j < len(s) and s[j] == s[i]:
            j += 1
        out[i:j] = j - i
        i = j
    return out


def rarer_version(consensus, rows):
    """Which reads (rows of alignment()) carry a second version of this sequence, or None if they all agree."""
    if len(rows) < 2 * MIN_READS:
        return None
    runs = run_lengths(consensus)
    found = []
    for col in range(rows.shape[1]):
        values = rows[:, col][rows[:, col] >= 0]
        if len(values) < 2 * MIN_READS:
            continue
        count = np.bincount(values, minlength=5)
        first, second = np.argsort(-count, kind="stable")[:2]
        m, j = count[second], col // 2
        if m < max(MIN_READS, LINKED * len(values)):
            continue
        gap = col % 2 == 0 or 4 in (first, second)
        run = max(runs[min(j, len(runs) - 1)], runs[max(j - 1, 0)]) if col % 2 == 0 else runs[j]
        if gap and run >= LONG_RUN:
            continue
        chance = binom.sf(m - 1, len(values), 0.05 if gap else 0.02)      # that errors alone put this many here
        if chance > 1e-4:
            continue
        found.append((m / len(values), chance, col, rows[:, col] == second))
    best = None
    for share, chance, col, carries in found:
        score = 1 + share if share >= SHARE and chance <= 1e-6 else 0
        for _, _, other, also in found:
            if abs(other - col) > 6 and (both := (carries & also).sum() / (carries | also).sum()) >= 0.6:
                score = max(score, 2 + both)
        if score and (best is None or score > best[0]):
            best = score, carries
    return None if best is None else best[1]


WORK = {}                  # shared with forked workers


def _assign(i):
    s = WORK["reads"][i]
    return nearest(s, WORK["sequences"], WORK["table"], len(WORK["sequences"]), int(SAME * len(s)))[0]


def _versions(group):
    draft, members = group
    reads, out, todo = WORK["reads"], [], [(draft, members)]
    while todo:
        draft, members = todo.pop()
        if len(members) < MIN_READS:
            continue
        members = members[:400]
        draft = polish(draft, [reads[i] for i in members[:100]])
        carries = rarer_version(draft, alignment(draft, [reads[i] for i in members]))
        if carries is None:
            out.append(draft)
        else:
            todo += [(draft, [i for i, c in zip(members, carries) if c]), (draft, [i for i, c in zip(members, carries) if not c])]
    return out


def _map(f, items, workers):
    if workers == 1:
        return list(map(f, items))
    with get_context("fork").Pool(workers) as pool:
        return pool.map(f, items, chunksize=max(1, min(500, len(items) // (4 * workers))))


def first_groups(reads, error):
    """Greedy: a read joins the nearest group centre or starts a new group. Returns drafts from groups of 2 or more."""
    centres, members, table = [], [], np.zeros((256, 4 ** K), np.uint8)
    for i, s in enumerate(reads):
        x, _ = nearest(s, centres, table, len(centres), int((2.2 * error + 0.015) * len(s)), tries=4)
        if x >= 0:
            members[x].append(i)
            continue
        if len(centres) == len(table):
            table = np.vstack([table, np.zeros_like(table)])
        table[len(centres), words(encode(s))] = 1
        centres.append(s)
        members.append([i])
    return sorted({polish(c, [reads[i] for i in m[:60]]) for c, m in zip(centres, members) if len(m) >= 2})


def consensus(reads, error=ERROR, workers=1, rounds=3, members=False):
    """[(sequence, reads nearest to it)], most first. Give the best reads first if their quality is known: the order matters.

    members=True gives [(sequence, [index of each read])] instead. Reads of sequences that end with fewer than MIN_READS
    are in none of the lists.
    """
    drafts = first_groups(reads, error)
    WORK["reads"] = reads

    def assign():
        WORK.update(sequences=drafts, table=word_table(drafts))
        out = defaultdict(list)
        for i, x in enumerate(_map(_assign, range(len(reads)), workers)):
            if x >= 0:
                out[x].append(i)
        return out
    for _ in range(rounds):
        if not drafts:
            return []
        found = _map(_versions, [(drafts[x], m) for x, m in assign().items()], workers)
        new = sorted({s for f in found for s in f})
        if new == drafts:
            break
        drafts = new
    found = [(drafts[x], m) for x, m in assign().items() if len(m) >= MIN_READS] if drafts else []
    WORK.clear()
    found.sort(key=lambda c: (-len(c[1]), c[0]))
    return found if members else [(s, len(m)) for s, m in found]


# ---------------------------------------------------------------- 2. two parents or one

@nb.njit(cache=True)
def prefix_costs(q, p):
    """cost[i]: fewest edits between q[:i] and any prefix of p. Also the edits between all of q and all of p."""
    n, m = len(q), len(p)
    row = np.arange(m + 1)
    cost = np.empty(n + 1, np.int64)
    cost[0] = 0
    for i in range(1, n + 1):
        diagonal = row[0]
        row[0] = best = i
        for j in range(1, m + 1):
            v = min(row[j] + 1, row[j - 1] + 1, diagonal + (q[i - 1] != p[j - 1]))
            diagonal = row[j]
            row[j] = v
            best = min(best, v)
        cost[i] = best
    return cost, row[m]


@nb.njit(cache=True)
def best_pair(q, bases, ends, candidates):
    k, n = len(candidates), len(q)
    left = np.empty((k, n + 1), np.int64)
    right = np.empty((k, n + 1), np.int64)
    one, single = 10 ** 6, 0
    for x in range(k):
        p = bases[ends[candidates[x]]:ends[candidates[x] + 1]]
        left[x], full = prefix_costs(q, p)
        right[x], _ = prefix_costs(q[::-1], p[::-1])
        if full < one:
            one, single = full, x
    two, join, a, b = one, -1, single, single
    for i in range(END, n - END + 1):
        x, y = np.argmin(left[:, i]), np.argmin(right[:, n - i])
        if x != y and left[x, i] + right[y, n - i] < two:
            two, join, a, b = left[x, i] + right[y, n - i], i, x, y
    return one, two, join, candidates[a], candidates[b]


class Parents:
    """found: output of consensus(), or any [(sequence, copies)]."""
    def __init__(self, found):
        self.sequences = [s for s, _ in found]
        self.copies = np.array([n for _, n in found])
        self.table = word_table(self.sequences)
        self.bases = encode("".join(self.sequences))
        self.ends = np.cumsum([0] + [len(s) for s in self.sequences]).astype(np.int64)

    def test(self, read, need=0, skip=-1, top=3):
        """Call, or None with fewer than two possible parents. need: copies a parent must have. skip: the read itself."""
        q = encode(read)
        w = words(q)
        n = len(w)
        barred = self.copies < need
        if skip >= 0:
            barred[skip] = True
        candidates = set()
        for a, b in ((0, n), (0, n // 3), (2 * n // 3, n), (0, n // 2), (n // 2, n)):
            count = shared(self.table, len(self.copies), w[a:b])
            count[barred] = 0
            candidates.update(int(x) for x in np.argsort(-count, kind="stable")[:top] if count[x] > 0)
        if len(candidates) < 2:
            return None
        one, x = min((edlib.align(read, self.sequences[x])["editDistance"], x) for x in candidates)
        if one < BETTER:                                    # two parents can't beat this by enough
            return Call(one, one, -1, x, x)
        return Call(*(int(v) for v in best_pair(q, self.bases, self.ends, np.array(sorted(candidates)))))


def suspected(call, length):
    return bool(call and call.one - call.two >= BETTER and call.two <= FIT * length)


def fused_calls(found, skew=2.0):
    """{index in found: Call} for each consensus sequence that two others, at least skew times commoner, could make.

    left and right are indexes in found. Repeats until none are left, because many fused sequences can crowd the real
    parents out of the candidates.
    """
    kept, calls = list(range(len(found))), {}

    def test(parents, i):
        call = tester.test(found[i][0], need=skew * found[i][1], skip=kept.index(i) if i in parents else -1)
        return call and call._replace(left=kept[call.left], right=kept[call.right])
    while kept:
        tester, parents = Parents([found[i] for i in kept]), set(kept)
        new = {i: c for i in kept if suspected(c := test(parents, i), len(found[i][0]))}
        if not new:
            break
        calls.update(new)
        kept = [i for i in kept if i not in new]
    for i in calls:                                  # name parents that were not suspected themselves, where they explain it too
        if suspected(c := test(parents, i), len(found[i][0])):
            calls[i] = c
    return calls


def without_fused(found, skew=2.0):
    """(parents, fused): splits the output of consensus() by fused_calls()."""
    calls = fused_calls(found, skew)
    return [c for i, c in enumerate(found) if i not in calls], [found[i] for i in calls]
