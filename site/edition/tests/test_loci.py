"""18S and 28S added to a finished edition of ITS, which must say of ITS what it said before."""
import argparse
import hashlib
import json
import os
import sqlite3
import sys
import tempfile

import duckdb
import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import build  # noqa: E402
import loci  # noqa: E402
import places  # noqa: E402
import public  # noqa: E402
from layout import checksum, write_manifest  # noqa: E402

RUN = "run study bioproject biosample status region_group read_region platform instrument country state lat lon location_flag has_date collection_date released sra_mb fastq_bytes reads sample_name geo_text".split()
TERM = ("sample country state material material_group material_basis habitat habitat_basis setting host host_common_name host_relation host_group collected_from collected_to "
        "collected_precision ecoregion material_original location_quality lat lon sample_role host_kingdom host_species biome region_group").split()
NUMBERS = {"lat", "lon", "sra_mb", "fastq_bytes", "reads"}


def table(path, columns, rows, **types):
    kinds = {c: types.get(c, "double" if c in NUMBERS else "varchar") for c in columns}
    con = duckdb.connect()
    con.execute(f"create table t ({', '.join(f'{c} {k}' for c, k in kinds.items())})")
    con.executemany(f"insert into t values ({', '.join('?' * len(columns))})", [[r.get(c) for c in columns] for r in rows])
    con.execute(f"copy t to '{path}' (format parquet)")


def tables(folder, runs, held=None):
    """The tables of a catalog. `runs`: run, study, sample, reads."""
    folder.mkdir()
    table(folder / "runs.parquet", RUN, [dict(run=r, study=s, bioproject=f"P{s}", biosample=b, status="ready", region_group="USA, Canada, Mexico", read_region="ITS2", platform="ILLUMINA", instrument="MiSeq",
                                             country="USA", state="Ohio", has_date=False, released="2020-01-01", sra_mb=1, reads=n) for r, s, b, n in runs], has_date="boolean", released="date")
    table(folder / "studies.parquet", ["study", "bioproject", "title", "center_name"], [dict(study=s, bioproject=f"P{s}", title=f"Study {s}", center_name="Purdue") for s in sorted({x[1] for x in runs})])
    table(folder / "sample_units.parquet", ["run", "sample_unit", "repeat_of", "read_count", *(["loci"] if held else [])],
          [dict(run=r, sample_unit=b, read_count=n, loci=(held or {}).get(r)) for r, _, b, n in runs], read_count="bigint", loci="varchar[]")
    table(folder / "sample_terms.parquet", TERM, [dict(sample=b, country="USA", state="Ohio", material="soil", material_group="Soil and sediment", location_quality="submitter's coordinates", lat=40, lon=-83, collected_from="2020-05-01", collected_precision="day", biome="Forests",
                                                      sample_role="negative" if b == "E" else None) for b in sorted({x[2] for x in runs})])
    table(folder / "run_roles.parquet", ["run", "control_role"], [dict(run=r, control_role="negative") for r, _, b, _ in runs if b == "E"] or [dict(run="none")])
    return folder


def listed(path, runs):
    path.write_text("run,study,study_group,control_role,sample,biosample\n" + "".join(",".join(r) + "\n" for r in runs))
    return str(path)


