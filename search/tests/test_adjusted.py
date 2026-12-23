"""Adjusted identity must come out as the package adjusted-identity (Josh Walker) has it. Needs `cargo build --release` first."""
import os
import random
import subprocess

import pytest

adjusted_identity = pytest.importorskip("adjusted_identity")
TOOL = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "target", "release", "its-search")


def altered(s, r, rate):
    out = []
    for i, b in enumerate(s):
        x = r.random()
        if x < rate:
            out.append(r.choice("ACGT"))
        elif x < 1.5 * rate:
            out.append(b * r.randint(2, 4))                   # a longer run of one base
        elif x < 2 * rate:
            out.append(s[i - 1:i + 1] * r.randint(1, 4))      # a pair repeated
        elif x < 2.5 * rate:
            out.append(b + "".join(r.choices("ACGT", k=r.randint(1, 12))))
        elif x < 2.7 * rate:
            out.append(r.choice("RYKMSWBDHVN"))
        elif x > 3.7 * rate:
            out.append(b)
    return "".join(out)


def test_same_differences_and_places_as_the_package():
    r = random.Random(3)
    pairs = []
    for i in range(20000):
        s = "".join(r.choices(r.choice(["ACGT", "ACGT", "AT", "AACGT"]), k=r.randint(20, 120)))
        pairs.append((altered(s, r, 0.02), altered(s, r, r.choice([0.01, 0.05, 0.12]))))
    rows = "".join(f"{i}\t{q}\t{t}\n" for i, (q, t) in enumerate(pairs))
    out = subprocess.run([TOOL, "adjusted"], input=rows, capture_output=True, text=True, check=True).stdout.splitlines()
    assert len(out) == len(pairs)
    freed = 0
    for line in out:
        _, edits, scored, q, t = line.split("\t")
        if not q:
            continue
        want = adjusted_identity.score_alignment(q, t)
        assert (int(edits), int(scored)) == (want.mismatches, want.scored_positions), f"\n{q}\n{t}"
        freed += int(edits) < sum(a != b for a, b in zip(q, t))
    assert freed > 1000
