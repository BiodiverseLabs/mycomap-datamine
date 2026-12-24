import collections
import os
import random
import shutil
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import fungal_marks as marks  # noqa: E402

needs_vsearch = pytest.mark.skipif(not shutil.which("vsearch"), reason="needs vsearch")
FUNGUS, SHRIMP = "1;2759;4751;1;2;3;4;5", "1;2759;33208;6;7;8;9;10"


def changed(s, *places):
    return "".join({"A": "C", "C": "A", "G": "T", "T": "G"}[b] if i in places else b for i, b in enumerate(s))


def bases(seed, n=200):
    return "".join(random.Random(seed).choices("ACGT", k=n))


def test_a_mark_needs_a_clear_margin_and_something_close():
    assert [marks.decide(*x) for x in ((99, 97), (99, 97.5), (90, 93), (0, 85), (79, 0), (0, 0))] == [1, 2, 3, 3, 2, 2]


def test_gut_fungi_are_compared_with_the_window_around_theirs_too(tmp_path):
    (tmp_path / "r.tsv").write_text(f"A\t28S_AGF\tF\tNeocallimastix frontalis\t{FUNGUS}\tACGT\nB\t28S_D2\tN\tPenaeus sp.\t{SHRIMP}\tGGGG\n")
    held = marks.load(tmp_path / "r.tsv")
    assert [r[3] for r in held["28S_AGF"]] == ["ACGT", "GGGG"] and [r[3] for r in held["28S_D2"]] == ["GGGG"]


def test_a_wider_group_is_hidden_together():
    assert marks.group("1;2;3;4;5;6;7;8;9;10;11;12", "Amanita muscaria", "genus") == "Amanita"
    assert marks.group("1;2;3;4;5;6;7;8;9;10;11;12", "Amanita muscaria", "wider group") == "1;2;3;4;5;6;7;8"


@needs_vsearch
def test_the_nearest_reference_decides(tmp_path):
    query, fungus, shrimp = str(tmp_path / "q"), bases(1), bases(2)
    marks.write(query, [changed(fungus, 50, 120), shrimp, bases(3)])
    near = [marks.nearest(query, held, str(tmp_path / "w"), 1) for held in ([fungus], [shrimp])]
    assert near[0][0] == 99 and near[1][1] == 100 and 2 not in near[0] and 2 not in near[1]


@needs_vsearch
def test_a_fungus_filed_as_its_shrimp_is_left_out(tmp_path):
    fungus, shrimp = bases(1), bases(2)
    row = lambda name, kind, species, s: (name, "18S_V4", kind, species, FUNGUS if kind == "F" else SHRIMP, s)  # noqa: E731
    rows = [row("F1", "F", "Mucor hiemalis", fungus), row("F2", "F", "Rhizopus stolonifer", changed(fungus, 9)), row("N1", "N", "Penaeus vannamei", changed(fungus, 80)),
            row("N2", "N", "Litopenaeus setiferus", shrimp), row("N3", "N", "Farfantepenaeus aztecus", changed(shrimp, 40))]
    assert marks.misfiled(rows, str(tmp_path / "w"), 1) == {"N1"}
    assert not collections.Counter(os.listdir(tmp_path)), "nothing is left behind"
