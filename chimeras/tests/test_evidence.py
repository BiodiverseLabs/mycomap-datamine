import random
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parents[1]))
import evidence as e

random.seed(1)


def dna(n):
    return "".join(random.choice("ACGT") for _ in range(n))


SHARED = dna(40)
A = dna(120) + SHARED + dna(100)
B = dna(110) + SHARED + dna(105)
FUSED = A[:160] + B[150:]


def test_fusion_finds_parents_and_join():
    f = e.fusions([A, B, FUSED], [100, 80, 5])
    assert f[0] is None and f[1] is None
    assert (f[2].left, f[2].right) == (0, 1)
    assert f[2].join_from <= 160 <= f[2].join_to
    assert f[2].margin >= e.MARGIN


def test_parents_must_be_more_abundant():
    assert e.fusions([FUSED, A, B], [100, 80, 5])[0] is None
    assert e.fusions([A, B, FUSED], [9, 9, 5])[2] is None


def test_one_base_variant_has_low_margin():
    variant = A[:50] + ("A" if A[50] != "A" else "C") + A[51:]
    other = variant[:60] + dna(200)
    f = e.fusions([A, other, variant], [100, 80, 5])
    assert f[2].margin == 1


def test_unsorted_input_is_refused():
    with pytest.raises(ValueError):
        e.fusions([A, B], [1, 2])


def test_edit_distance():
    a, b = (e.pack([s])[0] for s in ("ACGTACGT", "ACTACGGT"))
    assert e.edit_distance(a, b) == 2


def test_shape():
    end, start = dna(16), dna(16)
    flanks = {end: [("ssu_end", 16)], start: [("lsu_start", 0)]}
    one = end + dna(300) + start
    assert e.shape(one, flanks) == "ok"
    assert e.shape(e.reverse_complement(one), flanks) == "ok"
    assert e.shape(one + dna(20) + one, flanks) == "repeated"
    assert e.shape(one + e.reverse_complement(one), flanks) == "both strands"
    assert e.shape(dna(200), flanks) == "no boundary"


def test_rare_parent_still_counts():
    assert e.parents_present(FUSED, [A, B])
    assert not e.parents_present(FUSED, [A, dna(300)])
    own_error = FUSED[:-1] + ("A" if FUSED[-1] != "A" else "C")
    assert not e.parents_present(FUSED, [own_error, A])


def test_copying_error_on_a_chimera():
    wrong = FUSED[:30] + ("A" if FUSED[30] != "A" else "C") + FUSED[31:]
    sequences, copies = [A, B, FUSED, wrong], [100, 80, 20, 3]
    found = e.fusions(sequences, copies)
    assert found[3] is None
    assert e.copies_of_suspects(sequences, copies, found) == [None, None, None, 2]


def test_verdict():
    assert e.verdict([]) == "no evidence"
    assert e.verdict([9]) == "suspected"
    assert e.verdict([9, 7], without_parents=1) == "disputed"
    assert e.verdict([9], without_parents=2) == "seen without parents"
    assert e.verdict([1, 2], without_parents=1) == "too close to call"
    assert e.verdict([9], voucher_specimens=2) == "matches specimens"
