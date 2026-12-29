"""The daily update of the specimens, from files like the ones MycoMap.org publishes every night to an edition the site can use."""
import csv
import gzip
import hashlib
import io
import json
import os
import random
import shutil
import sqlite3
import sys

import duckdb
import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import build  # noqa: E402
import update_specimens  # noqa: E402
import voucher_files  # noqa: E402
from its_anchors import COLUMNS, COMPLEMENT, SSU_END, locate  # noqa: E402
from layout import checksum, write_manifest  # noqa: E402

S58 = "AACTTTCAACAACGGATCTCTTGGCTCTCGCATCGATGAAGAACGCAGCGAAATGCGATAAGTAATGTGAATTGCAGAATTCAGTGAATCATCGAATCTTTGAACGCACCTTGCGCCCTTTGGTATTCCGAAGGGCATGCCTGTTTGAGTGTCATT"
LSU = "TTGACCTCAAATCAGGTAGGACTACCCGCTGAACTTAAGC"


def some(seed, length):
    return "".join(random.Random(seed).choices("ACGT", k=length))


def its(seed):
    return SSU_END + some(seed, 150) + S58 + some(seed + 1000, 160) + LSU


NAMES = ["mm_id", "sequence_id", "name", "genus", "family", "order", "method", "on_validated_record", "in_reference_set", "flags", "length", "genbank_accession", "observation", "observation_url", "validation", "in_blast_db"]
RECORDS = ["source", "source_id", "scientific_name", "observed_on", "place", "country", "state", "latitude", "longitude", "coordinates_obscured", "fungarium_specimen", "sequence_ids"]


def night(folder, date, specimens, lose=()):
    """One night's files and the list of them. `specimens`: MM number, bases, name, observation, validated."""
    folder.mkdir()

    def table(columns, rows, delimiter):
        out = io.StringIO()
        w = csv.DictWriter(out, columns, delimiter=delimiter, lineterminator="\n", restval="")
        w.writeheader()
        w.writerows(rows)
        return out.getvalue()

    named = [{"mm_id": f"MM{n}", "sequence_id": n, "name": name, "genus": name.split()[0], "on_validated_record": "yes" if good else "no", "in_reference_set": "yes" if good else "no",
              "observation": seen, "observation_url": seen.replace("inat:", "https://www.inaturalist.org/observations/"), "validation": "verified" if good else "not_assessed", "in_blast_db": "yes"} for n, _, name, seen, good in specimens]
    texts = {
        "mycomap-blast-fasta": "".join(f">lcl|MM{n} {name}\n{bases[:100]}\n{bases[100:]}\n" for n, bases, name, *_ in specimens),
        "mycomap-sequences": table(NAMES, named, "\t"),
        "specimen-links": table(["sequence_id", "mm_id", "record_number", "run_name", "plate", "well"], [{"sequence_id": n, "mm_id": f"MM{n}", "record_number": f"X{n}"} for n, *_ in specimens] + [{"sequence_id": 999}], "\t"),
        "validated-records": table(RECORDS, [{"source": "iNaturalist", "source_id": seen.removeprefix("inat:"), "place": 'a "quoted", place', "country": "US", "state": "Indiana", "latitude": 39.3, "longitude": -86.4, "coordinates_obscured": "yes",
                                              "sequence_ids": f"MM{n} MM{n + 5000}"} for n, *_, seen, good in specimens if good], ","),
        "type-specimens": table(["accession", "type_material", "annotated_as_type", "mycoportal_number"], [{"accession": "AB1.1", "type_material": "two\nlines", "annotated_as_type": "Yes", "mycoportal_number": "mp 77"}], ","),
    }
    files = []
    for i, content in texts.items():
        path = folder / f"{i}.gz"
        path.write_bytes(gzip.compress(content.encode()))
        if i not in lose:
            files.append({"id": i, "url": f"file://{path}", "sha256": checksum(path)})
    (folder / "list.json").write_text(json.dumps({"latest": {"version": date, "files": files}}))
    return f"file://{folder}/list.json"


