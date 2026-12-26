import json
import os
import sqlite3
import sys
from argparse import Namespace

import duckdb
import numpy as np
import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import neon  # noqa: E402
from layout import checksum  # noqa: E402

SOIL, BED, WATER = "NEON-DP1.10108.001", "NEON-DP1.20280.001", "NEON-DP1.20282.001"
IDS = [(k * 64) for k in "abcd"]


def table(folder, name, columns, rows):
    os.makedirs(folder, exist_ok=True)
    con = duckdb.connect()
    con.execute(f"create table t ({columns})")
    con.executemany(f"insert into t values ({', '.join('?' * len(rows[0]))})", rows)
    con.execute(f"copy t to '{folder}/{name}.parquet'")


@pytest.fixture
def made(tmp_path):
    counted, catalog, names = (str(tmp_path / x) for x in ("counted", "catalog", "names"))
    # Sample 5's name carries another site's code, and sample 6 is not NEON's.
    taken = [(1, SOIL, "HARV_001-M-1-2-20180701.x", "HARV", "2018-07-01"), (2, SOIL, "HARV_001-O-1-2-20180701.x", "HARV", "2018-07-01"), (3, BED, "HOPB.20190402.EPILITHON.1", "HOPB", "2019-04-02"),
             (4, WATER, "CRAM.C0.20201001", "CRAM", "2020-10-01"), (5, SOIL, "HARV_002-M-1-2-20181001.x", "BART", "2018-10-01"), (6, "SRP1", "HARV_009-M-", None, "2018-01-01")]
    table(counted, "samples", "number int, id varchar, run varchar, study varchar", [(n, f"S{n}", f"R{n}", study) for n, study, *_ in taken])
    table(counted, "runs", "run varchar, sample int", [(f"R{n}", n) for n, *_ in taken])
    table(counted, "totals", "run varchar, reads int", [(f"R{n}", 10_000) for n, *_ in taken])
    table(catalog, "runs", "run varchar, sample_name varchar, collection_date varchar, geo_text varchar", [(f"R{n}", name, day, site and f"NEON site {site}") for n, _, name, site, day in taken])
    table(f"{counted}/sequences", "0", "key bigint, region tinyint, id blob, open_ends int", [(k, 1, bytes.fromhex(i), 0) for k, i in enumerate(IDS)])
    # 0 is common in three samples, 1 only reaches 0.1% in two, 2 is a likely error, and 3 has no name.
    table(f"{counted}/found", "0", "key bigint, sample int, reads int", [(0, 1, 100), (0, 2, 10), (0, 3, 99), (0, 4, 9), (0, 6, 500), (1, 1, 50), (1, 2, 50), (1, 3, 9), *((k, s, 200) for k in (2, 3) for s in (3, 4, 5))])
    table(names, "named", "key bigint, region tinyint, tier varchar, edits int, scored int, k uuid, samples int, names varchar[], nonfungal boolean",
          [(0, 1, "M", 1, 200, IDS[0][:32], 5, ["Russula emetica"], False), (1, 1, "T", 0, 200, IDS[1][:32], 3, ["Amanita x"], False)])
    table(names, "other", "key bigint, region tinyint, edits int, scored int, name varchar", [(3, 1, 10, 200, "Agaricus sp.")])
    table(names, "groups", "g int, tier varchar, names varchar[]", [(7, "M", ["Russula emetica"]), (8, "T", ["Amanita x"])])
    table(names, "group_sample", "g int, sample int, reads bigint", [(7, 1, 100), (7, 2, 10), (7, 3, 99), (7, 4, 9), (7, 6, 500), (8, 1, 50), (8, 2, 50), (8, 3, 9)])
    table(str(tmp_path), "errors", "sequence_key uuid, region varchar", [(IDS[2][:32], "ITS1")])
    (tmp_path / "genera.json").write_text(json.dumps({"genera": {}}))
    out = str(tmp_path / "made")
    neon.make(Namespace(counted=counted, catalog=catalog, names=names, genera=str(tmp_path / "genera.json"), likely_errors=str(tmp_path / "errors.parquet"), leave_out=None, memory=None, out=out))
    return out


def rows(folder, kind):
    at, what, share = (np.fromfile(f"{folder}/{kind}.{x}", t).tolist() for x, t in (("at.u32", "<u4"), ("what.u32", "<u4"), ("share.u8", "u1")))
    return [list(zip(what[a:b], share[a:b])) for a, b in zip(at, at[1:])]


def test_each_sample_says_where_and_when_it_was_taken_and_what_it_holds(made):
    index = json.load(open(f"{made}/index.json"))
    assert index["samples"] == [["S1", "soil", "HARV", "001", "mineral", "", "", "2018-07-01", 10000], ["S2", "soil", "HARV", "001", "organic", "", "", "2018-07-01", 10000],
                                ["S3", "bed", "HOPB", "", "", "rock", "", "2019-04-02", 10000], ["S4", "water", "CRAM", "", "", "", "C0", "2020-10-01", 10000],
                                ["S5", "soil", "BART", "002", "mineral", "", "", "2018-10-01", 10000]]
    assert set(index["sites"]) == {"HARV", "HOPB", "CRAM", "BART"} and len(index["sites"]["HARV"]) == 6
    assert [n[:3] for n in index["names"]] == [["Amanita x", 1, 0], ["Russula emetica", 0, 0]]
    assert index["names"][1][3:] == [IDS[0][:32], 1]
    assert rows(made, "names") == [[(0, 1), (1, 2)], [(0, 1), (1, 1)], [(0, 0), (1, 1)], [(1, 0)], []]
    assert index["sequences"] == [[IDS[0][:32], 1, ["Russula emetica"], 99.5, 0], [IDS[3][:32], 1, ["Agaricus sp."], 95.0, 3]]
    assert rows(made, "sequences") == [[(0, 2)], [(0, 1)], [(0, 1), (1, 2)], [(0, 0), (1, 2)], [(1, 2)]]


@pytest.mark.parametrize("fits", [True, False])
def test_an_edition_gets_it_only_if_it_holds_the_same_samples_and_sequences(tmp_path, made, fits):
    old, new = tmp_path / "old", tmp_path / "new"
    old.mkdir()
    db = sqlite3.connect(old / "datamine.sqlite")
    db.executescript("create table sample (id, study); create table sequence (id blob, region int)")
    db.executemany("insert into sample values (?, ?)", [(f"S{n}", SOIL) for n in range(1, 6 if fits else 7)])
    db.executemany("insert into sequence values (?, 1)", [(bytes.fromhex(i),) for i in IDS])
    db.commit()
    db.close()
    file = old / "datamine.sqlite"
    (old / "manifest.json").write_text(json.dumps({"edition": "old", "counts": {}, "checks": [], "files": {file.name: {"bytes": file.stat().st_size, "sha256": checksum(file)}}}))
    if not fits:
        with pytest.raises(SystemExit):
            neon.add(old, made, new)
        assert not new.exists()
        return
    neon.add(old, made, new)
    files = json.loads((new / "manifest.json").read_text())["files"]
    assert {"neon/index.json", "neon/names.at.u32", "neon/sequences.share.u8"} < set(files) and os.path.samefile(file, new / file.name)
    neon.add(new, made, tmp_path / "again")  # a newer one takes the place of the old
