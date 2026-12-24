import random
import subprocess
import sys
from pathlib import Path

import duckdb
import pytest

HERE = Path(__file__).parents[1]
sys.path.insert(0, str(HERE))
import evidence as e
import flag_runs

random.seed(7)


def dna(n):
    return "".join(random.choice("ACGT") for _ in range(n))


def slow_fusions(sequences, copies):
    """The rule as it reads, comparing each sequence with every other: the longest shared ends among those with twice the copies, the commonest first."""
    def shared(a, b):
        return next((i for i, (x, y) in enumerate(zip(a, b)) if x != y), min(len(a), len(b)))
    out = []
    for i, s in enumerate(sequences):
        others = [j for j, n in enumerate(copies) if n >= 2 * copies[i]]
        left = max(((shared(s, sequences[j]), -j) for j in others), default=(0, 0))
        right = max(((shared(s[::-1], sequences[j][::-1]), -j) for j in others), default=(0, 0))
        if left[0] and right[0] and left[1] != right[1] and left[0] + right[0] >= len(s):
            a, b = -left[1], -right[1]
            out.append((a, b, len(s) - right[0], left[0], min(slow_edits(s, sequences[a]), slow_edits(s, sequences[b]))))
        else:
            out.append(None)
    return out


def slow_edits(a, b):
    row = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        last, row[0] = row[0], i
        for j, y in enumerate(b, 1):
            last, row[j] = row[j], min(row[j] + 1, row[j - 1] + 1, last + (x != y))
    return row[-1]


def test_the_fast_way_gives_the_answers_of_the_slow_one():
    some = 0
    for _ in range(60):
        family = [dna(12)]
        for _ in range(60):
            a, b, at = random.choice(family), random.choice(family), random.randrange(1, 11)
            new = a[:at] + b[at:] if random.random() < 0.6 else a[:at] + random.choice(["", "A", "C", "G", "T"]) + a[at + 1:]
            family += [new] * (new not in family)
        copies = sorted((random.choice([1, 1, 1, 2, 3, 4, 9, 20]) for _ in family), reverse=True)
        random.shuffle(family)
        found = [tuple(f) if f else None for f in e.fusions(family, copies)]
        assert found == slow_fusions(family, copies)
        some += sum(f is not None for f in found)
    assert some > 500


def test_a_limited_edit_distance_stops_at_its_limit():
    for _ in range(300):
        a = dna(random.randrange(1, 25))
        b = "".join(c for c in a if random.random() < 0.9) + dna(random.randrange(3)) or "A"
        x, y = (e.pack([s])[0] for s in (a, b))
        assert e.edit_distance(x, y) == slow_edits(a, b)
        assert e.edit_distance(x, y, 2) == min(slow_edits(a, b), 3)


def wrong(s, at):
    return s[:at] + ("A" if s[at] != "A" else "C") + s[at + 1:]