FIRST = [(n, its(n), "Psathyrella candolleana", f"inat:{n}", n % 2 == 0) for n in range(1, 101)]


@pytest.fixture
def live(tmp_path, monkeypatch):
    """An edition as build.py leaves it, and in place of its-search a tool that takes all of a sequence as its ITS2."""
    tool = tmp_path / "tool"
    tool.write_text(f"""#!{sys.executable}
import sys
rows = [x.split("\\t") for x in sys.stdin.read().splitlines()]
if sys.argv[1] == "cut":
    for record, bases in rows:
        print(record, "cut", "ITS2", "closed", "closed", bases, sep="\\t")
elif sys.argv[1] == "adjusted":
    for key, a, b in rows:
        print(key, sum(x != y for x, y in zip(a, b)), len(a), a, b, sep="\\t")
else:
    order = sorted({{x[2] for x in rows}})
    open(sys.argv[2], "w").write("\\n".join(order))
    for x in rows:
        print(x[0], order.index(x[2]), sep="\\t")
""")
    tool.chmod(0o755)
    monkeypatch.setattr(build.prepare_vouchers, "TOOL", str(tool))
    monkeypatch.setattr(update_specimens, "linked_observations", lambda sequences, out: open(out, "w").write("inat,mo\n1,500\n") and None)

    old = tmp_path / "editions" / "2026-12-22"
    for d in ("pages", "downloads", "vouchers"):
        (old / d).mkdir(parents=True)
    night(tmp_path / "first", "2026-12-22", FIRST)
    files = tmp_path / "files"
    files.mkdir()
    for i, name in voucher_files.FILES.items():
        os.link(tmp_path / "first" / f"{i}.gz", files / name)
    voucher_files.main(str(files), str(old / "vouchers/voucher_sequences.parquet"))
    duckdb.connect().execute(f"""copy (select 'AB1' as accession, 'Psathyrella typica' as organism, 'US' as country_and_place, 'x' as genbank_url, '2020' as collection_date, 'type' as type_status, 'holotype' as type_category,
        '' as specimen_voucher, 'Yes' as specimen_type_decision, '{its(500)}' as sequence, null::int as start_58S, null::int as end_58S, null::int as ssu_end, null::int as lsu_start, 'full' as its1, 'full' as its2)
        to '{old}/vouchers/type_sequences.parquet'""")
    (old / "vouchers/linked_observations.csv").write_text("inat,mo\n")
    (old / "vouchers/leave_out.txt").write_text("MM3\n")
    (old / "flanks.tsv").write_text("")
    (old / "ecology.sqlite").write_text("where they stand out")
    for region in build.REGIONS:
        (old / f"vouchers.{region}.seg").write_text("old")
    (old / "pages/place-genera.json").write_text(json.dumps({"places": [["US", "Indiana"], ["CR", "Costa Rica"]], "genera": {"Psathyrella": {"candolleana": [[0, 5], [1, 2]]}}}))
    (old / "pages/names.json").write_text("{}")
    db = sqlite3.connect(old / "datamine.sqlite")
    db.executescript(build.SCHEMA)
    for number, seed in ((0, 2), (1, 201)):  # MM2's bases, and those of a specimen that is new the next night
        db.execute("insert into sequence values (?, 2, 1, ?, 0)", (hashlib.sha256(its(seed).encode()).digest(), number))
        db.execute("insert into found values (2, ?, 0, 10)", (number,))
    db.execute("insert into sample values (0, 'SAMN1', 'SRR1', 'SRP1', ?)", (json.dumps({"id": "SAMN1", "study": "SRP1", "state": "Indiana", "map": [700, 400]}),))
    db.execute("insert into sample values (1, 'SAMN2', 'SRR2', 'SRP2', ?)", (json.dumps({"id": "SAMN2", "study": "SRP2", "country": "Costa Rica"}),))
    db.commit()
    db.close()
    write_manifest(str(old), "2026-12-22", {"sequence": 101, "record": 100, "link": 100, "found": 2}, [{"id": "a"}], "2026-12-21", "2026-12-22")
    return old


