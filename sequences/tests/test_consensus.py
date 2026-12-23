import random
import sys
from pathlib import Path

import duckdb
import pytest

sys.path.insert(0, str(Path(__file__).parents[1]))
import consensus  # noqa: E402
import derive  # noqa: E402
import write_run  # noqa: E402
from common import reverse_complement, sequence_key  # noqa: E402

R = random.Random(5)
dna = lambda n: "".join(R.choice("ACGT") for _ in range(n))
FLANKS = {"ssu_end": dna(16), "s58_start": dna(16), "s58_end": dna(16), "lsu_start": dna(16)}
GENE = dna(125)
ITS1, ITS2 = dna(180), dna(170)
FULL = dna(20) + FLANKS["ssu_end"] + ITS1 + FLANKS["s58_start"] + GENE + FLANKS["s58_end"] + ITS2 + FLANKS["lsu_start"] + dna(20)


def noisy(s, error):
    return "".join(R.choice("ACGT".replace(b, "")) if R.random() < error else b for b in s)


@pytest.fixture
def make(tmp_path):
    (tmp_path / "f.tsv").write_text("boundary\tflank\treach\tshift\tsupport\n" +
                                    "".join(f"{b}\t{f}\t0\t0\t9\n" for b, f in FLANKS.items()))

    def run(name, reads, q, keep_quality=True):
        reads = [r if i % 2 else reverse_complement(r) for i, r in enumerate(reads)]
        (tmp_path / "x.fastq").write_text("".join(f"@{i}\n{r}\n+\n{(chr(32 + q) + chr(34 + q)) * (len(r) // 2) + chr(33 + q) * (len(r) % 2)}\n" for i, r in enumerate(reads)))
        write_run.write_run(name, tmp_path, single=tmp_path / "x.fastq")
        derive.derive(name, tmp_path, tmp_path / "f.tsv")
        if not keep_quality:
            (tmp_path / f"{name}.read_quality.parquet").unlink()
        return consensus.make(name, tmp_path, tmp_path / "f.tsv")
    return tmp_path, run


def ask(d, name, columns, extra=""):
    return duckdb.execute(f"select {columns} from '{d}/{name}.parquet' {extra}").fetchall()


@pytest.mark.parametrize("keep_quality", (True, False))
def test_built_from_reads_with_errors(make, keep_quality):
    d, run = make
    report = run("N", [noisy(FULL, 0.012) for _ in range(30)], 20, keep_quality)
    assert {r: (x["status"], x["consensus"]) for r, x in report.items()} == {r: ("built", 1) for r in consensus.REGIONS}
    got = {r: rest for r, *rest in ask(d, "N.consensus", "region::varchar, sequence, sequence_key, reads_used, exact_copies, strength")}
    assert got["ITS1"][:2] == [ITS1, sequence_key(ITS1)] and got["ITS2"][0] == ITS2 and ITS1 in got["ITS"][0]
    exact = dict(ask(d, "N.observations", "region::varchar, sum(copies)::int", f"where sequence in ('{ITS1}', '{ITS2}') group by 1"))
    assert (got["ITS1"][3], got["ITS2"][3]) == (exact["ITS1"], exact["ITS2"]) and got["ITS"][4] == "strong"
    assert ask(d, "N.consensus_reads", "count(*)", "where region = 'ITS1'") == [(got["ITS1"][2],)]
    assert ask(d, "N.observations", "sum(copies)", "where region = 'ITS1' and left_edge = right_edge") == ask(
        d, "N.consensus_run", "pieces", "where region = 'ITS1'")


def test_poor_runs_and_runs_without_scores(make):
    d, run = make
    reads = [noisy(FULL, 0.01) for _ in range(12)]
    assert {x["status"] for x in run("bad", reads, 12).values()} == {"too many errors"}
    assert {x["status"] for x in run("middling", reads, 15).values()} == {"experimental"}
    assert {x["status"] for x in run("flat", ["ACGT" * 100], 20).values()} == {"too few reads"}
    pieces = [(None, 1, ITS1, 9)]
    assert consensus.status_of(pieces) == ("no quality scores", None)
    assert ask(d, "bad.consensus_run", "status, pieces_used", "where region = 'ITS'") == [("too many errors", 0)]


def test_a_close_exact_version_is_reported():
    twin = ITS1[:90] + ("A" if ITS1[90] != "A" else "C") + ITS1[91:]
    pieces = [(0.005, i, noisy(ITS1, 0.004), 1) for i in range(1, 100)] + [(0.005, 100, twin, 4)]
    exact = {ITS1: 40, twin: 4}
    rows, links, used = consensus.build("N", "ITS1", pieces, exact)
    assert [r[1] for r in rows] == [ITS1] and rows[0][8] == [sequence_key(twin)] and used == 103


def test_weak_and_strong():
    pieces = [(0.01, i, noisy(ITS1, 0.03), 1) for i in range(1, 30)]
    (row,), _, _ = consensus.build("N", "ITS1", pieces, {})
    assert row[4] == "weak"
    (row,), _, _ = consensus.build("N", "ITS", pieces, {})
    assert row[4] == "strong"


def test_support_counts_built_runs_of_samples_only(make):
    d, run = make
    good = [FULL] + [noisy(FULL, 0.01) for _ in range(15)]
    for name, q in (("a", 25), ("b", 25), ("c", 25), ("m", 25), ("e", 15)):
        run(name, good, q)
    (d / "runs.csv").write_text("run,sample,study,control_role\na,s1,A,sample\nb,s2,A,sample\nc,s3,B,sample\nm,s4,C,mock\ne,s5,D,sample\n")
    consensus.support(duckdb.connect(), d / "s.parquet", f"{d}/*.consensus.parquet", f"{d}/*.observations.parquet", d / "runs.csv")
    assert ask(d, "s", "samples, studies, strong_studies, studies_without_exact", "where region = 'ITS1'") == [(3, 2, 2, 0)]


def test_observations_must_come_from_the_same_flank_list(make):
    d, run = make
    run("N", [FULL] * 6, 25)
    (d / "newer.tsv").write_text((d / "f.tsv").read_text())
    with pytest.raises(ValueError, match="run derive.py"):
        consensus.make("N", d, d / "newer.tsv")
