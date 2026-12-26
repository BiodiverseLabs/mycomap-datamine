"""The sample sheet, and one made-up pool from FASTQ files to an outcome for every read."""
import json
import random
import sys
from pathlib import Path

import duckdb
import pytest

HERE = Path(__file__).parent
sys.path[:0] = [str(HERE.parent)]
import process  # noqa: E402
import sheet  # noqa: E402

random.seed(5)


def rand(n):
    return "".join(random.choice("ACGT") for _ in range(n))


def one_off(s, i):
    return s[:i] + "ACGT"["ACGT".index(s[i]) - 1] + s[i + 1:]


SSU, S58, LSU = rand(60), rand(158), rand(80)
FLANKS = {"ssu_end": SSU[-16:], "s58_start": S58[:16], "s58_end": S58[-16:], "lsu_start": LSU[:16]}
ITS1, LISTED, FLAGGED, TWICE, ONCE = rand(180), rand(170), rand(170), rand(170), rand(170)


def write_sheet(path, rows, columns=("SampleID",)):
    path.write_text("\t".join(columns) + "\n" + "".join("\t".join(r) + "\n" for r in rows))
    return path


def test_the_sheet_names_samples_replicates_and_blanks(tmp_path):
    rows = [("P1.01-A01-Oak 3",), ("P2.01-A01-Oak 3",), ("P1.02-B01-Empty",), ("P1.03-C01-Tube was originally empty",)]
    files = ["P1.01-A01-Oak_3.fastq", "P2.01-A01-Oak_3.fastq", "P1.02-B01-Empty.fastq"]
    wells, problems, notes = sheet.read(write_sheet(tmp_path / "s.tsv", rows), files)
    assert not problems
    assert [(w.plate, w.well, w.sample, w.role, w.file) for w in wells] == [
        ("P1", "A01", "Oak 3", "sample", files[0]), ("P2", "A01", "Oak 3", "sample", files[1]), ("P1", "B01", "Empty", "blank", files[2]),
        ("P1", "C01", "Tube was originally empty", "sample", None)]
    assert len(notes) == 3          # a well without a file, a blank by its name, and replicates of an unknown kind


def test_the_sheet_says_what_is_wrong(tmp_path):
    columns = ("SampleID", "ReplicateKind", "WellRole")
    rows = [("P1.01-A01-x", "pcr", "Blank"), ("P1.01-A01-x", "", ""), ("P1.02-B01-y", "tube", "control")]
    wells, problems, _ = sheet.read(write_sheet(tmp_path / "s.tsv", rows, columns), ["P1.01-A01-x.fastq", "other.fastq"])
    assert (wells[0].kind, wells[0].role, wells[0].assumed) == ("PCR", "blank", False)
    assert len(problems) == 4 and any("twice" in p for p in problems) and any("other.fastq" in p for p in problems)
    assert "SampleID" in sheet.read(write_sheet(tmp_path / "t.tsv", [("x",)], ("Name",)), [])[1][0]


@pytest.fixture(scope="module")
def pool(tmp_path_factory):
    d = tmp_path_factory.mktemp("pool")
    (d / "fastq").mkdir()

    def read(its2, its1=ITS1):
        return SSU + its1 + S58 + its2 + LSU

    main = rand(175)
    wells = {
        "P1.01-A01-Oak": [(read(main), "I")] * 40 + [(read(one_off(main, 90)), "I")]                 # a kept sequence, and a read with one error
        + [(read(LISTED), "I"), (read(FLAGGED), "I"), (read(TWICE), "I"), (read(ONCE), "I")]
        + [(read(rand(170), rand(180)), "#"), (rand(400), "I"), (rand(100), "I")],                    # too many errors, no ITS, tiny
        "P1.02-B01-Elm": [(read(TWICE), "I")],
    }
    for name, reads in wells.items():
        (d / "fastq" / f"{name}.fastq").write_text("".join(f"@r{i}\n{s}\n+\n{q * len(s)}\n" for i, (s, q) in enumerate(reads)))
    write_sheet(d / "sheet.tsv", [(n,) for n in wells])
    flanks = d / "flanks-test.tsv"
    flanks.write_text("boundary\tflank\treach\tshift\tsupport\n" + "".join(f"{b}\t{f}\t0\t0\t9\n" for b, f in FLANKS.items()))
    duckdb.execute(f"""copy (select * from (values ('ITS2', '{LISTED}', null), ('ITS2', '{FLAGGED}', 900)) t(region, sequence, neighbour_copies))
        to '{d}/known.parquet' (format parquet)""")
    process.cut(d, d / "sheet.tsv", d / "fastq", flanks, 2)
    return d, flanks, main, sum(map(len, wells.values()))


def outcome(pool, sequence):
    return duckdb.execute(f"select distinct outcome from '{pool}/pieces.parquet' where region = 'ITS2' and sequence = '{sequence}' order by 1").fetchall()


def test_every_read_has_one_outcome(pool):
    d, flanks, main, reads = pool
    totals = process.count(d, flanks, d / "known.parquet", 2)
    assert sum(totals.values()) == reads and totals == json.loads((d / "outcomes.json").read_text())
    assert (totals["errors"], totals["no ITS"], totals["tiny"]) == (1, 1, 1)


def test_the_rules_for_leftover_reads(pool):
    d, flanks, main, _ = pool
    process.count(d, flanks, d / "known.parquet", 2)
    assert outcome(d, main) == [("kept",)]
    assert outcome(d, one_off(main, 90)) == [("placed",)]
    assert outcome(d, LISTED) == [("matched",)]             # one read, but DataMine lists it without a flag
    assert outcome(d, FLAGGED) == [("flagged",)]
    assert outcome(d, TWICE) == [("repeated",)]             # one read in each of two wells is not a singleton
    assert outcome(d, ONCE) == [("singleton",)]


def test_a_pool_is_counted_with_the_list_it_was_cut_with(pool):
    d, flanks, *_ = pool
    with pytest.raises(SystemExit):
        process.count(d, flanks.with_name("flanks-other.tsv"), None, 1)