def content(folder):
    return {p.relative_to(folder): checksum(p) for p in sorted(folder.rglob("*")) if p.is_file()}


NEXT = [(n, b, "Psathyrella renamed" if n == 5 else name, seen, good or n == 7) for n, b, name, seen, good in FIRST if n != 9] + [(201, its(201), "Psathyrella nova", "inat:201", True)]


def test_the_nights_files_become_an_edition_with_todays_specimens_and_the_old_one_is_left_alone(live, tmp_path):
    before = content(live)
    url = night(tmp_path / "next", "2026-12-23", NEXT)
    made = update_specimens.update(str(live), str(live.parent), url)
    assert made == f"{live.parent}/2026-12-23-specimens"
    assert content(live) == before
    assert os.path.samefile(f"{made}/datamine.sqlite", live / "datamine.sqlite"), "the samples are stored once"

    db = sqlite3.connect(f"{made}/specimens.sqlite")
    records = {i: json.loads(f) for i, f in db.execute("select id, facts from record")}
    assert "MM201" in records and "MM9" not in records, "a new specimen can be found, and one that MycoMap.org took down can't"
    assert "MM3" not in records, "what was left out stays out"
    assert records["MM5"]["name"] == "Psathyrella renamed"
    assert records["AB1"]["marks"] == build.TYPE, "GenBank's types stay"
    assert (records["MM7"]["marks"], records["MM5"]["marks"]) == (build.VALIDATED | build.NAMED, 0)
    assert records["MM7"]["map"] and "latitude" not in records["MM7"]
    assert db.execute("select count(*) from sequence s join link l using (region, number) join record r on r.number = l.record where r.id = 'MM201' and s.id = ?", (hashlib.sha256(its(201).encode()).digest(),)).fetchone() == (1,)

    names = json.load(open(f"{made}/pages/names.json"))
    ids = {x[0] for x in names["genera"]["Psathyrella"][1]}
    assert ids == {hashlib.sha256(its(n).encode()).hexdigest()[:32] for n in (2, 201)}, "the home page knows which public sequences are identical to a named specimen"
    assert names["places"] == [["Indiana", "USA"], ["Costa Rica", "Costa Rica"]] and names["samples"] == [[700, 400, 0, 1], [None, None, 1, 1]], "a country listed whole is a place"
    manifest = json.load(open(f"{made}/manifest.json"))
    assert (manifest["edition"], manifest["catalog"], manifest["specimens"]) == ("2026-12-23-specimens", "2026-12-21", "2026-12-23")
    assert manifest["counts"] == {"sequence": 2 + 2 * len(records), "record": len(records), "link": 2 * len(records), "found": 2}, "each has an ITS1 and an ITS2"
    for name, facts in manifest["files"].items():
        assert checksum(f"{made}/{name}") == facts["sha256"], name

    assert os.path.samefile(f"{made}/ecology.sqlite", live / "ecology.sqlite") and "ecology.sqlite" in manifest["files"]

    assert update_specimens.update(made, str(live.parent), url) is None, "the same files are not used twice"
    later = night(tmp_path / "later", "2026-12-24", NEXT[1:])
    again = update_specimens.update(made, str(live.parent), later)
    kept = {r[0] for r in sqlite3.connect(f"{again}/specimens.sqlite").execute("select id from record")}
    assert "MM1" not in kept and "MM201" in kept, "an update can follow an update"
    assert sorted(p.name for p in live.parent.iterdir()) == ["2026-12-22", "2026-12-23-specimens", "2026-12-24-specimens"], "nothing is left behind"


def test_rows_are_held_some_at_a_time_and_none_is_lost(live, tmp_path, monkeypatch):
    url = night(tmp_path / "next", "2026-12-23", NEXT)
    db = sqlite3.connect(live / "datamine.sqlite")
    db.execute("insert into found values (2, 0, 1, 5)")  # so that MM2's bases are in two samples of two studies
    db.commit()
    db.close()
    at_once = update_specimens.update(str(live), str(live.parent), url)
    whole = checksum(f"{at_once}/pages/names.json")
    shutil.rmtree(at_once)
    monkeypatch.setattr(update_specimens, "ROWS", 1)
    one_by_one = update_specimens.update(str(live), str(live.parent), url)
    assert checksum(f"{one_by_one}/pages/names.json") == whole
    names = json.load(open(f"{one_by_one}/pages/names.json"))
    found = {x[0]: x[2:] for x in names["genera"]["Psathyrella"][1]}
    assert found[hashlib.sha256(its(2).encode()).hexdigest()[:32]] == [2, [0, 1]], "both studies and both places"


