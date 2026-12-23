import random
import sys
from pathlib import Path

import duckdb
import pytest

sys.path.insert(0, str(Path(__file__).parents[1]))
import derive  # noqa: E402
import learn_windows  # noqa: E402
import windows  # noqa: E402
import write_run  # noqa: E402
from boundaries import Flanks  # noqa: E402
from common import reverse_complement  # noqa: E402

random.seed(11)
rand = lambda n: "".join(random.choice("ACGT") for _ in range(n))
YEAST = {"18S": rand(1800), "28S": rand(3396)}
LIST = Path(windows.__file__).with_name("windows-2026-12-23b.tsv")


def window(name):
    gene, start, end = windows.WINDOWS[name]
    return YEAST[gene][start:end]


def around(name, before=30, after=30):
    gene, start, end = windows.WINDOWS[name]
    return YEAST[gene][start - before:end + after]


def flanks_of(rows):
    known = {}
    for b, flank, shift, n in rows:
        known.setdefault(flank, []).append((windows.NAMES[b], shift, n))
    return Flanks(known)


@pytest.fixture(scope="module")
def rows():
    return learn_windows.learn(YEAST, list(YEAST.values()) * 2)


def cut(s, flanks):
    p = windows.place(s, flanks)
    s = reverse_complement(s) if p.reversed else s
    return p.status, {(w, s[i:j], left, right) for w, i, j, left, right in windows.regions(s, p.cuts)}


def test_every_window_is_cut_where_yeast_has_it_on_either_strand(rows):
    flanks = flanks_of(rows)
    for gene, s in YEAST.items():
        want = {(w, window(w), "closed", "closed") for w, x in windows.WINDOWS.items() if x[0] == gene and w != "28S_AGF"}
        assert cut(s, flanks) == cut(reverse_complement(s), flanks) == ("placed", want)


def test_partial_and_foreign_reads(rows):
    flanks = flanks_of(rows)
    v4 = window("18S_V4")
    assert cut(around("18S_V4")[:-60], flanks) == ("placed", {("18S_V4", v4[:-30], "closed", "open")})
    assert cut(around("18S_V4")[60:], flanks) == ("placed", {("18S_V4", v4[30:], "open", "closed")})
    assert cut(rand(300), flanks) == ("unplaced", set())
    assert cut(around("18S_V4") * 2, flanks)[0] == "joined"


def test_a_window_that_runs_past_an_unknown_boundary_is_left_out(rows):
    gene, start, end = windows.WINDOWS["28S_D1"]
    s = YEAST["28S"]
    broken = s[start - 40:end - 16] + rand(32) + s[end + 16:700]        # the end of D1 can't be recognised
    assert {x[0] for x in cut(broken, flanks_of(rows))[1]} == {"28S_D2"}


def test_a_read_that_starts_inside_v5_still_gives_its_end_whole(rows):
    whole, late = window("18S_V5"), YEAST["18S"][970:1120]
    assert cut(around("18S_V5"), flanks_of(rows)) == (
        "placed", {("18S_V5", whole, "closed", "closed"), ("18S_V5S", window("18S_V5S"), "closed", "closed")})
    assert cut(late, flanks_of(rows)) == (
        "placed", {("18S_V5", late[:-38], "open", "closed"), ("18S_V5S", window("18S_V5S"), "closed", "closed")})


def test_other_dna_teaches_nothing():
    """The end of V9 has little of the gene after it, so what is lined up is short and must fit as well as a long stretch."""
    assert all(learn_windows.carry(YEAST[gene], x, end, rand(400)) is None
               for gene, *ends in windows.WINDOWS.values() for end, x in enumerate(ends) for _ in range(20))


def test_gut_fungi_are_cut_between_their_primers():
    middle = rand(150)
    s = "GCGTTTAACACCACTGTTGTT" + middle + reverse_complement("GTCAACATCCTAAGCGTAGGTA")
    assert cut(s, windows.load(LIST)) == ("placed", {("28S_AGF", middle, "closed", "closed")})


def test_the_same_bases_are_cut_in_one_place():
    b, s = ("28S_D2", 0), rand(40)
    support = {(b, s[4:20], 16): 50, (b, s[6:22], 16): 9, (b, s[18:34], 16): 3, (b, s[6:22], 0): 2}
    assert set(learn_windows.settled(support)) == {(b, s[4:20], 16), (b, s[18:34], 16), (b, s[6:22], 0)}


def test_derive_with_windows(tmp_path):
    reads = [YEAST["18S"][600:850]] * 3 + [reverse_complement(YEAST["18S"][600:850]), rand(300)]
    (tmp_path / "s").write_text("".join(f"@r.{i} x\n{s}\n+\n{'I' * len(s)}\n" for i, s in enumerate(reads)))
    write_run.write_run("R", tmp_path, single=str(tmp_path / "s"))
    path = tmp_path / "w.tsv"
    path.write_text("boundary\tflank\tshift\tsupport\n" + "".join(
        f"{windows.NAMES[b]}\t{f}\t{shift}\t{n}\n" for b, f, shift, n in learn_windows.learn(YEAST, list(YEAST.values()) * 2)))
    derive.derive("R", tmp_path, path, out=tmp_path / "cut")
    read = lambda table, what: duckdb.sql(f"select {what} from '{tmp_path}/cut/R.{table}.parquet'").fetchall()
    assert read("observations", "region::varchar, sequence, copies, rules") == [("18S_V4", window("18S_V4"), 4, "w+2")]
    assert sorted(read("placements", "status::varchar")) == [("placed",), ("unplaced",)]     # both strands are one read
    assert set(read("window_cuts", "region::varchar, cut_start, cut_end")) == {("18S_V4", 42, 189)}
    assert not list(tmp_path.glob("**/*.todo.fa"))
