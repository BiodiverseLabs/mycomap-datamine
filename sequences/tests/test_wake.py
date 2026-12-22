import random
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[1]))
import wake  # noqa: E402
from common import reverse_complement  # noqa: E402

random.seed(5)
rand = lambda n: "".join(random.choice("ACGT") for _ in range(n))
A, B, GENE = rand(180), rand(150), rand(160)
INDEX = wake.make_index([("ITS1", A), ("ITS2", B), ("ITS1", A[20:120])])


def test_whole_sequences_are_found_on_either_strand():
    read = rand(30) + A + GENE + B + rand(20)
    want = [("ITS1", False, 30, 210), ("ITS2", False, 370, 520)]
    assert wake.find(read, INDEX) == want
    assert wake.find(reverse_complement(read), INDEX) == [(g, True, i, j) for g, _, i, j in want]


def test_one_changed_base_or_a_cut_end_does_not_match():
    changed = A[:90] + ("A" if A[90] != "A" else "C") + A[91:]
    assert wake.find(rand(30) + changed, wake.make_index([("ITS1", A)])) == []
    assert wake.find(rand(30) + A[:-1], wake.make_index([("ITS1", A)])) == []


def test_joined_reads_stay_asleep():
    assert wake.find(A + rand(40) + A, INDEX) == []
    assert wake.find(A + rand(40) + reverse_complement(A), INDEX) == []
    assert wake.find(A + rand(40) + reverse_complement(B), INDEX) == []