def test_the_update_goes_on_without_a_limit_when_the_limit_is_too_low(live, tmp_path, monkeypatch, capsys):
    url, limits, main = night(tmp_path / "next", "2026-12-23", NEXT), [], voucher_files.main

    def needs_much(downloads, out, earlier, con):
        limits.append(con and con.execute("select current_setting('memory_limit')").fetchone()[0])
        if con:
            open(out, "w").write("half")
            raise duckdb.OutOfMemoryException("Out of Memory Error: failed to allocate")
        main(downloads, out, earlier)
    monkeypatch.setattr(voucher_files, "main", needs_much)
    made = update_specimens.update(str(live), str(live.parent), url)
    assert limits[0] and limits[1:] == [None] and "trying again" in capsys.readouterr().err
    assert ("MM201",) in sqlite3.connect(f"{made}/specimens.sqlite").execute("select id from record").fetchall()


def test_an_edition_installed_after_the_days_update_gets_that_days_specimens_too(live, tmp_path):
    url = night(tmp_path / "next", "2026-12-23", NEXT)
    first = update_specimens.update(str(live), str(live.parent), url)
    before = content(live.parent / "2026-12-23-specimens")
    other = live.parent / "2026-12-27-full"
    shutil.copytree(live, other)
    manifest = json.loads((other / "manifest.json").read_text())
    (other / "manifest.json").write_text(json.dumps({k: v for k, v in manifest.items() if k != "specimens"} | {"edition": "2026-12-27-full"}))
    made = update_specimens.update(str(other), str(live.parent), url)
    assert made == f"{first}-2" and json.load(open(f"{made}/manifest.json"))["edition"] == "2026-12-23-specimens-2"
    assert content(live.parent / "2026-12-23-specimens") == before, "the one that was live is still there to go back to"
    with pytest.raises(SystemExit, match="exists but is not live"):  # as after a failed check
        update_specimens.update(str(other), str(live.parent), url)


def test_files_that_are_damaged_missing_or_lost_their_specimens_are_refused(live, tmp_path):
    good = night(tmp_path / "good", "2026-12-23", NEXT)
    (tmp_path / "good/specimen-links.gz").write_bytes(b"something else")
    for url, why in ((good, "checksum"), (night(tmp_path / "lost", "2026-12-23", NEXT, lose=("type-specimens",)), "lack type-specimens"),
                     (night(tmp_path / "few", "2026-12-23", FIRST[:90]), "look at them"), (night(tmp_path / "unnamed", "2026-12-23", [(*x[:4], False) for x in FIRST]), "look at them")):
        with pytest.raises(SystemExit, match=why):
            update_specimens.update(str(live), str(live.parent), url)
    assert [p.name for p in live.parent.iterdir()] == ["2026-12-22"]


