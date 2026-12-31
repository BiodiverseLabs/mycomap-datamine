import json
import os
import struct
import sys
import uuid

import duckdb
import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import not_searched  # noqa: E402
import study_lists  # noqa: E402
from layout import checksum  # noqa: E402
from names import plain  # noqa: E402

A, B, C = (uuid.UUID(x * 32) for x in "abc")


def found(folder, named, other=()):
    folder.mkdir()
    con = duckdb.connect()
    con.execute("create table named (k uuid, region tinyint, tier varchar, edits int, scored int, names varchar[], nonfungal boolean)")
    con.execute("create table other (k uuid, region tinyint, edits int, scored int, name varchar)")
    for row in named:
        con.execute("insert into named values (?, ?, ?, ?, ?, ?, ?)", list(row))
    con.execute(f"copy named to '{folder}/named.parquet'")
    if other:
        for row in other:
            con.execute("insert into other values (?, ?, ?, ?, ?)", list(row))
        con.execute(f"copy other to '{folder}/other.parquet'")
    return str(folder)


def made(tmp_path, *folders):
    study_lists.names(folders, tmp_path)
    raw = (tmp_path / "named.bin").read_bytes()
    return json.loads((tmp_path / "names.json").read_text()), [(uuid.UUID(bytes=k), *rest) for k, *rest in struct.iter_unpack("<16sBHI", raw)]


def test_names_are_spelled_one_way_and_sorted_and_an_identity_is_never_rounded_up(tmp_path):
    first = found(tmp_path / "one", [(B, 2, "M", 0, 200, ["Russula emetica"], False), (A, 2, "U", 1, 201, ["Psathyrella ssp. b", "Psathyrella candolleana (Fr.) Maire", "Psathyrella candolleana"], False),
                                     (C, 1, "T", 1, 3000, ["Amanita x"], True)], [(C, 2, 7, 200, "Agaricus sp.")])
    second = found(tmp_path / "two", [(A, 1, "M", 1, 5000, ["Russula emetica"], False)])
    groups, rows = made(tmp_path, first, second)
    assert groups == [["nearest", ["Agaricus sp."]], ["unite", ["Psathyrella candolleana", "Psathyrella subsp. b"]], ["mycomap", ["Russula emetica"]]]
    assert rows == [(A, 1, 999, 3), (A, 2, 995, 2), (B, 2, 1000, 3), (C, 2, 965, 1)]  # in the order of the IDs; what is no fungus has no name


def test_a_sequence_in_two_folders_is_refused(tmp_path):
    row = (A, 2, "M", 0, 200, ["Russula emetica"], False)
    with pytest.raises(SystemExit):
        study_lists.names([found(tmp_path / "one", [row]), found(tmp_path / "two", [row])], tmp_path)


def test_names_lose_their_authors_only():
    assert [plain(n) for n in ("Psathyrella candolleana (Fr.) Maire", "Russula 'IN-02'", "claricolor Fr.", "Amanita muscaria ssp. flavivolvata")] == [
        "Psathyrella candolleana", "Russula 'IN-02'", "claricolor", "Amanita muscaria subsp. flavivolvata"]


def edition(tmp_path):
    old = tmp_path / "old"
    (old / "pages").mkdir(parents=True)
    (old / "datamine.sqlite").write_text("the data")
    (old / "pages/not-searched.json").write_text("older")
    files = {n: {"bytes": 1, "sha256": checksum(old / n)} for n in ("datamine.sqlite", "pages/not-searched.json")}
    (old / "manifest.json").write_text(json.dumps({"edition": "old", "counts": {"found": 1}, "checks": [1], "files": files, "specimens": "2026-01-01"}))
    lists = tmp_path / "lists"
    lists.mkdir()
    (lists / "index.json").write_text(json.dumps({"of": files["datamine.sqlite"]["sha256"]}))
    return old, lists


def test_the_lists_go_into_a_new_edition_and_the_old_one_stays(tmp_path):
    old, lists = edition(tmp_path)
    (tmp_path / "why.json").write_text("newer")
    study_lists.add(old, lists, tmp_path / "new", tmp_path / "why.json")
    manifest = json.loads((tmp_path / "new/manifest.json").read_text())
    assert (manifest["edition"], manifest["specimens"], "studied/index.json" in manifest["files"]) == ("new", "2026-01-01", True)
    assert ((tmp_path / "new/pages/not-searched.json").read_text(), (old / "pages/not-searched.json").read_text()) == ("newer", "older")
    assert os.path.samefile(tmp_path / "new/datamine.sqlite", old / "datamine.sqlite") and not (old / "studied").exists()


