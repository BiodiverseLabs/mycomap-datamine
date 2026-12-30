import itertools
import math
import random
import sys
from pathlib import Path

import duckdb
import pytest

sys.path.insert(0, str(Path(__file__).parents[1]))
import boundaries  # noqa: E402
import derive  # noqa: E402
import learn_flanks  # noqa: E402
import write_run  # noqa: E402
from common import insert_sorted, read_id, reverse_complement, sequence_id, sequence_key  # noqa: E402

random.seed(7)
rand = lambda n: "".join(random.choice("ACGT") for _ in range(n))
SSU, S58, LSU = rand(40), rand(158), rand(40)
ITS1, ITS2 = rand(200), rand(180)
FULL = SSU + ITS1 + S58 + ITS2 + LSU
KNOWN = {SSU[-16:]: [("ssu_end", 0, 9)], S58[:16]: [("s58_start", 0, 9)],
          S58[-16:]: [("s58_end", 0, 9)], LSU[:16]: [("lsu_start", 0, 9)]}
GENES = {"5.8S": {S58[i:i + 16] for i in range(143)}}
FLANKS = boundaries.Flanks(KNOWN, GENES)


def pieces(s):
    p = boundaries.place(s, FLANKS)
    s = reverse_complement(s) if p.reversed else s
    return p.status, {(n, s[i:j], l, r) for n, i, j, l, r in boundaries.regions(s, p.cuts, FLANKS)}


def test_full_read_gives_three_regions_on_either_strand():
    want = {("ITS1", ITS1, "closed", "closed"), ("ITS2", ITS2, "closed", "closed"),
            ("ITS", ITS1 + S58 + ITS2, "closed", "closed")}
    assert pieces(FULL) == ("placed", want)
    assert pieces(reverse_complement(FULL)) == ("placed", want)


def test_partial_reads_say_which_end_is_open():
    assert pieces((S58 + ITS2)[-250:-60])[1] == {("ITS2", ITS2[:-60], "closed", "open")}
    assert pieces((ITS2 + LSU)[50:])[1] == {("ITS2", ITS2[50:], "open", "closed")}


def test_unrecognised_inner_boundary_is_missed_not_guessed():
    broken = SSU + ITS1 + "T" + S58[:5] + "NN" + S58[7:] + ITS2 + LSU
    status, got = pieces(broken)
    assert status == "incomplete"
    assert ("ITS2", ITS2, "closed", "closed") in got
    assert all("missed" in p for p in got if p[0] == "ITS1")


def test_58s_is_never_stored_as_its2():
    # The end of 5.8S is too different to recognise, and nothing before it was found (reported by the pilot thread).
    status, got = pieces(S58[60:-12] + rand(12) + ITS2 + LSU)
    assert status == "incomplete"
    assert [p[2:] for p in got] == [("missed", "closed")]


def test_flank_one_base_away_is_accepted():
    changed = S58[:-5] + ("A" if S58[-5] != "A" else "C") + S58[-4:]
    assert ("ITS2", ITS2, "closed", "closed") in pieces(SSU + ITS1 + changed + ITS2 + LSU)[1]


def test_read_without_flanks_is_unplaced():
    assert boundaries.place(rand(250), FLANKS).status == "unplaced"


def test_two_joined_copies_are_never_stored_as_one():
    assert pieces(FULL + rand(20) + FULL) == ("joined", set())
    assert pieces(FULL + reverse_complement(FULL)) == ("joined", set())
    assert pieces(FULL + reverse_complement(S58 + ITS2)) == ("joined", set())


def test_a_chanterelles_longer_58s_is_one():
    longer = S58[:80] + rand(45) + S58[80:]
    assert pieces(SSU + ITS1 + longer + ITS2 + LSU) == ("placed", {("ITS1", ITS1, "closed", "closed"), ("ITS2", ITS2, "closed", "closed"), ("ITS", ITS1 + longer + ITS2, "closed", "closed")})
    assert pieces(SSU + ITS1 + S58[:80] + rand(90) + S58[80:] + ITS2 + LSU) == ("conflict", set())


