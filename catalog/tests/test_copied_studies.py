import random
import sys
from pathlib import Path

import duckdb

sys.path.insert(0, str(Path(__file__).parents[1]))
import copied_studies as cs  # noqa: E402

rnd = random.Random(1)


def dna(n):
    return "".join(rnd.choice("ACGT") for _ in range(n))


def spots(n=20, size=200):
    return {str(i): [dna(size)] for i in range(1, n + 1)}


def test_agreement():
    a = spots()
    trimmed = {k: [v[0][25:180]] for k, v in a.items()}
    assert cs.agreement(a, a) == cs.agreement(a, trimmed) == cs.agreement(trimmed, a) == 1
    assert cs.agreement(a, spots()) == 0
    assert (cs.exact(a, a), cs.exact(a, trimmed), cs.exact(a, {})) == (1, 0, None)
    assert cs.agreement(a, {}) is None
    mates = {k: [dna(150), v[0]] for k, v in a.items()}
    assert cs.agreement(a, mates) == 1


def test_parse_and_verdict():
    assert cs.parse(">R1.1 x\nACGT\n>R1.1 x\nTTTT\n>R1.2 y\nGGGG\n") == {"1": ["ACGT", "TTTT"], "2": ["GGGG"]}
    assert [cs.verdict(x) for x in ([1, .9, None], [1, 0], [0, .1], [None])] == \
        ["reads agree", "some agree", "reads differ", "not opened"]


def test_group_studies():
    assert cs.group_studies([("C", "B"), ("B", "A"), ("E", "D")], "ABCDEF") == dict(A="A", B="A", C="A", D="D", E="D", F="F")


def test_whole_check(tmp_path, monkeypatch):
    """Study B copies 12 runs of A (one trimmed), C is unrelated, D has A's counts but other reads."""
    con, rows, kept = duckdb.connect(), [], {}
    counts = rnd.sample(range(5000, 90000), 60)
    for i in range(12):
        reads = spots()
        for study, n, bases, day, held in (("A", counts[i], 10, "2020-01-01", reads), ("B", counts[i], 5 if i == 11 else 10, "2021-01-01", reads),
                                           ("C", counts[i + 20], 10, "2019-01-01", spots()), ("D", counts[i], 10, "2022-01-01", spots())):
            rows.append((f"{study}{i}", study, "ILLUMINA", bases, 1000.0 + rnd.random() * 500, day, n))
            kept[f"{study}{i}"] = held
    con.execute("create table t (run text, study text, platform text, mbases int, fastq_bytes double, released date, n bigint)")
    con.executemany("insert into t values (?, ?, ?, ?, ?, ?, ?)", rows)
    con.execute(f"copy (select * exclude (n) from t) to '{tmp_path}/runs.parquet'")
    con.execute(f"copy (select run, null::text repeat_of, n read_count from t) to '{tmp_path}/sample_units.parquet'")
    monkeypatch.setattr(cs.Reads, "one", lambda self, run: (run, kept[run]))
    out = tmp_path / "out.parquet"
    monkeypatch.setattr(sys, "argv", ["x", str(tmp_path), "--out", str(out), "--reads", str(tmp_path / "r.tsv"), "--fastq-dump", "none"])
    cs.main()
    got = con.execute(f"select run, copy_of, verdict, basis, likely_copy from '{out}' where copy_of_study = 'A'").fetchall()
    opened = {r[0] for r in con.execute(f"select run from '{out}' where opened is not null and copy_of_study = 'A'").fetchall()}
    b = {r[0]: r[1:] for r in got if r[0][0] == "B"}
    assert len(b) == 12 and all(v[0] == "A" + k[1:] and v[1] == "reads agree" and v[3] for k, v in b.items())
    assert b["B11"][2] == "count only" and b["B3"][2] == "count and bases"
    assert {r[2] for r in got if r[0][0] == "D"} == {"reads differ"}
    assert {r[4] for r in got if r[0][0] == "D" and r[0] in opened} == {False}
    assert not con.execute(f"select * from '{out}' where study = 'C' or copy_of_study = 'C'").fetchall()
    con.execute(f"copy (select * from (values ('A', 'unmatched'), ('B', 'matched')) t(study, match_status)) to '{tmp_path}/status.parquet'")
    monkeypatch.setattr(sys, "argv", [*sys.argv, "--papers", f"{tmp_path}/status.parquet",
                                      "--pairs", f"{tmp_path}/pairs.parquet", "--groups", f"{tmp_path}/groups.parquet"])
    cs.main()
    assert con.execute(f"select count(*), any_value(original_by), any_value(match), sum(read_for_read::int) from '{out}' "
                       "where study = 'A' and copy_of_study = 'B' and likely_copy").fetchone() == (12, "has the paper", "exact", 3)
    assert con.execute(f"select study, study_group from '{tmp_path}/groups.parquet'").fetchall() == [("A", "A"), ("B", "A"), ("C", "C"), ("D", "D")]
    assert con.execute(f"select copied, share_of_study, joined from '{tmp_path}/pairs.parquet'").fetchall() == [(12, 1, True)]
    assert len(cs.Reads(tmp_path / "r.tsv", "none", 1, 1).spots) > 0