def test_lists_of_other_data_are_refused(tmp_path):
    old, lists = edition(tmp_path)
    (lists / "index.json").write_text('{"of": "something else"}')
    with pytest.raises(SystemExit):
        study_lists.add(old, lists, tmp_path / "new")
    assert not (tmp_path / "new").exists()


def test_every_sample_that_is_left_out_has_one_reason(tmp_path):
    con = duckdb.connect()
    runs = {  # run: study, sample, repeat_of, copy_of, role in the counting list, read
        "R1": ("S1", "a", None, None, "sample", True),
        "R2": ("S1", "b", None, "R9", None, False),       # deposited under S2 too
        "R3": ("S1", "c", "R2", None, None, False),       # repeats a run that is itself a copy
        "R4": ("S1", "d", "R1", None, None, False),       # repeats one of its own study
        "R5": ("S1", "e", None, None, "negative", True),
        "R6": ("S1", "f", None, None, "unknown", True),
        "R7": ("S1", "a", "R1", None, None, False),       # another run of a sample that is searched
        "R8": ("S1", "g", None, None, None, False),       # not collected yet
        "R10": ("S1", "h", None, "R11", None, False),     # a copy of a control
        "R12": ("S1", "i", None, None, None, False),      # its archive has no complete file
        "R9": ("S2", "z", None, None, "sample", True),
        "R11": ("S2", "y", None, None, "negative", True),
    }
    con.execute("create table r (run varchar, study varchar, sample_unit varchar, repeat_of varchar, copy_of varchar, role varchar, read boolean)")
    for run, row in runs.items():
        con.execute("insert into r values (?, ?, ?, ?, ?, ?, ?)", [run, *row])
    con.execute(f"copy (select run, study, 'ready' as status, 'USA, Canada, Mexico' as region_group, 'USA' as country, 9 as reads, case when run <> 'R12' then 9 end as fastq_bytes, null::int as sra_mb from r) to '{tmp_path}/runs.parquet'")
    con.execute(f"copy (select run, sample_unit, repeat_of from r) to '{tmp_path}/sample_units.parquet'")
    con.execute(f"copy (select run, role as control_role from r where role is not null) to '{tmp_path}/runs.csv' (header)")
    con.execute(f"copy (select run, case role when 'unknown' then null else role end as role from r where read) to '{tmp_path}/read.parquet'")
    con.execute(f"copy (select run, copy_of from r where copy_of is not null) to '{tmp_path}/copies.parquet'")
    not_searched.main(tmp_path, tmp_path / "runs.csv", tmp_path / "read.parquet", tmp_path / "copies.parquet", tmp_path / "out.json")
    assert json.loads((tmp_path / "out.json").read_text()) == {"S1": {"copies": 2, "copied_from": [["S2", 2]], "repeats": 1, "negative": 2, "unclear": 1, "broken": 1}, "S2": {"negative": 1}}

    # 18S and 28S. R2 and R8 hold them too, and are searched for them or not; the rest were read for these genes alone.
    loci = tmp_path / "loci"
    loci.mkdir()
    rows = "(values ('R2', 'S1', 'other name', 'sample', true), ('R8', 'S1', 'g', 'negative', true), ('L1', 'S1', 'k', 'sample', false), ('L2', 'S1', 'm', 'mock', true), ('L3', 'S3', 'n', 'sample', true), ('L4', 'S3', 'o', null, false)) v(run, study, sample_unit, role, read)"
    con.execute(f"copy (select run, study, 'Rest of North America' as region_group, 'Panama' as country, 9 as reads, 9 as fastq_bytes, null::int as sra_mb from {rows}) to '{loci}/runs.parquet'")
    con.execute(f"copy (select run, sample_unit, null::varchar as repeat_of from {rows}) to '{loci}/sample_units.parquet'")
    con.execute(f"copy (select run, role as control_role from {rows} where role is not null) to '{loci}/listed.csv' (header)")
    counted = loci / "counted"
    counted.mkdir()
    con.execute(f"copy (select run, role from {rows} where role is not null) to '{counted}/runs.parquet'")
    con.execute(f"copy (select run, 3 as region, 9 as reads from {rows} where read) to '{counted}/totals.parquet'")
    not_searched.main(tmp_path, tmp_path / "runs.csv", tmp_path / "read.parquet", tmp_path / "copies.parquet", tmp_path / "both.json", loci, loci / "listed.csv", counted)
    assert json.loads((tmp_path / "both.json").read_text()) == {"S1": {"copies": 1, "copied_from": [["S2", 1]], "repeats": 1, "negative": 3, "mock": 1, "unclear": 1, "broken": 1, "unread": 1}, "S2": {"negative": 1}, "S3": {"unread": 1}}
