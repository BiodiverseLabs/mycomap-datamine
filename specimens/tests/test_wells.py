"""One made-up run of two specimens, from its saved files to what each well holds."""
import json
import random
import sys
from pathlib import Path

import duckdb
import pytest

sys.path[:0] = [str(Path(__file__).parent.parent)]
import wells  # noqa: E402

draw = random.Random(7)


def rand(n):
    return "".join(draw.choice("ACGT") for _ in range(n))


def change(s, *places):
    for i in places:
        s = s[:i] + "ACGT"["ACGT".index(s[i]) - 1] + s[i + 1:]
    return s


SSU, S58, LSU = rand(60), rand(158), rand(80)
FLANKS = {"ssu_end": SSU[-16:], "s58_start": S58[:16], "s58_end": S58[-16:], "lsu_start": LSU[:16]}
ITS1, MAIN = rand(180), rand(200)
VARIANT = change(MAIN, 20, 60, 100, 140, 180)          # 2.5% away
ERROR = change(MAIN, 90)
OTHER1, OTHER = rand(170), rand(190)                   # the main sequence of the second specimen
ONCE = rand(185)


def whole(its2, its1=ITS1):
    return SSU + its1 + S58 + its2 + LSU


def record(name, bases, quality="I"):
    return f"@{name} 0,0 pool=x\n{bases}\n+\n{quality * len(bases)}\n"


@pytest.fixture(scope="module")
def run(tmp_path_factory):
    d = tmp_path_factory.mktemp("run")
    (d / "files").mkdir()
    marker = "@CLUSTER_BOUNDARY_1:x:reads=100\nNNNNNNNNNN\n+\n!!!!!!!!!!\n"
    main = [record(f"m{i}", whole(MAIN)) for i in range(60)]
    texts = {
        "a": marker + "".join(main + [record(f"e{i}", whole(ERROR)) for i in range(4)] + [record("noisy", whole(rand(200)), "#")]),
        "b": "".join(main[:5] + [record(f"v{i}", whole(VARIANT)) for i in range(25)] + [record(f"o{i}", whole(OTHER, OTHER1)) for i in range(12)] + [record("one", whole(ONCE))]),
        "wrong": "".join(record(f"w{i}", whole(rand(190))) for i in range(3)),
        "c": "".join(record(f"c{i}", whole(OTHER, OTHER1)) for i in range(30)),
        "d": "".join(record(f"d{i}", whole(MAIN)) for i in range(8)),
    }
    files = {k: {"name": f"{k}.fastq", "url": f"https://example.org/{k}?signed=1"} for k in texts}
    for k, f in files.items():
        (d / "files" / wells.local_name(f)).write_text(texts[k])

    def sequence(i, observation, read, bases, file, flags=()):
        return dict(id=i, observation=observation, record_read=read, flags=list(flags), plate="1", well="A01", bases=bases, fastq=[files[file]])
    mixed = MAIN[:100] + "N" + MAIN[101:]
    (d / "reads.json").write_text(json.dumps({"run": "Run1", "reads_from": "saved", "sequences": [
        sequence(1, "inat:1", "main", whole(mixed), "a"), sequence(2, "inat:1", "other", whole(OTHER, OTHER1), "b", ["contaminant"]), sequence(3, "inat:1", None, whole(ONCE), "wrong", ["wrong"]),
        sequence(4, "inat:2", "main", whole(OTHER, OTHER1), "c"), sequence(5, "inat:3", None, whole(MAIN), "d"), dict(sequence(6, "inat:4", None, whole(MAIN), "d"), trashed=True)]}))
    flanks = d / "flanks-test.tsv"
    flanks.write_text("boundary\tflank\treach\tshift\tsupport\n" + "".join(f"{b}\t{f}\t0\t0\t9\n" for b, f in FLANKS.items()))
    wells.cut(d, flanks, 2)
    wells.sort(d, flanks, 2)
    return d


def find(run, observation, sequence):
    row = duckdb.execute(f"select * from '{run}/finds.parquet' where observation = ? and sequence = ?", [observation, sequence]).fetchone()
    return row and dict(zip(wells.FINDS, row))