def test_an_its1_that_ends_like_58s_is_no_joined_copy():
    """As in Leotia."""
    like = rand(16)
    flanks = boundaries.Flanks({**KNOWN, like: [("s58_end", 0, 2)]}, GENES)
    its1 = ITS1 + like + rand(20)
    p = boundaries.place(SSU + its1 + S58 + ITS2 + LSU, flanks)
    cuts = [p.cuts[b] for b in boundaries.ORDER]
    assert (p.status, cuts) == ("placed", [40, 40 + len(its1), 40 + len(its1) + 158, 40 + len(its1) + 158 + 180])
    assert boundaries.place(SSU + its1 + rand(60) + S58 + ITS2 + LSU, flanks).status == "joined", "further from the start it may be another copy"


def test_chanterelles_are_cut_by_the_newest_list():
    flanks = boundaries.load(sorted(Path(boundaries.__file__).parent.glob("flanks-*.tsv"))[-1])
    for end, start in itertools.product(("CTGGCTGAGGGTAATG", "CTGGTTGAGGGCAATG", "CTGGCTGAGGGCAACG"), ("GGGTTACCTCAGGTCAGAGAAGACTACCCG", "ATATTGCCTCAGCTCAGAGAAGACCACCCG")):
        read = "GTATCT" + end + ITS2 + start
        for s in (read, reverse_complement(read)):
            p = boundaries.place(s, flanks)
            o = reverse_complement(s) if p.reversed else s
            assert [(n, o[i:j], *e) for n, i, j, *e in boundaries.regions(o, p.cuts, flanks)] == [("ITS2", ITS2, "closed", "closed")]


def test_ids_match_seqhesion_rules():
    assert read_id(FULL) == read_id(reverse_complement(FULL))
    assert sequence_id(ITS2) != sequence_id(reverse_complement(ITS2))
    assert sequence_key(ITS2).hex == sequence_id(ITS2)[:32]


def test_similar_flanks_get_the_same_cut():
    late = S58[-15:] + "A"                              # the same place, cut one base later
    got = learn_flanks.snap({S58[-16:]: 50, late: 3}, "s58_end")
    assert got[S58[-16:]] == (0, 50) and got[late] == (-1, 3)


def test_single_58s_anchor_is_not_trusted():
    row = {"SSU": "1-27", "ITS1": "28-169", "5.8S": "170-213", "ITS2": "214-251", "LSU": "-"}
    assert set(learn_flanks.trusted_cuts(row)) == {"ssu_end"}


def fastq(path, seqs):
    path.write_text("".join(f"@r.{i} M1:7:FC1:2:3:4:5 length={len(s)}\n{s}\n+\n{'I' * len(s)}\n" for i, s in enumerate(seqs)))
    return str(path)


@pytest.fixture
def run(tmp_path):
    flanks = tmp_path / "t.tsv"
    flanks.write_text("boundary\tflank\treach\tshift\tsupport\n" + "".join(f"{v[0][0]}\t{k}\t0\t0\t9\n" for k, v in KNOWN.items())
                      + "".join(f"5.8S\t{x}\t0\t0\t9\n" for x in GENES["5.8S"]))
    noise = rand(200)
    r1, r2 = S58[-60:] + ITS2[:120], reverse_complement(ITS2[90:] + LSU)
    write_run.write_run("R", tmp_path, joined=fastq(tmp_path / "m", [S58 + ITS2 + LSU] * 3 + [noise]),
                        r1=fastq(tmp_path / "1", [r1] * 2), r2=fastq(tmp_path / "2", [r2] * 2))
    derive.derive("R", tmp_path, flanks)
    return lambda table, what="*": duckdb.sql(f"select {what} from '{tmp_path}/R.{table}.parquet'").fetchall()


def test_run_round_trip(run):
    assert run("run_report", "joined, unjoined, distinct_reads, seen_once, quality_kind, flowcells") == [
        (4, 2, 4, 1, "constant", ["M1:FC1:2"])]
    assert run("pairs", "copies") == [(2,)]
    full = run("observations", "region, sequence, left_edge, right_edge, copies, copies_mate")
    assert ("ITS2", ITS2, "closed", "closed", 3, 0) in full


