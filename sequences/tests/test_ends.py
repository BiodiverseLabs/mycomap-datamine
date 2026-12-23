import io
import random
import sys
from pathlib import Path

import duckdb
import pytest

sys.path.insert(0, str(Path(__file__).parents[1]))
import derive  # noqa: E402
import ends  # noqa: E402
import write_run  # noqa: E402
from common import reverse_complement  # noqa: E402

random.seed(5)
rand = lambda n: "".join(random.choice("ACGT") for _ in range(n))
HERE = Path(ends.__file__).parent
FUNGI = [rand(180) for _ in range(30)]
KNOWN = {}
for f in FUNGI:
    KNOWN.setdefault(f[:16], set()).add("ssu_end")
    KNOWN.setdefault(f[-16:], set()).add("s58_start")


def test_one_distance_per_run_and_partial_reads():
    reads = ["TTA" + f + "A" for f in FUNGI]
    reads[1::2] = map(reverse_complement, reads[1::2])
    d = ends.distances(reads, KNOWN)
    assert d == {"ssu_end": 3, "s58_start": 1}
    assert ends.place(reads[0], KNOWN, d) == ("placed", False, {"ssu_end": 3, "s58_start": 183})
    assert ends.place(reads[1], KNOWN, d) == ("placed", True, {"ssu_end": 3, "s58_start": 183})
    assert ends.place(reads[0][:120], KNOWN, d) == ("placed", False, {"ssu_end": 3})           # stops inside ITS1
    assert ends.place(reads[0][60:], KNOWN, d) == ("placed", False, {"s58_start": 123})
    assert ends.place("G" + reads[0][:120], KNOWN, d).status == "unplaced"                      # not at the run's distance
    assert ends.place("TTA" + rand(180) + "A", KNOWN, d).status == "unplaced"                   # nothing known shows it is ITS
    assert ends.place(reads[0][:30], KNOWN, d).status == "unplaced"                             # too short to count


def test_a_known_end_listed_a_base_off_does_not_move_the_cut():
    known = {k: set(v) for k, v in KNOWN.items()}
    known.setdefault(FUNGI[0][1:17], set()).add("ssu_end")
    reads = ["TTA" + f for f in FUNGI] + ["TTA" + FUNGI[0][:100 + i] for i in range(70)]
    assert ends.distances(reads, known)["ssu_end"] == 3


def test_no_distance_without_agreement():
    assert ends.distances(["TTA" + f for f in FUNGI[:10]], KNOWN) == {}                         # too few reads
    assert ends.distances([rand(i % 3) + f + rand(i % 3) for i, f in enumerate(FUNGI)], KNOWN) == {}          # no common place
    assert ends.distances([rand(200) for _ in range(100)], KNOWN) == {}


def test_learn_takes_ends_seen_in_two_runs(tmp_path):
    seen_twice, seen_once = rand(90), rand(90)
    duckdb.execute(f"""copy (select * from (values ('r1', 'ITS2', '{seen_twice}', 'closed', 'closed'), ('r2', 'ITS2', '{seen_twice}', 'closed', 'closed'),
        ('r1', 'ITS2', '{seen_once}', 'closed', 'closed'), ('r1', 'ITS1', '{seen_once}', 'closed', 'open'), ('r2', 'ITS1', '{seen_once}', 'closed', 'open'))
        t(run, region, sequence, left_edge, right_edge)) to '{tmp_path}/o.parquet'""")
    out = io.StringIO()
    ends.learn(f"{tmp_path}/o.parquet", out)
    (tmp_path / "ends.tsv").write_text(out.getvalue())
    assert ends.commonest(tmp_path / "ends.tsv") == {seen_twice[:16]: {"s58_end"}, seen_twice[-16:]: {"lsu_start"}}


def test_derive_marks_the_method_and_leaves_ordinary_runs_alone(tmp_path):
    flanks, known = HERE / "flanks-2026-12-23.tsv", tmp_path / "ends-test.tsv"
    known.write_text("boundary\tbases\tsequences\n" + "".join(f"{b}\t{k}\t2\n" for k, v in KNOWN.items() for b in v))
    with open(tmp_path / "reads.fastq", "w") as f:
        for i, s in enumerate(FUNGI):
            for j in range(2):
                f.write(f"@{i}.{j}\n{reverse_complement('TTA' + s + 'A') if i % 2 else 'TTA' + s + 'A'}\n+\n{'I' * 184}\n")
    write_run.write_run("RUN1", str(tmp_path), single=str(tmp_path / "reads.fastq"))
    plain = derive.derive("RUN1", tmp_path, flanks, out=tmp_path / "plain")
    assert plain["observations"] == 0
    derive.derive("RUN1", tmp_path, flanks, out=tmp_path / "ends", ends_path=known)
    assert duckdb.execute(f"select distinct method, rules from '{tmp_path}/ends/RUN1.placements.parquet'").fetchall() == \
        [("ends", "flanks-2026-12-23+2+ends-test+2")]
    got = duckdb.execute(f"select sequence, copies, left_edge::varchar, right_edge::varchar, region::varchar from '{tmp_path}/ends/RUN1.observations.parquet'").fetchall()
    assert sorted(got) == sorted((f, 2, "closed", "closed", "ITS1") for f in FUNGI)
    with pytest.raises(ValueError):
        derive.derive("RUN1", tmp_path, HERE / "windows-2026-12-23b.tsv", out=tmp_path / "w", ends_path=known)


def test_a_long_list_cuts_more_but_only_the_commonest_ends_show_the_place(tmp_path, monkeypatch):
    monkeypatch.setattr(ends, "COMMONEST", 2 * len(FUNGI))
    rare = rand(180)
    rows = [(b, k, 50) for k, v in KNOWN.items() for b in v] + [("ssu_end", rare[:16], 1), ("s58_start", reverse_complement(rand(16)), 1)]
    rows += [("ssu_end", f[1:17], 1) for f in FUNGI]                                            # every end again, a base off
    (tmp_path / "ends.tsv").write_text("boundary\tbases\tsequences\n" + "".join("\t".join(map(str, r)) + "\n" for r in rows))
    reads = ["TTA" + f + "A" for f in FUNGI] + [reverse_complement("TTA" + rare + "A")]
    duckdb.execute("create or replace table r as select unnest(?) as sequence, unnest(range(?)) read_no, 1 copies", [reads, len(reads)])
    duckdb.execute(f"copy r to '{tmp_path}/reads.parquet'")
    known, d = ends.find(tmp_path / "ends.tsv", tmp_path / "reads.parquet")
    assert d == {"ssu_end": 3, "s58_start": 1}
    assert len(known) == 2 * len(FUNGI) + 1                                                     # only ends this run has
    assert ends.place(reads[-1], known, d) == ("placed", True, {"ssu_end": 3})
