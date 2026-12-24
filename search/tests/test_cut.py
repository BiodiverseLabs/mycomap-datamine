"""The search must cut a pasted sequence exactly where sequences/boundaries.py cuts the reads."""
import os
import random
import subprocess
import sys

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
SEQUENCES = os.path.join(HERE, "..", "..", "sequences")
TOOL = os.path.join(HERE, "..", "target", "release", "its-search")


@pytest.mark.skipif(not os.path.exists(SEQUENCES), reason="needs the sequences folder")
@pytest.mark.parametrize("version", ["2026-12-22", "2026-12-23"])
def test_same_cuts_as_the_reads(version):
    sys.path.insert(0, SEQUENCES)
    import boundaries
    listed = os.path.join(SEQUENCES, f"flanks-{version}.tsv")
    flanks = boundaries.load(listed)
    r = random.Random(5)
    bases = lambda n: "".join(r.choices("ACGT", k=n))
    by_boundary = {b: [f for f, hits in flanks.known.items() if hits[0][0] == b] for b in boundaries.ORDER}
    later = {b: [f for f, hits in flanks.added.items() if hits[0][0] == b] for b in boundaries.ORDER}
    with_n = [f for pieces in flanks.genes.values() for f in sorted(pieces) if "N" in f]
    genes = with_n + sorted(flanks.genes["LSU"])[:len(with_n)]
    reads = []
    for _ in range(1500):
        parts = [bases(20)]
        for b, gap in zip(boundaries.ORDER, (r.randint(30, 250), 125, r.randint(30, 250), 30)):
            flank = r.choice(later[b] if later[b] and r.random() < 0.3 else by_boundary[b])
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
    out = subprocess.run([TOOL, "cut", listed], input=rows, capture_output=True, text=True, check=True).stdout
    found = {}
    for line in out.splitlines():
        key, *piece = line.split("\t")
        found.setdefault(int(key), set()).add(tuple(piece))
    statuses, filled = set(), 0
    for i, s in enumerate(reads):
        p = boundaries.place(s, flanks)
        o = boundaries.reverse_complement(s) if p.reversed else s
        pieces = {(p.status, name, left, right, o[a:b]) for name, a, b, left, right in boundaries.regions(o, p.cuts, flanks) if name != "ITS"}
        assert found[i] == (pieces or {(p.status, "", "", "", "")})
        statuses.add(p.status)
        filled += p != boundaries.place_known(s, flanks)
    assert {"placed", "incomplete", "joined"} <= statuses
    assert (filled > 50) == bool(flanks.added)  # boundaries that only the flanks added later show


@pytest.mark.skipif(not os.path.exists(SEQUENCES), reason="needs the sequences folder")
def test_same_windows_as_the_reads():
    sys.path.insert(0, SEQUENCES)
    import boundaries
    import windows
    listed = os.path.join(SEQUENCES, "windows-2026-12-23b.tsv")
    flanks = windows.load(listed)
    r = random.Random(7)
    bases = lambda n: "".join(r.choices("ACGT", k=n))
    shown = {name: [(f, shift) for f, hits in flanks.known.items() for b, shift, _ in hits if b == name] for name in windows.NAMES.values()}
    reads = []
    for _ in range(1500):
        order = [windows.NAMES[b] for b in windows.ORDER if b[0].startswith(r.choice(["18S", "28S", ""]))]
        first = r.randrange(len(order))
        parts = [bases(20)]
        for name in order[first:first + r.randint(1, 8)]:
            flank, _ = r.choice(shown[name])
            if r.random() < 0.3:
                at = r.randrange(16)
                flank = flank[:at] + r.choice(["", *"ACGT"]) + flank[at + 1:]
            parts += [flank if r.random() < 0.85 else "", bases(r.randint(5, 150))]
        if r.random() < 0.05:
            parts[1:1] = [parts[1], bases(60)]
        read = "".join(parts)
        if r.random() < 0.05:
            read += read
        reads.append(boundaries.reverse_complement(read) if r.random() < 0.5 else read)
    out = subprocess.run([TOOL, "cut", listed], input="".join(f"{i}\t{s}\n" for i, s in enumerate(reads)), capture_output=True, text=True, check=True).stdout
    found = {}
    for line in out.splitlines():
        key, *piece = line.split("\t")
        found.setdefault(int(key), set()).add(tuple(piece))
    statuses, names = set(), set()
    for i, s in enumerate(reads):
        p = windows.place(s, flanks)
        o = boundaries.reverse_complement(s) if p.reversed else s
        pieces = {(p.status, name, left, right, o[a:b]) for name, a, b, left, right in (windows.regions(o, p.cuts) if p.status == "placed" else [])}
        assert found[i] == (pieces or {(p.status, "", "", "", "")})
        statuses.add(p.status)
        names |= {x[1] for x in pieces}
    assert statuses == {"placed", "unplaced", "joined", "conflict"} and names == set(windows.WINDOWS)
