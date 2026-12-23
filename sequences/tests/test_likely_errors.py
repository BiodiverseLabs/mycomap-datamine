import random
import sys
from pathlib import Path

import duckdb
import pytest

sys.path.insert(0, str(Path(__file__).parents[1]))
import likely_errors  # noqa: E402
from common import sequence_key  # noqa: E402
from neighbours import one_apart  # noqa: E402

RUNS = """run,sample,study,control_role
r1,s1,A,sample
r2,s2,B,sample
r3,s3,B,mock
"""
P = "ACGTTGCAACGGATTC"


def run(tmp_path, seen, **more):
    con = duckdb.connect()
    (tmp_path / "runs.csv").write_text(RUNS)
    con.execute("create table t (run varchar, region varchar, sequence varchar, left_edge varchar, copies int, copies_mate int)")
    con.executemany("insert into t values (?, ?, ?, ?, ?, ?)", seen)
    for r in {x[0] for x in seen}:
        con.execute(f"copy (select *, 'closed' right_edge from t where run = '{r}') to '{tmp_path}/{r}.obs.parquet' (format parquet)")
    (tmp_path / "work").mkdir()
    likely_errors.flag(con, tmp_path / "out.parquet", tmp_path / "*.obs.parquet", tmp_path / "runs.csv", "test", tmp_path / "work",
                       **{"parts": 4, "rows": 1, **more})
    return {(str(k), r): (n, str(o), m) for k, r, n, o, m in con.execute(
        f"select sequence_key, region, copies, neighbour_key, neighbour_copies from '{tmp_path}/out.parquet'").fetchall()}


def full(run, s, n, region="ITS1", mate=0, edge="closed"):
    return (run, region, s, edge, n, mate)


def test_totals_over_all_studies(tmp_path):
    changed, missing, extra, at_end, common = "T" + P[1:], P[:5] + P[6:], P[:4] + "G" + P[4:], P + "A", P[:-1] + "A"
    got = run(tmp_path, [
        full("r1", P, 150), full("r2", P, 260, mate=10),                    # 400 together, and neither run has enough alone
        full("r1", changed, 1), full("r2", changed, 1),                     # 2 x 200 = 400: flagged
        full("r1", missing, 1), full("r2", extra, 1), full("r2", at_end, 1),    # seen where P is, or not: only totals matter
        full("r1", common, 3),                                              # too common
        full("r1", P[:-2] + "AA", 1),                                       # two bases away
        full("r2", changed, 1, region="ITS2"),                              # another region: P is not there
        full("r2", P[:3] + "A" + P[4:], 1, edge="open"),                    # not complete
        full("r3", P[:7] + "T" + P[8:], 1), full("r3", common, 100000)])    # controls count for nothing
    k, p = (lambda s: str(sequence_key(s))), str(sequence_key(P))
    assert got == {(k(changed), "ITS1"): (2, p, 400), (k(missing), "ITS1"): (1, p, 400), (k(extra), "ITS1"): (1, p, 400),
                   (k(at_end), "ITS1"): (1, p, 400)}


def test_nothing_common(tmp_path):
    assert run(tmp_path, [full("r1", P, 199), full("r2", "T" + P[1:], 1)]) == {}


@pytest.mark.parametrize("seed", range(3))
def test_same_as_comparing_every_pair(tmp_path, seed):
    rng = random.Random(seed)
    base = ["".join(rng.choices("ACGT", k=12)) for _ in range(3)]
    pool = set(base)
    for _ in range(150):
        s, i = rng.choice(sorted(pool)), rng.randrange(12)
        pool.add(rng.choice((s[:i] + rng.choice("ACGT") + s[i + 1:], s[:i] + s[i + 1:], s[:i] + rng.choice("ACGT") + s[i:])))
    seen = [full(r, s, rng.choice((1, 1, 2, 5, 300, 900))) for s in sorted(pool) for r in ("r1", "r2") if rng.random() < .8]
    total = {}
    for _, _, s, _, n, _ in seen:
        total[s] = total.get(s, 0) + n
    want = {}
    for s, n in total.items():
        near = [m for o, m in total.items() if one_apart(s, o) and m >= 200 * n]
        if near:
            want[str(sequence_key(s)), "ITS1"] = (n, max(near))
    got = run(tmp_path, seen, parents_at_once=7)
    assert want and {k: (v[0], v[2]) for k, v in got.items()} == want


def test_similar_sequences_stay_apart(tmp_path):
    """DuckDB's hash() gives these two the same number. Added together they would be common enough to flag the third."""
    a = "ATAAATGCTTCATTGCATCCACCTTTTGTGCCCCGTAAATTTTCACTTAAACTTTGTCTGATTTATATCTGTTCTGAAAGGAACATGCATTGTAATCTAATA"
    b = "ATAAATGCTTCATTGTATCCACCTTTTGTGCACCGTAAATTTTCACTTAAACTTTGTCTGATTTATATCTGTTCTGAAAGGAACATGAATTGTAACCTAATA"
    assert run(tmp_path, [full("r1", a, 150), full("r1", b, 150), full("r1", a[:-1], 1)]) == {}
