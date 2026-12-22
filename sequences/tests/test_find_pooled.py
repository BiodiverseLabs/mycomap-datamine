import itertools
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from find_pooled import PRIMERS, barcodes, count_prefixes  # noqa: E402

P = PRIMERS["ITS1F"]
BODY = "ACGTTGCAAGCTTGACCATG" * 6


def find(prefixes, copies=100):
    total, by = count_prefixes([(p + P + BODY, copies, False) for p in prefixes])
    return barcodes(total, by["ITS1F"], "ITS1F", set())


def test_many_barcodes_are_found_and_misreads_are_not_counted():
    codes = ["ACGAGTGCGT", "ACGCTCGACA", "AGACGCACTC", "AGCACTGTAG", "ATCAGACACG"]
    total, by = count_prefixes([(c + P + BODY, 200, False) for c in codes] + [("ACGAGTGCGA" + P + BODY, 9, False)])
    found, share, _ = barcodes(total, by["ITS1F"], "ITS1F", set())
    assert sorted(found) == sorted(codes) and share > 0.98


def test_one_barcode_is_one_sample():
    assert find(["ACGAGTGCGT"] * 5) is None


def test_random_bases_are_not_barcodes():
    words = ["".join(w) for w in itertools.product("ACGT", repeat=5)]
    assert find(words) is None


def test_spacers_of_several_lengths_are_not_barcodes():
    assert find(["ACGT", "TACGTA", "GATACGTC", "CTGATACGTG", "TTCTGATACGTA"]) is None


def test_no_prefix():
    assert find([""] * 5) is None
