import json
import os
import sqlite3
import sys

import duckdb

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import ecology  # noqa: E402

A, B, C, D = (f"{x * 32}" for x in "abcd")
# leaf: found by 7, 1 usual. soil: found by none, 3 usual.
COLUMNS = {"sequence_id128": A, "study_groups": 8, "material: leaf": 7, "material: soil": 0, "material log2: leaf": 2.0, "material log2: soil": -2.0,
           "material_within": "leaf", "material_across_only": None, "material_mixed": None, "habitat: forest": None, "habitat log2: forest": None,
           "habitat_within": None, "habitat_across_only": None, "habitat_mixed": None, "may_not_be_a_fungus": None, "match_identity": 98.5, "genus": "Fusarium",
           "lifestyle": "plant pathogen", "fungaltraits_primary": "plant_pathogen", "fungaltraits_secondary": "", "funguild": "endophyte+other", "lifestyle_from": "this sequence"}


def made(tmp_path, *rows):
    con, db = duckdb.connect(), sqlite3.connect(":memory:")
    types = {k: "uuid" if k == "sequence_id128" else "bigint" if k == "study_groups" or ": " in k and "log2" not in k else "double" if "log2" in k or k == "match_identity" else "varchar" for k in COLUMNS}
    for region in (1, 2):
        con.execute(f"create table e{region} ({', '.join(f'"{k}" {t}' for k, t in types.items())})")
    for row in rows:
        con.execute(f"insert into e2 values ({', '.join('?' * len(COLUMNS))})", list((COLUMNS | row).values()))
    for region in (1, 2):
        con.execute(f"copy e{region} to '{tmp_path}/ITS{region}_ecology.parquet'")
    (tmp_path / "sampled.csv").write_text("region,kind,class,studies\nITS2,material,soil,600\nITS2,material,leaf,90\nITS2,habitat,forest,200\nITS1,material,leaf,100\n")
    # B is cut short in the public samples, and C is only on a specimen.
    con.execute("create table numbered as select unhex(id || id) as id, region, collection, number, open_ends from (values (?, 2, 1, 5, 0), (?, 2, 1, 6, 1), (?, 2, 0, 7, 0), (?, 2, 1, 8, 0)) t(id, region, collection, number, open_ends)", [A, B, C, D])
    ecology.add(con, db, tmp_path)
    return db, {n: json.loads(f) for n, f in db.execute("select number, facts from ecology where region = 2")}


def test_only_whole_public_sequences_of_the_edition_get_an_ecology_and_counts_follow_the_listed_classes(tmp_path):
    db, said = made(tmp_path, {}, {"sequence_id128": B}, {"sequence_id128": C}, {"sequence_id128": "e" * 32})
    assert db.execute("select class, studies from ecology_sampled where region = 2 and kind = 'material' order by position").fetchall() == [("leaf", 90), ("soil", 600)]
    assert said == {5: {"studies": 8, "material": [[7, 1.0], [0, 3.0]], "habitat": None, "stands_out": {"leaf": "within"}, "predicted": {
        "identity": 98.5, "through_group": False, "genus": "Fusarium", "lifestyle": "plant pathogen", "fungaltraits": ["plant_pathogen"], "funguild": ["endophyte"]}}}


def test_a_sequence_nobody_looked_up_has_no_prediction_and_one_without_a_match_says_so(tmp_path):
    none = {"match_identity": None, "genus": None, "lifestyle": None, "fungaltraits_primary": None, "fungaltraits_secondary": None, "funguild": None}
    _, said = made(tmp_path, none | {"lifestyle_from": "not searched"}, none | {"sequence_id128": D, "match_identity": 0.0, "genus": "", "lifestyle": "", "lifestyle_from": "97% group", "may_not_be_a_fungus": "green_alga"})
    assert said[5]["predicted"] is None and "may_not_be_a_fungus" not in said[5]
    assert said[8]["predicted"] == {"identity": None, "through_group": True, "genus": None, "lifestyle": None} and said[8]["may_not_be_a_fungus"] == "green alga"
