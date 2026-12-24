"""Which name a sequence counts under when several are equally close, and what the Places page reads."""
import json
import os
import sqlite3
import sys
import uuid

import duckdb
import numpy as np
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import build  # noqa: E402
import place_names  # noqa: E402
from layout import write_manifest  # noqa: E402


def tied(some):
    return {g: (names, np.array(samples)) for g, (names, samples) in some.items()}


def test_a_tie_goes_to_a_name_known_from_the_place():
    groups = {1: (["A a", "A b"], [1, 2]), 2: (["A c"], [3])}
    assert place_names.share_out(tied(groups), {"A b": 1}) == {1: "A b", 2: "A c"}


def test_a_tie_goes_to_a_name_that_other_dna_is_sure_of():
    assert place_names.share_out(tied({1: (["A a", "A b"], [1, 2]), 2: (["A b"], [3])}), {}) == {1: "A b", 2: "A b"}


def test_a_tie_between_known_names_goes_to_the_one_with_more_specimens():
    assert place_names.share_out(tied({1: (["A a", "A b"], [1])}), {"A a": 1, "A b": 5}) == {1: "A b"}


def test_samples_that_may_hold_another_species_are_counted():
    groups = {1: (["A a", "A b", "A c"], [1, 2, 3]), 2: (["A a"], [3, 4])}
    rows = list(place_names.species_of(tied(groups), {}, {1: 2, 2: 0}, np.zeros(5), {}, {1: 7, 2: 1}))
    assert rows == [["A a", 4, 1, 0, 8, [], 2, ["A b", "A c"], 0]]


def test_ties_that_one_name_explains_are_one_species():
    groups = {1: (["A a", "A b"], [1]), 2: (["A b", "A c"], [2])}
    assert set(place_names.share_out(tied(groups), {}).values()) == {"A b"}


def test_one_species_written_in_several_ways_is_one():
    assert [place_names.plain(n) for n in ("claricolor Fr.", "gemmata (Fr.) Bertill.", "muscaria ssp. alba", "sp. 'Big IN01'", "cf. aleuriatus sensu CA", "croceus group")] == [
        "claricolor", "gemmata", "muscaria subsp. alba", "sp. 'Big IN01'", "cf. aleuriatus sensu CA", "croceus group"]
    base = {"places": [], "genera": {"Cortinarius": {"claricolor": [[0, 2]], "claricolor Fr.": [[0, 1], [3, 1]]}}}
    assert place_names.merged(base)["genera"] == {"Cortinarius": {"claricolor": [[0, 3], [3, 1]]}}


def matched(tmp_path):
    con, made = duckdb.connect(), tmp_path / "made"
    made.mkdir()
    ids = [uuid.UUID(int=i) for i in range(1, 4)]
    con.execute(f"copy (select * from (values (1, 'M', ['Psathyrella candolleana']), (2, 'T', ['Psathyrella ammophila', 'Psathyrella b'])) t(g, tier, names)) to '{made}/groups.parquet'")
    con.execute(f"""copy (select *, false as nonfungal from (values ('M', ['Psathyrella candolleana'], '{ids[0]}'::uuid, 1, 0, 200, 3, 2),
        ('T', ['Psathyrella ammophila', 'Psathyrella b'], '{ids[1]}'::uuid, 2, 1, 200, 1, 1)) t(tier, names, k, region, edits, scored, samples, studies)) to '{made}/named.parquet'""")
    con.execute(f"copy (select * from (values (10, 'S1', 0), (11, 'S1', 0), (12, 'S2', 1)) t(number, study_group, place)) to '{made}/samples.parquet'")
    con.execute(f"copy (select * from (values (1, 10), (1, 11), (1, 12), (2, 10)) t(g, sample)) to '{made}/group_sample.parquet'")
    con.execute(f"""copy (select * from (values
        (1, 0, 1, [{{'k': '{ids[0]}'::uuid, 'region': 1, 'samples': 2, 'studies': 1, 'all': 2}}]), (1, 1, 1, [{{'k': '{ids[0]}'::uuid, 'region': 1, 'samples': 1, 'studies': 1, 'all': 2}}]),
        (2, 0, 1, [{{'k': '{ids[1]}'::uuid, 'region': 2, 'samples': 1, 'studies': 1, 'all': 1}}])) t(g, place, n, top)) to '{made}/group_place.parquet'""")
    con.execute(f"""copy (select 'Psathyrella' as genus, 0 as place, 5 as n, 2 as only_genus,
        [{{'k': '{ids[2]}'::uuid, 'region': 2, 'samples': 4, 'studies': 3, 'name': 'Psathyrella', 'pct': 99.5}}] as top) to '{made}/other_place.parquet'""")
    (tmp_path / "genera.json").write_text(json.dumps({"places": [["US", "Indiana", 9], ["CR", "Costa Rica", 1]], "genera": {"Psathyrella": {"b": [[0, 2]]}, "Inocybe": {"c": [[1, 1]]}}}))
    (tmp_path / "places.json").write_text(json.dumps([["USA", "Indiana"], ["USA", "Ohio"], ["Costa Rica", "Costa Rica"]]))
    return made, ids


