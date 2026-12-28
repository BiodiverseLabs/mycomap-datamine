"""Which ordinary GenBank records of fungi vote on a name."""
import sys
from pathlib import Path

import pytest

sys.path[:0] = [str(Path(__file__).parent.parent)]
import ordinary  # noqa: E402

RECORD = {"id": "AB1", "name": "Russula alba", "kind": "specimen", "voucher": "X 1"}


def judged(**more):
    return ordinary.judged(RECORD | more, {"russula rubra": "Russula sp."}, {"MM1"}, {"AB9"})


def test_a_named_record_of_a_specimen_or_culture_votes():
    assert judged() == judged(name="Russula alba,") == judged(mycomap="MM2") == judged(clone="c1") == judged(voucher=None, strain="CBS 1", clone="c1") == ordinary.KEPT
    assert judged(voucher=None, kind="unsaid") == ordinary.KEPT, "a record that says little, but not that it is a clone"


@pytest.mark.parametrize("more", [
    {"kind": "environmental"}, {"flags": ["UNVERIFIED"]}, {"name": "Russula sp."}, {"name": "Russula rubra"}, {"name": "Helotiales sp. 'root associated fungus 3'"},
    {"voucher": None, "clone": "c1"}, {"isolate": "OTU_12"}, {"isolate": "soilOTU12"}, {"mycomap": "MM1"}, {"id": "AB9"}])
def test_records_that_do_not_vote(more):
    assert judged(**more) != ordinary.KEPT


def test_a_record_far_from_all_others_of_its_name_does_not_vote():
    assert ordinary.contradicts("Russula alba", {"Russula alba"}, {"Mucor albus"})
    assert not ordinary.contradicts("Russula alba", {"Russula alba"}, {"Russula alba", "Mucor albus"})
    assert not ordinary.contradicts("Russula alba", {"Mucor albus"}, {"Mucor albus"}), "nothing to compare it with"


def test_a_copy_of_a_type_record_votes_only_for_a_name_without_another_record():
    kept = {"A": {"Russula alba": {"NR_1", "AB2"}}, "C": {"Russula alba": {"NR_3"}}, "G": {"Russula rubra": {"NR_4"}}, "T": {"Mucor albus": {"NR_5"}, "Mucor niger": {"NR_6"}}}
    assert ordinary.without_copies(kept, {"Mucor albus"}, lambda name: name) == 3
    assert kept == {"A": {"Russula alba": {"AB2"}}, "G": {"Russula rubra": {"NR_4"}}, "T": {"Mucor niger": {"NR_6"}}}