@pytest.fixture
def made(tmp_path, monkeypatch):
    """An edition with two samples of ITS, the counts of three samples of 18S, one of them the same, and the new edition made of both."""
    tool = tmp_path / "tool"
    tool.write_text(f"""#!{sys.executable}
import sys
rows = [x.split("\\t") for x in sys.stdin.read().splitlines()]
order = sorted(x[2] for x in rows)
open(sys.argv[2], "w").write("\\n".join(order))
for x in rows:
    print(x[0], order.index(x[2]), sep="\\t")
""")
    tool.chmod(0o755)
    monkeypatch.setattr(build.prepare_vouchers, "TOOL", str(tool))
    monkeypatch.setattr(loci, "SHORTEST", 4)
    old = tmp_path / "old"
    (old / "pages").mkdir(parents=True)
    (old / "downloads").mkdir()
    its = tables(tmp_path / "its", [("I1", "S1", "A", 10), ("I2", "S2", "B", 20)])
    db = sqlite3.connect(old / "datamine.sqlite")
    db.executescript(build.SCHEMA)
    for n, (run, study, sample) in enumerate([("I1", "S1", "A"), ("I2", "S2", "B")]):
        facts = {"id": sample, "run": run, "study": study, "its2_reads": 9} | ({"study_group": "G2"} if study == "S2" else {})
        db.execute("insert into sample values (?, ?, ?, ?, ?)", (n, sample, run, study, json.dumps(facts)))
        db.execute("insert into found values (2, 0, ?, 5)", [n])
        db.execute("insert into studied values (?, 5, 2, 0, 1, 0)", [n])
        db.execute("insert into study values (?, ?)", (study, json.dumps({"id": study})))
    db.execute("insert into sequence values (?, 2, 1, 0, 0)", [hashlib.sha256(b"ITS").digest()])
    db.execute("insert into summary values (2, 0, 2, 2, 10, 0, 0)")
    db.commit()
    db.close()
    (old / "pages/pilot.json").write_text(json.dumps({"runs": 2, "studies": 2, "repeated": {"ITS1": 0, "ITS2": 1}, "complete": {"ITS1": 0, "ITS2": 1}, "bins": {"ITS1": [], "ITS2": [[2, 2, 1]]}, "sources": {"SRA": {"ITS2": 1}},
                                                      "samples": [[None, None, None, None, 0, 9]] * 2, "negatives": 7, "mocks": 3}))
    (old / "pages/places.json").write_text(json.dumps({"names": ["Ohio"], "biomes": ["Forests"], "land": [9], "ex": "kept", "sites": [], "studies": [], "states": []}))
    write_manifest(str(old), "old", {"sequence": 1, "summary": 1, "found": 2, "studied": 2, "sample": 2, "study": 2, "record": 5, "link": 6}, [{"id": "a"}])

    # A was read for ITS in run I1, and for 18S in run L1 of the same study. Study S2 also has a new sample, and S3 is new. L5 holds no read of a window.
    runs = [("L1", "S1", "S1", "sample", "A", "A"), ("L2", "S2", "G2", "sample", "C", "C"), ("L3", "S3", "G2", "sample", "D", "D"), ("L4", "S3", "G2", "negative", "E", "E"), ("L5", "S3", "G2", "sample", "F", "F")]
    con = duckdb.connect()
    con.execute(f"""copy (select *, 0 as copies_mate from (values ('L1', '18S_V4', 'AAAA', 'closed', 'closed', 4), ('L2', '18S_V4', 'AAAA', 'closed', 'closed', 6), ('L3', '18S_V4', 'AAAA', 'closed', 'closed', 1),
        ('L4', '18S_V4', 'AAAA', 'closed', 'closed', 1), ('L2', '18S_V4', 'CCCC', 'closed', 'open', 2), ('L3', '18S_V4', 'CCCC', 'closed', 'open', 2), ('L3', '28S_D1', 'GGGG', 'closed', 'closed', 3))
        t(run, region, sequence, left_edge, right_edge, copies)) to '{tmp_path}/o.parquet' (format parquet)""")
    public.main(f"{tmp_path}/o.parquet", listed(tmp_path / "loci.csv", runs), f"{tmp_path}/counted", parts=2)
    (tmp_path / "marks").mkdir()
    con.execute(f"copy (select key, 3 as mark from '{tmp_path}/counted/sequences/*.parquet' where open_ends = 0) to '{tmp_path}/marks/0.parquet' (format parquet)")
    (tmp_path / "windows.tsv").write_text("windows")
    a = argparse.Namespace(counted=f"{tmp_path}/counted", runs=f"{tmp_path}/loci.csv", its_runs=listed(tmp_path / "its.csv", [("I1", "S1", "S1", "sample", "A", "A"), ("I2", "S2", "G2", "sample", "B", "B")]),
                           catalog=str(tables(tmp_path / "details", [(r, s, b, 100) for r, s, _, _, b, _ in runs], {"L1": ["18S"], "L2": ["18S"], "L3": ["18S", "28S"], "L4": ["18S"], "L5": ["TEF1"]})),
                           its_catalog=str(its), windows=f"{tmp_path}/windows.tsv", fungal=f"{tmp_path}/marks", papers=None, memory=None, segment_size=build.SEGMENT)
    before = {p: checksum(p) for p in old.rglob("*") if p.is_file()}
    loci.add(str(old), str(tmp_path / "new"), a)
    assert before == {p: checksum(p) for p in old.rglob("*") if p.is_file()}, "the old edition does not change"
    return tmp_path / "new", a


