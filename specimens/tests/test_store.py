"""The reads of a run are stored whole, and are compared with the original files before the run counts as stored."""
import gzip
import json
import sys
from pathlib import Path

import duckdb
import pytest

sys.path[:0] = [str(Path(__file__).parent.parent), str(Path(__file__).parent)]
import store  # noqa: E402
import wells  # noqa: E402
from test_wells import FLANKS, MAIN, OTHER, OTHER1, VARIANT, record, whole  # noqa: E402

TURNED = store.reverse_complement(whole(VARIANT))


@pytest.fixture()
def run(tmp_path):
    """A run of whole wells: three specimens, the second with a read in the other direction and one that holds no ITS."""
    d = tmp_path / "run"
    (d / "files").mkdir(parents=True)
    flanks = tmp_path / "flanks.tsv"
    flanks.write_text("boundary\tflank\treach\tshift\tsupport\n" + "".join(f"{b}\t{k}\t0\t0\t9\n" for b, k in FLANKS.items()))
    texts = {"a": "".join(record(f"a{i}", whole(MAIN)) for i in range(4)) + record("CLUSTER_BOUNDARY_1", "ACGT"),
             "b": record("b1", TURNED, "5") + record("b2", "ACGGT" * 9, "+") + record("b3", whole(MAIN), "I"),
             "c": record("c1", whole(OTHER, OTHER1)).replace("I" * 20, "".join(chr(40 + i) for i in range(20)))}    # equal scores everywhere would count as none
    listed = []
    for i, (name, text) in enumerate(texts.items(), 1):
        data = gzip.compress(text.encode())
        file = dict(name=f"{name}.fastq.gz", url=f"https://x.test/{name}.fastq.gz", size=len(data), md5=store.hashlib.md5(data).hexdigest())
        (d / "files" / wells.local_name(file)).write_bytes(data)
        listed.append(dict(plate=1, well=str(i), kind="specimen", observation=f"inat:{i}", sequences=[i * 10], reads=[dict(file, primer_pool="ITSnew")], trashed=[i * 10 + 1]))
    (d / "reads.json").write_text(json.dumps(dict(run="Run9", reads_from="whole wells", sequences=[], wells=listed)))
    wells.cut(d, flanks, 2)
    return d


def rows(sql):
    return duckdb.execute(sql).fetchall()


def test_every_read_is_kept_untrimmed_with_its_scores_and_its_cuts(run, tmp_path):
    store.pack(run, tmp_path / "out", note="sorted again")
    at = f"{tmp_path}/out/Run9"
    assert rows(f"select run, sum(copies)::int from '{at}.reads.parquet' group by 1 order by 1") == [("Run9.W0001", 4), ("Run9.W0002", 3), ("Run9.W0003", 1)]
    held = dict(rows(f"select sequence, quality7 from '{at}.reads.parquet' r join '{at}.read_quality.parquet' q using (run, read_no) where run = 'Run9.W0002'"))
    assert held[min(TURNED, whole(VARIANT))] == "3" * len(TURNED)
    assert held["ACCGT" * 9 if "ACCGT" * 9 < "ACGGT" * 9 else "ACGGT" * 9] == "1" * 45
    cut = rows(f"select case when reversed then 'turned' else sequence end s, sequence, reversed, s58_end, lsu_start from '{at}.placements.parquet' p join '{at}.reads.parquet' r using (run, read_no) "
               f"where run = 'Run9.W0003'")[0]
    bases = store.reverse_complement(cut[1]) if cut[2] else cut[1]
    assert bases[cut[3]:cut[4]] == OTHER


def test_each_well_keeps_its_place_its_specimen_and_the_checksum_of_its_file(run, tmp_path):
    store.pack(run, tmp_path / "out", note="sorted again")
    info = json.loads((run / "reads.json").read_text())
    [(plate, place, observation, sequences, files, note)] = rows(
        f"select plate, place, observation, sequences, files, note from '{tmp_path}/out/Run9.wells.parquet' where run = 'Run9.W0002'")
    file = info["wells"][1]["reads"][0]
    assert (plate, place, observation, sequences, note) == ("1", "2", "inat:2", ["20"], "sorted again")
    [(more,)] = rows(f"select more from '{tmp_path}/out/Run9.wells.parquet' where run = 'Run9.W0002'")
    assert json.loads(more) == {"trashed": [21], "primer_pool_of_file": {"b.fastq.gz": "ITSnew"}}
    assert files == [dict(name="b.fastq.gz", size=file["size"], md5=file["md5"])]


@pytest.mark.parametrize("spoil", ["a read is missing", "a score differs"])
def test_a_run_that_differs_from_its_files_is_not_stored(run, tmp_path, spoil):
    table, change = {"a read is missing": ("reads", "select * from t where read_no > 1"),
                     "a score differs": ("read_quality", "select * replace ('0' || quality7[2:] as quality7) from t")}[spoil]
    path = f"{run}/runs/W0002.{table}.parquet"
    con = duckdb.connect()
    con.execute(f"create table t as from '{path}'")
    con.execute(f"copy ({change}) to '{path}' (format parquet)")
    with pytest.raises(ValueError, match="differ from their files, such as W0002"):
        store.pack(run, tmp_path / "out")
    assert not (tmp_path / "out/Run9.wells.parquet").exists()


def test_a_file_other_than_the_listed_one_is_refused(run, tmp_path):
    info = json.loads((run / "reads.json").read_text())
    info["wells"][0]["reads"][0]["md5"] = "0" * 32
    (run / "reads.json").write_text(json.dumps(info))
    with pytest.raises(ValueError, match="not the file"):
        store.pack(run, tmp_path / "out")


def test_one_specimen_can_be_taken_out_again(run, tmp_path):
    store.pack(run, tmp_path / "out")
    before = rows(f"select * from '{tmp_path}/out/Run9.reads.parquet' where run <> 'Run9.W0002' order by run, read_no")
    store.drop(tmp_path / "out", "Run9", ["W0002"])
    for path in (tmp_path / "out").glob("*.parquet"):
        assert not rows(f"select 1 from '{path}' where run = 'Run9.W0002'"), path.name
    assert rows(f"from '{tmp_path}/out/Run9.reads.parquet'") == before
    with pytest.raises(ValueError):
        store.drop(tmp_path / "out", "Run9", ["W0002"])