@pytest.fixture
def runs(tmp_path):
    shared = dna(40)
    a, b = dna(120) + shared + dna(100), dna(110) + shared + dna(105)
    fused = a[:160] + b[150:]
    near = wrong(a, 50)                                        # one edit from its parent `a`, so never a suspect
    held = {"r1": [(a, 100), (b, 80), (fused, 5), (wrong(fused, 20), 1), (near, 2)], "r2": [(a, 9), (b, 1), (wrong(fused, 20), 9), (near, 1)],
            "r3": [(fused, 5), (a, 9)], "r4": [(fused, 2), (dna(200), 5)], "r5": [(fused, 1), (a, 1), (b, 1)], "c1": [(a, 9), (b, 9), (fused, 1)], "n1": [(fused, 1)], "out": [(fused, 1)]}
    con = duckdb.connect()
    con.execute("create table o (run varchar, region varchar, sequence varchar, left_edge varchar, right_edge varchar, copies integer)")
    con.executemany("insert into o values (?, 'ITS1', ?, 'closed', 'closed', ?)", [(r, s, n) for r, rows in held.items() for s, n in rows])
    con.execute("insert into o values ('r4', 'ITS1', ?, 'closed', 'open', 50)", [a])
    # Two packed files, whole runs in each, sorted by run.
    for i, some in enumerate((("c1", "n1", "out", "r1"), ("r2", "r3", "r4", "r5"))):
        con.execute(f"copy (from o where run in {some} order by run, region, sequence) to '{tmp_path}/p{i}.parquet' (format parquet)")
    con.execute(f"copy (from o where run <> 'out') to '{tmp_path}/all.parquet' (format parquet)")
    con.execute(f"copy (select 1 as region, unhex(sha256(sequence)) as id, 0 as open_ends from o group by sequence having count(*) > 1) to '{tmp_path}/pages.parquet' (format parquet)")
    # r5 is of a study that deposited r4's samples again.
    (tmp_path / "runs.csv").write_text("run,study,control_role,platform,study_group\n" + "".join(f"{r},{s},{c},{p},{g}\n" for r, s, c, p, g in (
        ("r1", "s1", "sample", "ILLUMINA", "s1"), ("r2", "s2", "sample", "ILLUMINA", "s2"), ("r3", "s3", "sample", "ILLUMINA", "s3"), ("r4", "s4", "sample", "ILLUMINA", "s4"),
        ("r5", "s5", "sample", "ILLUMINA", "s4"), ("c1", "s1", "mock", "ILLUMINA", "s1"), ("n1", "s6", "sample", "OXFORD_NANOPORE", "s6"), ("out", "s7", "sample", "ILLUMINA", "s7"))))
    (tmp_path / "leave.txt").write_text("out\n")
    return tmp_path, a, b, fused


def step(folder, name, *options):
    done = subprocess.run([sys.executable, str(HERE / "flag_all.py"), name, *options, *(() if name == "pages" else ("--runs", "runs.csv", "--leave-out", "leave.txt")), "--workers", "2"], cwd=folder, capture_output=True, text=True)
    assert done.returncode == 0, done.stderr


def test_file_by_file_it_finds_what_flag_runs_finds(runs):
    folder, a, b, fused = runs
    for d in ("scan", "weigh"):
        (folder / d).mkdir()
    step(folder, "pages", "--sequences", "pages.parquet", "--out", "pages.npy")
    for i in "01":
        step(folder, "scan", "--observations", f"p{i}.parquet", "--pages", "pages.npy", "--out", f"scan/{i}.parquet")
    step(folder, "suspects", "--scans", "scan/*.parquet", "--out", "suspects.parquet")
    for i in "01":
        step(folder, "weigh", "--observations", f"p{i}.parquet", "--suspects", "suspects.parquet", "--out", f"weigh/{i}.parquet")
    step(folder, "results", "--scans", "scan/*.parquet", "--weighed", "weigh/*.parquet", "--out", "chimeras.parquet")
    con = duckdb.connect()
    found = {k: v for k, *v in con.execute(f"""select key, studies, explained, without_parents, run, copies, left_parent, right_parent, left_copies, right_copies, copy_of
        from '{folder}/chimeras.parquet'""").fetchall()}
    key = {name: flag_runs.sequence_key(s).hex for name, s in (("a", a), ("b", b), ("fused", fused), ("copied", wrong(fused, 20)))}
    # r3 has no right parent. r4 has none either, but r5, the same study, has both.
    assert found == {key["fused"]: [3, 1, 1, "r1", 5, key["a"], key["b"], 100, 80, None], key["copied"]: [2, 1, 0, "r1", 1, key["a"], key["b"], 100, 80, key["fused"]]}
    # flag_runs.py, which holds everything in memory, with the same groups of studies
    con.execute(f"copy (select run, coalesce(study_group, study) as study, control_role, platform from read_csv('{folder}/runs.csv')) to '{folder}/grouped.csv'")
    subprocess.run([sys.executable, str(HERE / "flag_runs.py"), "--observations", "all.parquet", "--runs", "grouped.csv", "--out", "whole"], cwd=folder, check=True, capture_output=True)
    whole = {str(k).replace("-", ""): [n, w] for k, n, w in con.execute(f"""select sequence_key, studies, studies_without_parents from '{folder}/whole/chimera_results.parquet'
        where result in ('suspected', 'disputed', 'seen without parents')""").fetchall()}
    assert whole == {k: [v[0], v[2]] for k, v in found.items()}
