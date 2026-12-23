import sys

import duckdb
import flag_consensus
from test_nanopore import A, B, FUSED, dna
from flag_runs import sequence_key as key


def run(tmp_path, held, vouchers=()):
    """held: {run: (study, role, status, [(sequence, reads)])}. Returns (candidates by (run, key), results by key)."""
    with duckdb.connect() as con:
        for name, (_, _, status, rows) in held.items():
            con.execute("create or replace table c (run varchar, region varchar, sequence varchar, reads_used integer)")
            con.executemany("insert into c values (?, 'ITS', ?, ?)", [(name, s, n) for s, n in rows])
            con.execute(f"copy c to '{tmp_path}/{name}.consensus.parquet'")
            con.execute(f"copy (select '{name}' run, 'ITS' region, '{status}' status) to '{tmp_path}/{name}.consensus_run.parquet'")
        con.execute("create table v (region varchar, sequence varchar, specimens integer)")
        con.executemany("insert into v values ('ITS', ?, ?)", [("ACGT", 1), *vouchers])
        con.execute(f"copy v to '{tmp_path}/v.parquet'")
    (tmp_path / "runs.csv").write_text("run,study,control_role\n" + "".join(f"{r},{x[0]},{x[1]}\n" for r, x in held.items()))
    sys.argv = ["x", "--consensus", f"{tmp_path}/*.consensus.parquet", "--runs", f"{tmp_path}/runs.csv", "--out", str(tmp_path),
                "--vouchers", f"{tmp_path}/v.parquet", "--workers", "2"]
    flag_consensus.main()
    with duckdb.connect() as con:
        candidates = con.execute(f"select run, sequence_key, * exclude (run, sequence_key) from '{tmp_path}/consensus_chimeras.parquet'").fetchall()
        results = con.execute(f"select sequence_key, result, studies, studies_without_parents from '{tmp_path}/consensus_chimera_results.parquet'").fetchall()
    return {c[:2]: c[2:] for c in candidates}, {r[0]: r[1:] for r in results}


PARENTS = [(A, 40), (B, 30)]


def test_a_fused_consensus_is_suspected_and_names_its_parents(tmp_path):
    candidates, results = run(tmp_path, {"r1": ("s1", "sample", "built", [*PARENTS, (FUSED, 6)])})
    assert candidates["r1", key(FUSED)][1:3] == (key(A), key(B)) and candidates["r1", key(FUSED)][6:9] == (6, 40, 30)
    assert results == {key(A): ("no evidence", 1, 0), key(B): ("no evidence", 1, 0), key(FUSED): ("suspected", 1, 0)}


def test_studies_that_hold_it_without_parents_clear_it(tmp_path):
    alone = [(FUSED, 9), (dna(480), 9)]
    fused = ("s1", "sample", "built", [*PARENTS, (FUSED, 6)])
    assert run(tmp_path, {"r1": fused, "r2": ("s2", "sample", "built", alone)})[1][key(FUSED)] == ("disputed", 2, 1)
    assert run(tmp_path, {"r1": fused, "r2": ("s2", "sample", "built", alone), "r3": ("s3", "sample", "built", alone)})[1][
        key(FUSED)] == ("seen without parents", 3, 2)


def test_parents_with_too_few_reads_neither_accuse_nor_clear(tmp_path):
    held = {"r1": ("s1", "sample", "built", [*PARENTS, (FUSED, 6)]), "r2": ("s2", "sample", "built", [(FUSED, 9), (A, 9), (B, 9)])}
    assert run(tmp_path, held)[1][key(FUSED)] == ("suspected", 2, 0)


def test_mocks_and_experimental_runs_give_candidates_but_no_verdict(tmp_path):
    rows = [*PARENTS, (FUSED, 6)]
    candidates, results = run(tmp_path, {"r1": ("s1", "mock", "built", rows), "r2": ("s2", "sample", "experimental", rows)})
    assert set(candidates) == {("r1", key(FUSED)), ("r2", key(FUSED))} and results == {}


def test_two_specimens_with_the_same_bases_outweigh_the_fusion(tmp_path):
    held = {"r1": ("s1", "sample", "built", [*PARENTS, (FUSED, 6)])}
    assert run(tmp_path, held, [(FUSED, 2)])[1][key(FUSED)][0] == "matches specimens"
