"""The search must cut a pasted sequence exactly where sequences/boundaries.py cuts the reads."""
import os
import random
import subprocess
import sys

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
SEQUENCES = os.path.join(HERE, "..", "..", "sequences")
TOOL = os.path.join(HERE, "..", "target", "release", "its-search")
FLANKS = os.path.join(SEQUENCES, "flanks-2026-12-22.tsv")


@pytest.mark.skipif(not os.path.exists(FLANKS), reason="needs the sequences folder")
def test_same_cuts_as_the_reads():
    sys.path.insert(0, SEQUENCES)
    import boundaries
    flanks = boundaries.load(FLANKS)
    r = random.Random(5)
    bases = lambda n: "".join(r.choices("ACGT", k=n))
    by_boundary = {b: [f for f, hits in flanks.known.items() if hits[0][0] == b] for b in boundaries.ORDER}
    with_n = [f for pieces in flanks.genes.values() for f in sorted(pieces) if "N" in f]
    genes = with_n + sorted(flanks.genes["LSU"])[:len(with_n)]
    reads = []
    for _ in range(400):
        parts = [bases(20)]
        for b, gap in zip(boundaries.ORDER, (r.randint(30, 250), 125, r.randint(30, 250), 30)):
            flank = r.choice(by_boundary[b])
            if r.random() < 0.3:                              # one base off, or missing
                at = r.randrange(16)
                flank = flank[:at] + r.choice(["", *"ACGT"]) + flank[at + 1:]
            parts += [flank if r.random() < 0.9 else "", bases(gap)]
        read = "".join(parts)
        if r.random() < 0.2:                                  # a piece of gene, perhaps with an unread base, inside ITS2
            read = read[:-60] + r.choice(genes) + read[-60:]
        if r.random() < 0.1:                                  # two copies joined
            read += read
        reads.append(boundaries.reverse_complement(read) if r.random() < 0.5 else read)
    rows = "".join(f"{i}\t{s}\n" for i, s in enumerate(reads))
    out = subprocess.run([TOOL, "cut", FLANKS], input=rows, capture_output=True, text=True, check=True).stdout
    found = {}
    for line in out.splitlines():
        key, *piece = line.split("\t")
        found.setdefault(int(key), set()).add(tuple(piece))
    statuses = set()
    for i, s in enumerate(reads):
        p = boundaries.place(s, flanks)
        o = boundaries.reverse_complement(s) if p.reversed else s
        pieces = {(p.status, name, left, right, o[a:b]) for name, a, b, left, right in boundaries.regions(o, p.cuts, flanks) if name != "ITS"}
        assert found[i] == (pieces or {(p.status, "", "", "", "")})
        statuses.add(p.status)
    assert {"placed", "incomplete", "joined"} <= statuses
