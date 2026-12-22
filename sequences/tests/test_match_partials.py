import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[1]))
from match_partials import match  # noqa: E402

A, B, RARE = "ACGTACGTAA", "ACGTACGTCC", "ACGTACGTAC"
COMPLETE = {"ITS2": [(A, 3, 2), (B, 2, 1), (RARE, 1, 1)]}


def one(sequence, side):
    return list(match([("ITS2", sequence, side)], COMPLETE))[0][3:]


def test_rare_variants_do_not_make_a_partial_ambiguous():
    assert one("ACGTACGTA", "right") == (2, 1, 1, A)


def test_several_fits_support_none():
    assert one("ACGTACGT", "right") == (3, 2, 1, None)


def test_open_start_matches_the_end():
    assert one("GTCC", "left") == (1, 1, 0, B)


def test_one_different_base_is_no_fit():
    assert one("ACGTACTTA", "right") == (0, 0, 0, None)


def test_the_same_bases_still_fit():
    assert one(A, "right") == (1, 1, 1, A)


def test_region_without_complete_sequences():
    assert list(match([("ITS1", "ACGT", "right")], COMPLETE)) == [("ITS1", "ACGT", "right", 0, 0, 0, None)]