def test_the_files_of_a_specimen_are_read_once_each_and_without_the_marker(run):
    rows = duckdb.execute(f"select observation, files, reads from '{run}/wells.parquet' order by 1").fetchall()
    assert rows == [("inat:1", 2, 60 + 4 + 1 + 25 + 12 + 1), ("inat:2", 1, 30), ("inat:3", 1, 8)], "a file on the wrong specimen or in the Trash is not that specimen's"


def test_a_specimens_own_variants_and_other_organisms_are_told_apart(run):
    main, variant, other = (find(run, "inat:1", s) for s in (MAIN, VARIANT, OTHER))
    assert (main["belongs"], main["standing"], main["reads"], main["differs"]) == ("own", "kept", 60, 0), "a mixed letter agrees with the bases it stands for"
    assert (variant["belongs"], variant["standing"], variant["reads"], variant["in_consensus"]) == ("own", "kept", 25, False)
    assert (other["belongs"], other["standing"], other["in_consensus"]) == ("other", "kept", True)


def test_likely_errors_and_single_reads_are_kept_and_say_so(run):
    error, once = find(run, "inat:1", ERROR), find(run, "inat:1", ONCE)
    assert (error["belongs"], error["standing"], error["error_of"]) == ("own", "error", MAIN)
    assert (once["belongs"], once["standing"], once["reads"]) == ("other", "few", 1)
    noisy = duckdb.execute(f"select sum(reads) from '{run}/finds.parquet' where observation = 'inat:1' and region = 'ITS2'").fetchone()[0]
    assert noisy == 60 + 4 + 25 + 12 + 1, "a read with too many expected errors gives no sequence"


def test_what_is_another_wells_main_sequence_may_be_a_stray(run):
    assert find(run, "inat:1", OTHER)["stray_of"] == "inat:2"
    assert find(run, "inat:2", OTHER)["stray_of"] == "", "a specimen is no stray in its own well"


def test_without_a_validated_sequence_nothing_is_called_own_or_other(run):
    assert find(run, "inat:3", MAIN)["belongs"] == "unsorted"


def test_an_its1_and_its2_are_linked_only_by_one_read(run):
    links = {(a, b): n for a, b, n in duckdb.execute(f"select its1, its2, reads from '{run}/links.parquet' where observation = 'inat:1'").fetchall()}
    assert (links[ITS1, MAIN], links[OTHER1, OTHER]) == (60, 12)
    assert (OTHER1, MAIN) not in links and (ITS1, OTHER) not in links


def test_a_whole_wells_run_reads_each_well_apart():
    info = {"reads_from": "whole wells", "sequences": [], "wells": [
        {"plate": 1, "well": "A01", "kind": "specimen", "observation": "inat:1", "reads": [{"name": "x.fastq.gz", "url": "u"}]}, {"plate": 2, "well": "A01", "kind": "specimen", "observation": "inat:1", "reads": [{"name": "y.fastq.gz", "url": "v"}]},
        {"plate": 1, "well": "B01", "kind": "empty", "observation": None, "reads": [{"name": "z.fastq.gz", "url": "w"}]}, {"plate": 1, "well": "C01", "kind": "edna"}]}
    assert [(w["observation"], w["plate"], w["kind"]) for w in wells.wells_of(info)] == [("inat:1", "1", "specimen"), ("inat:1", "2", "specimen"), ("", "1", "empty")]


def test_a_signed_address_is_the_same_file_the_next_day():
    assert wells.local_name({"name": "a.fastq.gz", "url": "https://x/a?sig=1"}) == wells.local_name({"name": "a.fastq.gz", "url": "https://x/a?sig=2"})


def test_a_file_that_does_not_match_its_checksum_is_refused(tmp_path, monkeypatch):
    source = tmp_path / "s.fastq"
    source.write_text(record("r", "ACGT"))
    monkeypatch.setattr(wells.time, "sleep", lambda s: None)
    with pytest.raises(OSError, match="checksum"):
        wells.fetch_one(tmp_path, {"name": "s.fastq", "url": source.as_uri(), "md5": "0" * 32})
    assert Path(wells.fetch_one(tmp_path, {"name": "s.fastq", "url": source.as_uri(), "size": source.stat().st_size})).read_text() == source.read_text()
