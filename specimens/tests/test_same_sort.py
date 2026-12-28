"""A run whose original files are of an older sort than its sequences is told from one whose files fit."""
import json
import sys
from pathlib import Path

import pytest

sys.path[:0] = [str(Path(__file__).parent.parent), str(Path(__file__).parent)]
import same_sort  # noqa: E402
import wells  # noqa: E402
from test_wells import record  # noqa: E402


def text(names):
    return "".join(record(n, "ACGT") for n in names)


def run_of(monkeypatch, files, saved):
    """files: {(plate, well): names of the reads in the original file}. saved: the same for the reads behind the well's sequence."""
    listed = [dict(plate=p, well=w, kind="specimen", sequences=[i], reads=[dict(name=f"{p}-{w}.fastq", url=f"https://x.test/{p}-{w}.fastq")]) for i, (p, w) in enumerate(files, 1)]
    number = {str(i): key for i, key in enumerate(files, 1)}

    def fetch(folder, file):
        plate, well = file["name"].removesuffix(".fastq").split("-")
        path = f"{folder}/{wells.local_name(file)}"
        Path(path).write_text(text(files[int(plate), well]))
        return path

    def get(url):
        parts = url.split("/")
        if parts[-1] == "fastq":
            return json.dumps({"files": [{"downloadUrl": f"/api/sequences/{parts[-2]}/fastq/0"}]}).encode()
        return (record("CLUSTER_BOUNDARY_1:x", "NN", "!") + text(saved[number[parts[-3]]])).encode()
    monkeypatch.setattr(wells, "fetch_one", fetch)
    monkeypatch.setattr(same_sort, "get", get)
    return dict(id=7, name="Run7", version=2, wells=listed)


ONE = {(1, "A01"): [f"a{i}" for i in range(50)], (1, "B01"): [f"b{i}" for i in range(50)], (2, "A01"): [f"c{i}" for i in range(50)]}


def test_a_run_fits_when_the_reads_of_its_sequences_are_in_the_files_of_the_same_wells(monkeypatch):
    found = same_sort.check(run_of(monkeypatch, ONE, {k: v[:20] for k, v in ONE.items()}))
    assert (found["fits"], found["wanted"], found["found"]) == ("yes", 60, 60)
    assert found["plates"] == {"1": [2, 40, 40, 100], "2": [1, 20, 20, 50]}


def test_one_plate_of_another_sort_is_enough_for_a_run_not_to_fit(monkeypatch):
    saved = {k: v[:20] for k, v in ONE.items()}
    saved[2, "A01"] = [f"x{i}" for i in range(20)]
    found = same_sort.check(run_of(monkeypatch, ONE, saved))
    assert found["fits"] == "no" and found["plates"]["2"] == [1, 20, 0, 50] and found["plates"]["1"][2] == 40


@pytest.mark.parametrize("there, fits", [(100, "yes"), (99, "yes"), (95, "doubtful"), (80, "no")])
def test_a_few_missing_reads_make_it_doubtful(monkeypatch, there, fits):
    names = [f"r{i}" for i in range(100)]
    assert same_sort.check(run_of(monkeypatch, {(1, "A01"): names[:there]}, {(1, "A01"): names}))["fits"] == fits


def test_a_plate_with_nothing_to_compare_leaves_the_run_unknown(monkeypatch):
    entry = run_of(monkeypatch, ONE, ONE)
    entry["wells"][2]["sequences"] = []
    entry["wells"].append(dict(plate=2, well="C01", kind="specimen", sequences=[99], reads=[]))
    found = same_sort.check(entry)
    assert (found["fits"], found["reads_without_sequences"], found["sequences_without_reads"]) == ("unknown", 1, 1)
