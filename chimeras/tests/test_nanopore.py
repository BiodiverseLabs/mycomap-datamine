import random
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[1]))
import nanopore as o

R = random.Random(3)


def dna(n):
    return "".join(R.choice("ACGT") for _ in range(n))


def read(s, error=0.01):
    out = []
    for b in s:
        x = R.random()
        if x < error / 3:
            continue
        out.append(R.choice("ACGT") if x < 2 * error / 3 else b)
        if x > 1 - error / 3:
            out.append(R.choice("ACGT"))
    return "".join(out)


def swap(s, i):
    return s[:i] + {"A": "C", "C": "A", "G": "T", "T": "G"}[s[i]] + s[i + 1:]


SHARED = dna(60)
A, B = dna(220) + SHARED + dna(220), dna(210) + SHARED + dna(230)
FUSED = A[:250] + B[240:]


def test_consensus_removes_read_errors():
    got = o.consensus([read(A) for _ in range(40)] + [read(B) for _ in range(20)])
    assert {s for s, _ in got} == {A, B}
    assert [n for _, n in got] == [40, 20]


def test_consensus_can_list_its_reads():
    reads = [read(A) for _ in range(20)] + [read(B) for _ in range(10)] + [dna(500)]
    got = dict(o.consensus(reads, members=True))
    assert got == {A: list(range(20)), B: list(range(20, 30))}


def test_one_base_apart_stays_two_sequences():
    twin = swap(A, 100)
    assert {s for s, _ in o.consensus([read(A) for _ in range(40)] + [read(twin) for _ in range(20)])} == {A, twin}


def test_rare_version_with_two_differences_is_kept():
    twin = swap(swap(A, 100), 300)
    assert twin in {s for s, _ in o.consensus([read(A) for _ in range(90)] + [read(twin) for _ in range(14)])}


def test_chimeric_read_is_suspected_and_real_reads_are_not():
    parents = o.Parents([(A, 40), (B, 20)])
    for _ in range(10):
        r = read(FUSED)
        call = parents.test(r)
        assert o.suspected(call, len(r)) and (call.left, call.right) == (0, 1)
        assert all(not o.suspected(parents.test(r), len(r)) for r in (read(A), read(B)))


def test_read_far_from_every_parent_is_not_suspected():
    r = dna(500)
    assert not o.suspected(o.Parents([(A, 40), (B, 20)]).test(r), len(r))


def test_fused_consensus_is_not_used_as_a_parent():
    parents, fused = o.without_fused([(A, 40), (B, 30), (FUSED, 6)])
    assert fused == [(FUSED, 6)] and len(parents) == 2
    assert o.without_fused([(A, 40), (B, 30), (FUSED, 25)])[1] == []


def test_many_fused_sequences_do_not_hide_the_real_parents():
    crowd = [(A[:i] + B[i - 10:], 20) for i in range(222, 280, 6)]
    rare = (A[:251] + B[241:], 5)
    parents, fused = o.without_fused(crowd + [(A, 100), (B, 90), rare])
    assert sorted(parents) == sorted([(A, 100), (B, 90)]) and rare in fused


def test_nothing_in_nothing_out():
    assert o.consensus([]) == []


def test_a_tie_goes_to_the_first_on_every_processor():
    """numpy's usual sorting orders equal values differently with other vector instructions, and the same reads must always give the same sequences."""
    read = "ACGTTGCAAGCTTAGGCATCGATTACGGATCCATGCAAGTCCGATTGCA"
    many = [read[:20] + "G" + read[21:]] * 40
    assert nanopore.nearest(read, many, nanopore.word_table(many), len(many), 5) == (0, 1)