def test_an_unjoined_pair_counts_once(run):
    partial = [r for r in run("observations", "left_edge, right_edge, copies - copies_mate") if "open" in r]
    assert sorted(partial) == [("closed", "open", 2), ("open", "closed", 0)]


def test_unplaced_single_read_is_deferred(run):
    assert ("deferred", 1) in run("placements", "status, count(*) over (partition by status)")


def test_recutting_without_base_quality_keeps_scores_that_still_apply(tmp_path):
    flanks = tmp_path / "t.tsv"
    lines = [f"{v[0][0]}\t{k}\t0\t0\t9\n" for k, v in KNOWN.items()]
    flanks.write_text("boundary\tflank\treach\tshift\tsupport\n" + "".join(lines))
    s = S58 + ITS2 + LSU
    (tmp_path / "m").write_text("".join(f"@r.{i} x\n{s}\n+\n{('5I?+' * len(s))[i:len(s) + i]}\n" for i in range(3)))
    write_run.write_run("Q", tmp_path, joined=str(tmp_path / "m"))
    get = lambda: duckdb.sql("select region, sequence, left_edge, right_edge, copies, ee_mean, ee_min "
                             f"from '{tmp_path}/Q.observations.parquet' order by all").fetchall()
    derive.derive("Q", tmp_path, flanks)
    before = get()
    assert before and all(r[5] is not None for r in before)
    (tmp_path / "Q.read_quality.parquet").unlink()
    derive.derive("Q", tmp_path, flanks)
    assert get() == before
    moved = [x.replace("\t0\t0\t9", "\t0\t1\t9") if x.startswith("lsu_start") else x for x in lines]
    flanks.write_text("boundary\tflank\treach\tshift\tsupport\n" + "".join(moved))
    derive.derive("Q", tmp_path, flanks)
    after = get()
    assert [r[:2] for r in after] != [r[:2] for r in before]
    assert all((r in before) or r[5] is None for r in after)


