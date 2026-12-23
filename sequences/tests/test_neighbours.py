import random
import sys
from pathlib import Path

import duckdb

sys.path.insert(0, str(Path(__file__).parents[1]))
import neighbours as nb  # noqa: E402
from common import sequence_key  # noqa: E402

R = random.Random(2)
S = "".join(R.choice("ACGT") for _ in range(60))
other = lambda b: "A" if b != "A" else "C"
CHANGED, MISSING, EXTRA = S[:10] + other(S[10]) + S[11:], S[:40] + S[41:], S[:59] + other(S[59]) + S[59:]


def test_same_as_trying_every_change():
    def around(s):
        for i in range(len(s) + 1):
            yield s[:i] + s[i + 1:]
            for b in "ACGT":
                yield s[:i] + b + s[i:]
                yield s[:i] + b + s[i + 1:]
    pool = {"".join(R.choice("AC") for _ in range(R.randint(5, 9))): R.randint(1, 9) for _ in range(300)}
    got = nb.neighbours(pool)
    for s, n in pool.items():
        best = max((pool[x] for x in around(s) if x != s and pool.get(x, 0) > n), default=0)
        assert (pool[got[s]] if s in got else 0) == best


def test_flag(tmp_path):
    d, con = tmp_path, duckdb.connect()
    con.execute("create table o (run varchar, sequence varchar, copies int)")
    con.executemany("insert into o values (?, ?, ?)", [
        ("n1", S, 9), ("n2", S, 9), ("n1", CHANGED, 3), ("n2", CHANGED, 1),     # an error copy in both studies
        ("n1", MISSING, 1), ("n2", MISSING, 4),                                 # too common in the second
        ("n1", EXTRA, 1), ("i1", EXTRA, 1)])                                    # also seen by Illumina
    con.execute(f"copy (select *, 'ITS2' region, 'closed' left_edge, 'closed' right_edge from o) to '{d}/o.parquet' (format parquet)")
    (d / "runs.csv").write_text("run,sample,study,control_role,platform\nn1,1,A,sample,OXFORD_NANOPORE\nn2,2,B,sample,OXFORD_NANOPORE\ni1,3,C,sample,ILLUMINA\n")
    assert nb.make(d / "o.parquet", d / "n.parquet") == 5
    args = (d / "f.parquet", d / "o.parquet", d / "n.parquet", d / "runs.csv", "test")
    assert nb.flag(duckdb.connect(), *args) == (1, 1)
    assert duckdb.execute(f"select target_id, score from '{d}/f.parquet'").fetchall() == [(str(sequence_key(CHANGED)), 2.0)]
    con.execute(f"copy (select '{sequence_key(CHANGED)}'::uuid sequence_key) to '{d}/v.parquet' (format parquet)")
    assert nb.flag(duckdb.connect(), *args, vouchers=d / "v.parquet") == (0, 0)