def test_a_sample_of_both_keeps_its_number_and_new_ones_follow(made):
    db = sqlite3.connect(made[0] / "datamine.sqlite")
    samples = {n: (i, json.loads(f)) for n, i, f in db.execute("select number, id, facts from sample")}
    assert {n: i for n, (i, _) in samples.items()} == {0: "A", 1: "B", 2: "C", 3: "D"}, "F has no read of any window, and E is a control"
    assert (samples[0][1]["its2_reads"], samples[0][1]["18s_v4_reads"], samples[0][1]["run"]) == (9, 4, "I1")
    assert samples[1][1] == {"id": "B", "run": "I2", "study": "S2", "its2_reads": 9, "study_group": "G2"}
    assert (samples[3][1]["material"], samples[3][1]["28s_d1_reads"], "map" in samples[3][1]) == ("soil", 3, True)
    assert [i for (i,) in db.execute("select id from study order by 1")] == ["S1", "S2", "S3"]


def test_counts_of_its_stay_and_those_of_the_windows_join_them(made):
    db = sqlite3.connect(made[0] / "datamine.sqlite")
    assert db.execute("select * from summary where region = 2").fetchall() == [(2, 0, 2, 2, 10, 0, 0)]
    whole, part = (db.execute("select number from sequence where region = 4 and id = ?", [hashlib.sha256(b).digest()]).fetchone()[0] for b in (b"AAAA", b"CCCC"))
    # Three studies, of which two are a group and count as one. The control counts by itself.
    assert db.execute("select samples, studies, reads, negatives from summary where region = 4 and number = ?", [whole]).fetchone() == (3, 2, 11, 1)
    assert db.execute("select sample, reads from found where region = 4 and number = ? order by 1", [whole]).fetchall() == [(0, 4), (2, 6), (3, 1)]
    assert db.execute("select study, reads from studied where region = 4 and number = ? order by 1", [whole]).fetchall() == [(0, 4), (1, 6), (3, 1)], "a study goes by the number of its first sample"
    assert db.execute("select number, mark from fungal").fetchall() == [(whole, 3)] and part != whole, "one never read from end to end has no mark"
    assert db.execute("select count(*) from sequence where region = 9").fetchone() == (0,), "found in one sample only"
    manifest = json.loads((made[0] / "manifest.json").read_text())
    assert manifest["counts"] == {"sequence": 3, "summary": 3, "found": 7, "studied": 7, "sample": 4, "study": 3, "record": 5, "link": 6}
    assert manifest["checks"] == [{"id": "a"}, {"id": hashlib.sha256(b"AAAA").hexdigest()[:32], "samples": 3, "studies": 2}]
    assert {"windows.tsv", "samples.18S_V4.seg", "loci/runs.parquet"} <= set(manifest["files"])


def test_the_pages_say_what_is_its_and_what_is_not(made):
    pilot = json.loads((made[0] / "pages/pilot.json").read_text())
    assert (pilot["runs"], pilot["studies"], pilot["its"], len(pilot["samples"])) == (4, 2, {"samples": 2, "studies": 2}, 4)
    assert pilot["repeated"] == {"ITS1": 0, "ITS2": 1, "18S_V4": 2} and pilot["complete"]["18S_V4"] == 1 and pilot["bins"]["18S_V4"][:2] == [[1, 1, 0], [2, 2, 1]]
    assert pilot["fungal"] == {"18S_V4": {"fungal": 0, "unclear": 0, "not_fungal": 1}} and pilot["controls"]["18S_V4"] == {"negatives": 1, "mocks": 0} and pilot["negatives"] == 7
    assert pilot["sources"] == {"SRA": {"ITS2": 1}}, "the only whole sequence of 18S isn't marked as fungal"
    facts = json.loads((made[0] / "pages/facts.json").read_text())
    count = lambda x: (x["studies"], x["samples"], x["reads"])  # noqa: E731
    assert count(facts["regions"]["all"]) == (2, 2, 30), "ITS alone"
    # A is one sample of ITS and 18S, read in two runs.
    assert (count(facts["loci"]["all"]), count(facts["loci"]["ribosomal"]), count(facts["loci"]["other"])) == ((3, 5, 530), (3, 4, 430), (1, 1, 100)), "the control E is no sample, and its reads count"
    assert {k: count(v) for k, v in facts["loci"]["each"].items()} == {"ITS": (2, 2, 30), "18S": (3, 3, 400), "28S": (1, 1, 100), "TEF1": (1, 1, 100)}
    assert facts["loci_date"] == "2020-01-01"
    assert facts["raw_bytes"] == 7 * 1.5 * 1048576, "seven files, those of ITS and those of 18S"
    studies = {s["id"]: s["loci"] for s in json.loads((made[0] / "pages/studies.json").read_text())}
    assert studies == {"S1": {"18S": 1, "ITS": 1}, "S2": {"18S": 1, "ITS": 1}, "S3": {"18S": 2, "28S": 1, "TEF1": 1}}