def test_quality_of_repeated_and_single_reads(tmp_path):
    single, repeated = rand(40), rand(50)
    copies = [(single, [2, 40, 93, 0] * 10), (repeated, [10] * 50), (reverse_complement(repeated), [20] * 25 + [30] * 25),
              (repeated, [40] * 50)]
    path = tmp_path / "s"
    path.write_text("".join(f"@r.{i} x\n{s}\n+\n{''.join(chr(33 + q) for q in quals)}\n" for i, (s, quals) in enumerate(copies)))
    write_run.write_run("Q", tmp_path, single=str(path))
    got = {s: rest for s, *rest in duckdb.sql(f"""select sequence, copies, ee_mean, ee_min, quality7
        from '{tmp_path}/Q.reads.parquet' join '{tmp_path}/Q.read_quality.parquet' using (run, read_no)""").fetchall()}
    for original in (single, repeated):
        stored = min(original, reverse_complement(original))
        each = [[10 ** (-q / 10) for q in (quals if s == stored else quals[::-1])] for s, quals in copies
                if s in (original, reverse_complement(original))]
        mean = [sum(x) / len(each) for x in zip(*each)]
        n, ee_mean, ee_min, quality7 = got[stored]
        assert n == len(each) and ee_mean == pytest.approx(sum(mean)) and ee_min == pytest.approx(min(map(sum, each)))
        assert quality7 == "".join(str(min(int(min(-10 * math.log10(e) + 1e-6, 41)) // 6, 6)) for e in mean)


ODD = rand(12)                                               # an end of 5.8S the list does not know
UNKNOWN = SSU + ITS1 + S58[:-12] + ODD + ITS2 + LSU
ADDED = {UNKNOWN[len(SSU + ITS1 + S58) - 16:][:16]: [("s58_end", 0, 5)]}


def test_added_flanks_only_fill_in_missing_boundaries():
    more = boundaries.Flanks(KNOWN, GENES, added=ADDED)
    before, after = boundaries.place(UNKNOWN, FLANKS), boundaries.place(UNKNOWN, more)
    assert (before.status, after.status) == ("incomplete", "placed")
    assert after.cuts == before.cuts | {"s58_end": len(SSU + ITS1 + S58)}
    assert boundaries.place(reverse_complement(UNKNOWN), more) == boundaries.Placement("placed", True, after.cuts)
    # A read the list already finished stays as it was, even where an added flank sits in it.
    inside = {ITS2[50:66]: [("lsu_start", 0, 5)], ITS1[50:66]: [("s58_end", 0, 5)]}
    assert boundaries.place(FULL, boundaries.Flanks(KNOWN, GENES, added=inside)) == boundaries.place(FULL, FLANKS)
    # Found twice, far apart: two copies joined, so nothing is filled in.
    twice = UNKNOWN + rand(60) + next(iter(ADDED)) + rand(30)
    assert boundaries.place(twice, more) == boundaries.place(twice, FLANKS)


def test_added_flanks_never_change_a_counted_piece():
    # ITS2 with an open left end is already counted. A new flank inside it would shorten it, so it is not used.
    s = ITS2[40:] + LSU
    more = boundaries.Flanks(KNOWN, GENES, added={s[20:36]: [("s58_end", 0, 5)]})
    assert boundaries.place(s, more) == boundaries.place(s, FLANKS)


def test_a_later_date_never_moves_what_an_earlier_one_cut():
    flank = next(iter(ADDED))
    late = {"2026-12-23": ADDED, "2026-12-26+": {flank: [("s58_end", 3, 99)]}}
    assert boundaries.place(UNKNOWN, boundaries.Flanks(KNOWN, GENES, added=late)) == boundaries.place(UNKNOWN, boundaries.Flanks(KNOWN, GENES, added=ADDED))


def test_a_date_with_a_plus_may_shorten_a_piece_with_an_open_end():
    s = S58[70:-12] + ODD + ITS2 + LSU                      # the read starts inside 5.8S, which nothing here recognises
    flanks = boundaries.Flanks(KNOWN)
    assert boundaries.regions(s, boundaries.place(s, flanks).cuts, flanks)[0][3:] == ("open", "closed")
    more = boundaries.Flanks(KNOWN, added={"2026-12-26+": ADDED})
    p = boundaries.place(s, more)
    assert [(n, s[i:j], *e) for n, i, j, *e in boundaries.regions(s, p.cuts, more)] == [("ITS2", ITS2, "closed", "closed")]
    # A piece cut at both ends stays, whatever flank sits in it.
    inside = boundaries.Flanks(KNOWN, added={"2026-12-26+": {ITS2[50:66]: [("s58_end", 0, 5)]}})
    whole = S58 + ITS2 + LSU
    assert boundaries.place(whole, inside) == boundaries.place(whole, flanks)


def test_an_alga_is_cut_the_same_whichever_copy_of_a_mixed_primer_its_read_ends_with():
    # Poteriospumella, DM6FEACF488ED6. ITS2ngs is a mix, and lies on the anchor of the 5.8S start.
    its1 = ("CCATACTACCAAAACCAATTTGCAAAGCAGGAATCGGGCGACCGTAGTACTGCTTTGTTCGTCTCGTGATACCTATCACACATCTATTATCCACTATGCTTCGAATACGATG"
            "TAGTCCAGGCGTCATTGCCGAGACAGAAGTATGTGAAGATACCAACTATTACCCCGAGAACTTCGTCGAAATCTGTCGTCAGACATGATTGAAATATATCAATGACCAA")
    flanks = boundaries.load(sorted(Path(boundaries.__file__).parent.glob("flanks-*.tsv"))[-1])
    ssu = next(f for f, hits in flanks.known.items() if hits[0][:2] == ("ssu_end", 0))
    for mix in itertools.product("CT", "AC", "G", "CT", "AG", "A", "A"):
        s = ssu + its1 + "ACAGTTTCAGCAACGAATGTCTAGGTTCCTACAACGATGAAGAACG" + "".join(mix)
        for read in (s, reverse_complement(s)):
            p = boundaries.place(read, flanks)
            o = reverse_complement(read) if p.reversed else read
            assert [(n, o[i:j], *e) for n, i, j, *e in boundaries.regions(o, p.cuts, flanks)] == [("ITS1", its1, "closed", "closed")], mix


def test_extending_the_list_keeps_old_rows_and_drops_stray_flanks(tmp_path):
    old = tmp_path / "old.tsv"
    old.write_text("boundary\tflank\treach\tshift\tsupport\n" + "".join(f"{v[0][0]}\t{k}\t0\t0\t9\n" for k, v in KNOWN.items()))
    cuts = {"s58_start": 240, "s58_end": 398, "lsu_start": 578}
    good = [(UNKNOWN, cuts)] * 5
    new = learn_flanks.extend(boundaries.load(old), good)
    assert new == {("s58_end", next(iter(ADDED))): (0, 5)}
    stray = UNKNOWN[:-20] + next(iter(ADDED)) + UNKNOWN[-20:]
    assert not learn_flanks.extend(boundaries.load(old), good + [(stray, cuts)])
    learn_flanks.write_extended(old, "2026-12-23", new, tmp_path / "new.tsv")
    got = boundaries.load(tmp_path / "new.tsv")
    assert got.known == boundaries.load(old).known and got.added == [(ADDED, False)]


def test_files_do_not_depend_on_parts_or_processes(tmp_path):
    flanks = tmp_path / "t.tsv"
    flanks.write_text("boundary\tflank\treach\tshift\tsupport\n" + "".join(f"{v[0][0]}\t{k}\t0\t0\t9\n" for k, v in KNOWN.items()))
    versions = [FULL] + [FULL[:i] + "A" + FULL[i + 1:] for i in range(60, 500, 40)] + [rand(90), ""]

    def reads(name, cut):
        with open(tmp_path / name, "w") as f:
            for i in range(300):
                s = cut(random.choice(versions))
                s = reverse_complement(s) if i % 3 == 0 else s
                f.write(f"@r.{i} M1:7:FC:{i % 2}:1:1:1\n{s}\n+\n{''.join(chr(33 + random.randrange(2, 41)) for _ in s)}\n")
        return str(tmp_path / name)

    files = {"joined": reads("m", lambda s: s), "r1": reads("f", lambda s: s[:250]), "r2": reads("r", lambda s: s[-250:])}
    got = []
    for name, jobs, size, part in (("whole", 1, 10**9, 10**6), ("parts", 2, 20_000, 7)):
        d = tmp_path / name
        write_run.write_run("P", d, **files, jobs=jobs, part_bytes=size)
        derive.derive("P", d, flanks, jobs=jobs, part=part)
        assert not [x for x in d.iterdir() if x.name.startswith(".")]
        got.append([duckdb.sql(f"select * {'exclude (finished_at)' if x == 'run_report' else ''} from '{d}/P.{x}.parquet'").fetchall()
                    for x in ("reads", "read_quality", "pairs", "run_report", "placements", "observations")]
                   + [(d / "P.todo.fa").read_text()])
    assert got[0] == got[1] and all(got[0][:6])


def test_sorting_in_slices_gives_the_same_order():
    con = duckdb.connect()
    con.execute("create type read_kind as enum ('joined', 'single', 'r1', 'r2')")
    con.execute("create table loose (kind read_kind, copies int, sequence varchar)")
    rows = [(random.choice(write_run.KINDS), random.choice((1, 1, 1, 2, 2, 3, 40)), rand(8)) for _ in range(500)]
    con.executemany("insert into loose values (?, ?, ?)", rows + rows[:20])
    for size in (1, 7, 60, 10**6, None):
        con.execute("create or replace table tidy as from loose where false")
        insert_sorted(con, "tidy", "loose", "kind", rows=size)
        assert con.execute("from tidy").fetchall() == sorted(rows + rows[:20], key=lambda r: (write_run.KINDS.index(r[0]), -r[1], r[2]))
