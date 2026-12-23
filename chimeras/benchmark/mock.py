"""Tests the chimera method on mock communities whose members are published, and compares it with other tools.

python mock.py             our method on every dataset, beside the saved calls of the other tools (about a minute)
python mock.py --labels    also works out the labels again from members.fasta (several minutes)
python mock.py --example   the example on the website: one chimera of two Fusarium species, and its parents
"""
import argparse
import csv
import gzip
import sys
from collections import Counter, defaultdict
from pathlib import Path

import numba as nb
import numpy as np

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE.parent))
import evidence as e

TOOLS = {"uchime": "UCHIME", "uchime2": "UCHIME2", "uchime3": "UCHIME3", "vsearch_long": "VSEARCH long-read", "dada2": "DADA2"}
FAR = 999


def read_mock(path=HERE / "mock.tsv.gz"):
    """{(run, region): its rows, most copies first}"""
    out = defaultdict(list)
    with gzip.open(path, "rt") as f:
        for r in csv.DictReader(f, delimiter="\t"):
            r["copies"] = int(r["copies"])
            out[r["run"], r["region"]].append(r)
    return out


def read_members(path=HERE / "members.fasta"):
    """{(community, region): {sequence: name}}"""
    out = defaultdict(dict)
    lines = Path(path).read_text().split("\n")
    for head, sequence in zip(lines[::2], lines[1::2]):
        community, region, strain, name = head[1:].split(" ", 3)
        out[community, region][sequence] = f"{name} {strain}"
    return out


def ours(rows):
    """True for each row our method suspects."""
    sequences, copies = [r["sequence"] for r in rows], [r["copies"] for r in rows]
    found = e.fusions(sequences, copies)
    return [bool(f and f.margin >= e.MARGIN) or c is not None
            for f, c in zip(found, e.copies_of_suspects(sequences, copies, found))]


# ---------------------------------------------------------------- labels: what a sequence is, from the members alone

@nb.njit(cache=True)
def pieces(q, bases, ends, first, before):
    """Fewest edits to build each q[:i] from one more piece of a member, and to finish at that member's end.

    first: the piece starts at a member's own start. Otherwise it follows the cheapest result in `before` of another member.
    """
    members, n = len(ends) - 1, len(q)
    out, finish = np.full((members, n + 1), FAR, np.int32), np.full(members, FAR, np.int32)
    for k in range(members):
        a = bases[ends[k]:ends[k + 1]]
        row = np.full(len(a) + 1, FAR, np.int32)
        for i in range(n + 1):
            enter = FAR
            if not first:
                for m in range(members):
                    if m != k and before[m, i] < enter:
                        enter = before[m, i]
            diagonal = 0
            for j in range(len(a) + 1):
                old = row[j] if i else FAR
                v = (0 if i == 0 and j == 0 else FAR) if first else enter
                if i:
                    v = min(v, old + 1)
                    if j:
                        v = min(v, diagonal + (q[i - 1] != a[j - 1]))
                if j:
                    v = min(v, row[j - 1] + 1)
                diagonal, row[j] = old, v
            out[k, i] = row.min()
        finish[k] = row[-1]
    return out, finish


@nb.njit(cache=True)
def edits(q, bases, ends):
    """Edits between q and: the nearest member, two members joined, three joined, two pieces of one member."""
    none = np.zeros((1, 1), np.int32)
    one, a = pieces(q, bases, ends, True, none)
    if a.min() <= 2:
        return a.min(), FAR, FAR, FAR
    two, b = pieces(q, bases, ends, False, one)
    _, c = pieces(q, bases, ends, False, two)
    same = FAR
    for k in range(len(ends) - 1):
        m = bases[ends[k]:ends[k + 1]]
        twice, at = np.concatenate((m, m)), np.array([0, len(m), 2 * len(m)])
        start, _ = pieces(q, twice, at, True, none)
        same = min(same, pieces(q, twice, at, False, start)[1].min())
    return a.min(), b.min(), c.min(), same


def label(one, two, three, same):
    if one == 0:
        return "member"
    if one <= 2:
        return "near member"
    if two <= 1 and same > two:
        return "chimera"
    if three <= 1 and same > three and two >= three + 2:
        return "chimera, 3 pieces"
    if same <= 2:
        return "deletion or repeat"
    return "variant 3-6" if one <= 6 else "other"


def check_labels(mock, members):
    known, wrong = {}, 0
    packed = {k: e.pack(list(m)) for k, m in members.items()}
    for (_, region), rows in mock.items():
        for r in rows:
            key = r["community"], region, r["sequence"]
            if key not in known:
                known[key] = label(*edits(np.frombuffer(key[2].encode(), np.uint8), *packed[key[:2]]))
            wrong += known[key] != r["label"]
    print(f"{len(known):,} distinct sequences labelled again, {wrong} rows differ from the file")
    return wrong


# ---------------------------------------------------------------- results

def score(mock):
    """{label: Counter of rows, and of rows each tool flagged}"""
    out = defaultdict(Counter)
    for rows in mock.values():
        for r, hit in zip(rows, ours(rows)):
            c = out[r["label"]]
            c["rows"] += 1
            c["ours"] += hit
            c.update(t for t in TOOLS if r[t] == "1")
    return out


def show(found):
    wanted = ["chimera", "chimera, 3 pieces", "member", "near member"]
    print("share flagged".ljust(20) + "".join(f"{w} ({found[w]['rows']:,})".rjust(26) for w in wanted))
    for t, name in {"ours": "DataMine", **TOOLS}.items():
        print(name.ljust(20) + "".join(f"{found[w][t]:,} = {100 * found[w][t] / found[w]['rows']:.1f}%".rjust(26) for w in wanted))


def example(mock, members, run="SRR5314337", region="ITS1", copies=163):
    rows = mock[run, region]
    names = members[rows[0]["community"], region]
    i = next(i for i, r in enumerate(rows) if r["label"] == "chimera" and r["copies"] == copies)
    f = e.fusions([r["sequence"] for r in rows], [r["copies"] for r in rows])[i]
    for title, r in (("left parent", rows[f.left]), ("right parent", rows[f.right]), ("chimera", rows[i])):
        print(f">{title}, {r['copies']} copies, {names.get(r['sequence'], 'not a member')}\n{r['sequence']}")
    held = [k for k, v in mock.items() if any(r["sequence"] == rows[i]["sequence"] for r in v)]
    print(f"join between bases {f.join_from} and {f.join_to}, {f.margin} differences from the nearer parent, in {len(held)} datasets")


if __name__ == "__main__":
    a = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    a.add_argument("--labels", action="store_true")
    a.add_argument("--example", action="store_true")
    a = a.parse_args()
    data = read_mock()
    if a.example:
        example(data, read_members())
    else:
        if a.labels and check_labels(data, read_members()):
            sys.exit(1)
        show(score(data))