def test_the_map_counts_a_sample_of_two_loci_once(made):
    page = json.loads((made[0] / "pages/places.json").read_text())
    [(x, y, biome, [soil], lat, lon, state)] = page["sites"]
    assert (biome, lat, lon, state, page["ex"]) == (0, 40, -83, 0, "kept")
    # A to D and F, not the control E. All, ITS1 and ITS2; then ITS, 18S, 28S and other loci.
    assert (soil[:4], soil[5][4], soil[6:]) == ([0, 5, 0, 2], 5, [2020, 2020, 2, 3, 1, 1])
    assert soil[4] == [[0, 1, 0, 1, 1, 1, 0, 0], [1, 2, 0, 1, 1, 1, 0, 0], [2, 2, 0, 0, 0, 1, 1, 1]]
    assert page["states"] == [["USA", "Ohio", 5, 3, [5] + [0] * 9, 1]] and page["studies"][0] == ["S1", "Study S1"]
    assert page["n"]["setting"] == {"outdoors": 5, "control": 1} and page["n"]["samples"] == 6


def test_the_map_lists_another_country_in_one_row(tmp_path):
    its, other = tables(tmp_path / "its", [("I1", "S1", "A", 9), ("I2", "S1", "B", 9), ("I3", "S1", "C", 9)]), tables(tmp_path / "loci", [("L1", "S2", "B", 5), ("L2", "S2", "D", 5)], {"L1": ["18S"], "L2": ["18S"]})
    for folder in (its, other):
        for name, change in (("sample_terms", "case when sample = 'A' then 'USA' else 'Panama' end as country, case when sample = 'A' then 'Ohio' when sample = 'B' then 'Colón' end as state"),
                             ("runs", "case when biosample = 'A' then region_group else 'Rest of North America' end as region_group")):
            con = duckdb.connect()
            con.execute(f"create table t as select * replace ({change}) from '{folder}/{name}.parquet'")
            con.execute(f"copy t to '{folder}/{name}.parquet' (format parquet)")
    old = {"names": ["Ohio"], "biomes": ["Forests"], "land": [9], "sites": [], "studies": [], "states": []}
    # C is ready but not on the list of the ITS edition, so it doesn't count.
    page = places.places(duckdb.connect(), old, str(its), str(other), {}, listed(tmp_path / "its.csv", [("I1", "S1", "S1", "sample", "A", "A"), ("I2", "S1", "S1", "sample", "B", "B")]))
    assert page["states"] == [["Panama", "Panama", 2, 2, [2] + [0] * 9, 1], ["USA", "Ohio", 1, 1, [1] + [0] * 9, 1]]
    assert len(page["sites"]) == 1 and page["n"]["samples"] == 3


def test_marks_of_other_counts_are_refused(made, tmp_path):
    a = made[1]
    duckdb.connect().execute(f"copy (select 99::bigint as key, 1 as mark) to '{tmp_path}/marks/0.parquet' (format parquet)")
    with pytest.raises(SystemExit, match="marks 0 of 1"):
        loci.add(str(tmp_path / "old"), str(tmp_path / "other"), a)
    assert not (tmp_path / "other").exists()
    with pytest.raises(SystemExit, match="has 18S and 28S already"):
        loci.add(str(made[0]), str(tmp_path / "other"), a)


def test_the_questions_are_sequences_that_can_be_searched():
    con = duckdb.connect()
    con.execute("create table summary (region int, number int, samples int, studies int)")
    con.execute("create table numbered (id blob, region int, number bigint, open_ends int)")
    con.executemany("insert into summary values (?, ?, ?, ?)", [(3, 0, 9, 9), (3, 1, 5, 5), (4, 0, 9, 9)])
    con.executemany("insert into numbered values (?, ?, ?, 0)", [(b"a" * 32, 3, 0), (b"b" * 32, 3, 1), (b"c" * 32, 4, 0)])
    with tempfile.TemporaryDirectory() as folder:
        os.mkdir(f"{folder}/sequences")
        con.execute(f"copy (select id, region, repeat('A', case when id = '{'b' * 32}'::blob then 50 else 44 end) as sequence from numbered) to '{folder}/sequences/0.parquet' (format parquet)")
        assert loci.questions(con, ["18S_V2", "18S_V4"], folder) == [{"id": "62" * 16, "samples": 5, "studies": 5}]