def test_what_the_page_reads(tmp_path):
    made, ids = matched(tmp_path)
    place_names.make(made, tmp_path / "genera.json", tmp_path / "places.json", tmp_path / "out")
    found = json.loads((tmp_path / "out/names/Ps.json").read_text())["Psathyrella"]
    assert found["candolleana"] == [[-1, 3, 2, 0, 1, [[ids[0].hex, 1, 2, 3, 100.0]]], [0, 2, 1, 0, 1, [[ids[0].hex, 1, 1, 2, 100.0]]], [1, 1, 1, 0, 1, [[ids[0].hex, 1, 1, 1, 100.0]]]]
    assert found["b"] == [[-1, 1, 1, 1, 1, [[ids[1].hex, 2, 1, 1, 99.5]], 1, ["Psathyrella ammophila"], 0], [0, 1, 1, 1, 1, [[ids[1].hex, 2, 1, 1, 99.5]], 1, ["Psathyrella ammophila"], 0]]
    assert "ammophila" not in found
    assert json.loads((tmp_path / "out/others/Ps.json").read_text()) == {"Psathyrella": [[0, 5, 2, [[ids[2].hex, 2, 4, 3, "Psathyrella", 99.5]]]]}
    assert json.loads((tmp_path / "out/index.json").read_text())["genera"] == {"Psathyrella": 3}


@pytest.mark.parametrize("held", [2, 1])
def test_a_new_edition_gets_the_lists_only_if_it_has_their_sequences(tmp_path, held):
    found, ids = matched(tmp_path)
    made = tmp_path / "out"
    place_names.make(found, tmp_path / "genera.json", tmp_path / "places.json", made)
    old, new = tmp_path / "2026-12-24", tmp_path / "2026-12-24-names"
    (old / "pages").mkdir(parents=True)
    was = (tmp_path / "genera.json").read_text()
    (old / "pages/place-genera.json").write_text(was)
    db = sqlite3.connect(old / "datamine.sqlite")
    db.executescript(build.SCHEMA)
    db.executemany("insert into sequence values (?, ?, 1, ?, 0)", [(ids[i].bytes + b"x" * 16, i + 1, i) for i in range(held)])
    db.commit()
    db.close()
    write_manifest(str(old), "2026-12-24", {}, [])
    if held < 2:
        with pytest.raises(SystemExit, match="other runs"):
            place_names.add(old, made, new)
        assert not new.exists()
        return
    place_names.add(old, made, new)
    said = json.loads((new / "manifest.json").read_text())
    assert said["edition"] == "2026-12-24-names" and {"pages/place-names/index.json", "pages/place-names/names/Ps.json", "pages/place-genera.json"} <= set(said["files"])
    assert (old / "pages/place-genera.json").read_text() == was and not (old / "pages/place-names").exists()
    # Again, from the edition that has them: its files are not written over.
    before = (new / "pages/place-names/index.json").stat().st_ino
    place_names.add(new, made, tmp_path / "again")
    assert (new / "pages/place-names/index.json").stat().st_ino == before != (tmp_path / "again/pages/place-names/index.json").stat().st_ino