def test_a_sequence_read_backwards_is_turned_round_and_known_places_are_kept(tmp_path):
    turned = its(1).translate(COMPLEMENT)[::-1]
    found = dict(zip(COLUMNS, locate(turned)))
    assert found == {**dict(zip(COLUMNS, locate(its(1)))), "orientation": "-"}
    assert (found["region"], found["ssu_end"], found["start_58S"], found["end_58S"]) == ("full ITS", 13, 163, 163 + len(S58))
    assert locate(some(3, 300))[-1] == "not located"

    def made(name, bases, earlier=None):
        night(tmp_path / name, "2026-12-23", [(1, bases, "Psathyrella nova", "inat:1", True)])
        for i, file in voucher_files.FILES.items():
            os.rename(tmp_path / name / f"{i}.gz", tmp_path / name / file)
        voucher_files.main(str(tmp_path / name), str(tmp_path / f"{name}.parquet"), earlier)
        return duckdb.connect().execute(f"select sequence, start_58S, state from '{tmp_path}/{name}.parquet'").fetchall()

    assert made("a", turned) == [(its(1), 163, "Indiana")]
    # A mark in the earlier file shows whether its places were used.
    duckdb.connect().execute(f"copy (select * replace (99 as start_58S) from '{tmp_path}/a.parquet') to '{tmp_path}/marked.parquet'")
    assert made("b", turned, f"{tmp_path}/marked.parquet") == [(its(1), 99, "Indiana")]
    assert made("c", its(2), f"{tmp_path}/marked.parquet") == [(its(2), 163, "Indiana")], "changed bases are looked at anew"


def test_the_other_sequences_of_a_validated_observation_get_its_place_unless_they_are_something_elses(tmp_path):
    """MycoMap.org lists at most two sequences with a record. The rest lost their place whenever it chose two others."""
    night(tmp_path / "n", "2026-12-23", [(n, its(n), "Psathyrella nova", seen, False) for n, seen in ((1, "inat:7"), (2, "inat:7"), (3, "inat:7"), (4, "inat:7"), (5, "mo:7"), (6, "inat:8"), (7, "mp:9"), (8, ""))])
    for i, file in voucher_files.FILES.items():
        os.rename(tmp_path / "n" / f"{i}.gz", tmp_path / "n" / file)

    def change(name, edit, delimiter, more=False):
        path = tmp_path / "n" / voucher_files.FILES[name]
        rows = list(csv.DictReader(io.StringIO(gzip.decompress(path.read_bytes()).decode()), delimiter=delimiter))
        rows, out = list(edit(rows)), io.StringIO()
        w = csv.DictWriter(out, list(rows[0]) if more else NAMES if name == "mycomap-sequences" else RECORDS, delimiter=delimiter, restval="", lineterminator="\n")
        w.writeheader()
        w.writerows(rows)
        path.write_bytes(gzip.compress(out.getvalue().encode()))

    flags = {"MM3": "contaminant,low", "MM4": "low"}
    change("mycomap-sequences", lambda rows: [r | {"flags": flags.get(r["mm_id"], "")} for r in rows], "\t")
    change("validated-records", lambda _: [{"source": "iNaturalist", "source_id": "7", "scientific_name": "Psathyrella nova", "country": "US", "state": "Ohio", "latitude": 40, "longitude": -83, "sequence_ids": "MM1"},
                                           {"source": "MycoPortal", "source_id": "9", "country": "US", "state": "Maine"}, {"source": "Sequences", "source_id": "8", "state": "Utah"}], ",")
    def found():
        voucher_files.main(str(tmp_path / "n"), str(tmp_path / "out.parquet"))
        return duckdb.connect().execute(f"select mm_id, state, latitude, record_name from '{tmp_path}/out.parquet'").fetchall()

    before = found()
    assert before == [("MM1", "Ohio", 40, "Psathyrella nova"), ("MM2", "Ohio", 40, None), ("MM3", None, None, None), ("MM4", "Ohio", 40, None), ("MM5", None, None, None),
                     ("MM6", None, None, None), ("MM7", "Maine", None, None), ("MM8", None, None, None)]

    # Newer files also say which sequences are a record's others, whatever observation they are filed under.
    change("mycomap-sequences", lambda rows: [r | {"record_read": "main" if r["mm_id"] == "MM1" else ""} for r in rows], "\t", more=True)
    change("validated-records", lambda rows: [r | {"other_sequence_ids": "MM1 MM3 MM6" if r["source_id"] == "9" else "MM2 MM3" if r["source_id"] == "7" else ""} for r in rows], ",", more=True)
    named = {"MM2": ("MM2", "Ohio", 40, "Psathyrella nova"), "MM6": ("MM6", "Maine", None, None)}
    assert found() == [named.get(x[0], x) for x in before], "a contaminant gets nothing, and MM1 stays with the record it is a main sequence of"
