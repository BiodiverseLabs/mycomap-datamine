import sys
from pathlib import Path

import duckdb
import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))
import flag_contaminants as f

KIT, SOIL, SPLASH, OTHER = "ACGT" * 20, "GGCA" * 20, "TTGC" * 20, "CATG" * 20


@pytest.fixture
def data(tmp_path):
    """Four labs, each with 4 blanks and 10 samples. KIT is in every blank. SOIL is in every sample and half of the blanks.
    SPLASH fills the blanks of one lab only."""
    runs, rows = [], []
    for lab in range(4):
        for i in range(14):
            run, blank = f"L{lab}R{i}", i < 4
            runs.append((run, f"S{lab}", f"Lab {lab}", "negative" if blank else "sample"))
            seen = {OTHER: 1000}
            if blank:
                seen[KIT] = 400
                seen[KIT[:-1] + "A"] = 8                      # one base from KIT and 50 times rarer
                if i < 2:
                    seen[SOIL] = 100
                if lab == 0:
                    seen[SPLASH] = 3000
            else:
                seen[SOIL] = 800
            rows += [(run, "ITS2", s, "closed", "closed", n, 0) for s, n in seen.items()]
    o = pd.DataFrame(rows, columns=["run", "region", "sequence", "left_edge", "right_edge", "copies", "copies_mate"])
    r = pd.DataFrame(runs, columns=["run", "study", "center", "control_role"])
    r.to_csv(tmp_path / "runs.csv", index=False)
    duckdb.connect().register("o", o).execute(f"copy o to '{tmp_path / 'o.parquet'}'")
    return f.load(tmp_path / "o.parquet", tmp_path / "runs.csv")


def results(data):
    depth, present = data
    return f.score(f.by_study(depth, present, (depth.control_role == "negative").values)).set_index("sequence").result


def test_flags_what_is_in_the_blanks_of_many_labs(data):
    assert results(data)[KIT] == "likely contaminant"


def test_a_real_fungus_that_reaches_blanks_is_not_flagged(data):
    assert results(data)[SOIL] == "in blanks, not more than in samples"


def test_one_lab_is_not_enough(data):
    assert results(data)[SPLASH] == "in blanks, too few labs"


def test_copying_errors_are_left_out(data):
    assert KIT[:-1] + "A" not in set(data[1].sequence)


def test_shuffled_labels_find_nothing(data):
    depth, present = data
    found = [(f.score(f.by_study(depth, present, f.shuffled(depth, np.random.default_rng(i)))).result == "likely contaminant").sum() for i in range(10)]
    assert sum(found) <= 1


def test_shuffling_keeps_the_number_of_blanks(data):
    depth, _ = data
    s = pd.Series(f.shuffled(depth, np.random.default_rng(0))).groupby(depth.study.values).sum()
    assert set(s) == {4}


@pytest.mark.parametrize("a, b, apart", [("ACGT", "ACCT", True), ("ACGT", "ACT", True), ("ACT", "ACGT", True), ("ACGT", "ACGT", False), ("ACGT", "TCGA", False), ("ACGTT", "ACG", False)])
def test_one_base_apart(a, b, apart):
    assert f.one_base_apart(a, b) == apart
