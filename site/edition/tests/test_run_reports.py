"""The report of a sequencing run: what it added, what else is in its wells, and when it is made again."""
import csv
import gzip
import hashlib
import io
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys

import duckdb
import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [os.path.dirname(HERE), HERE]
import build  # noqa: E402
import run_reports  # noqa: E402
import specimen_reads  # noqa: E402
import update_specimens  # noqa: E402
from layout import checksum  # noqa: E402
from test_mycomap_source import TRASH, halves, part, with_trash  # noqa: E402, F401
from test_specimens_update import NEXT, its, live, night, some  # noqa: E402, F401

MAIN = {2: "Psathyrella duo", 4: "Coprinopsis quattuor", 5: "Amanita quinque", 6: "Psathyrella sex", 700: "Mycena septem"}


def well(plate, place, observation, *sequences, trashed=()):
    return {"plate": plate, "well": place, "number": 1, "kind": "specimen", "observation": observation, "sequences": list(sequences), "trashed": list(trashed)}


def entry(version=1, wells=None, **more):
    return {"id": 9, "name": "Run162", "removed": False, "version": version, "changed_at": "2026-12-20T00:00:00Z", "reads_status": "none", "unplaced_sequences": [], "wells": wells or [
        well(1, "A01", "inat:2", 2, 1011), well(1, "A02", "inat:4", 4), well(2, "A01", "inat:6", 6), well(3, "D05", "inat:700", 700), well(3, "H12", "inat:5", 5, trashed=[901, 902]),
        {"plate": 4, "well": "A01", "number": 1, "kind": "empty"}], **more}


@pytest.fixture
def edition(halves, tmp_path):  # noqa: F811
    """MM2 is in public samples, and MM4 on a specimen of another run. MM1011 is another organism on MM2's specimen, and MM902, in the Trash, has MM700's sequence."""
    with open(tmp_path / "tool") as f:
        tool = f.read()
    with open(tmp_path / "tool", "w") as f:
        f.write(tool.replace('import sys\n', 'import sys\nif sys.argv[1] == "list":\n    for n, x in enumerate(open(sys.argv[2]).read().split("\\n")):\n        print(n, 0, x, sep="\\t")\n    sys.exit()\n', 1))
    db = sqlite3.connect(halves / "datamine.sqlite")
    for region, r in build.REGIONS.items():
        db.execute("insert into sequence values (?, ?, 1, 50, 0)", (hashlib.sha256(part(its(2), region).encode()).digest(), r))
        db.execute("insert into summary values (?, 50, 12, 3, 90, 0, 0)", (r,))
    db.commit()
    db.close()
    listed = {n: (n, b, MAIN.get(n, name), seen, good or n in MAIN) for n, b, name, seen, good in NEXT}
    listed |= {700: (700, TRASH["MM902"], MAIN[700], "inat:700", True), 1010: (1010, its(4), "Coprinopsis quattuor", "inat:1010", True), 1011: (1011, its(900), "Cladosporium", "inat:2", False)}
    folder = tmp_path / "next"
    url = with_trash(folder, night(folder, "2026-12-23", list(listed.values())))
    names, page = folder / "mycomap-sequences.gz", json.loads((folder / "list.json").read_text())
    rows = gzip.decompress(names.read_bytes()).decode().rstrip("\n").split("\n")
    more = lambda n, r: ("record_read", "reads_in_consensus") if n == 0 else ("main" if "\tyes\tyes\t" in r else "", "30")
    names.write_bytes(gzip.compress("".join("\t".join((r, *more(n, r))) + "\n" for n, r in enumerate(rows)).encode()))
    next(f for f in page["latest"]["files"] if f["id"] == names.stem)["sha256"] = checksum(names)
    (folder / "list.json").write_text(json.dumps(page))
    return update_specimens.update(str(halves), str(halves.parent), url)


def dm(bases, region):
    return "DM" + hashlib.sha256(part(bases, region).encode()).hexdigest()[:12].upper()


def nobody(asked):
    return {}


def make(edition, run, folder=None):
    return run_reports.make(run, run_reports.Edition(edition), nobody, folder)


def test_a_run_counts_what_it_added_by_what_public_samples_and_other_specimens_have(edition):
    report = make(edition, entry())
    t = report["totals"]
    assert {k: t[k] for k in ("specimens", "variants", "variants_new", "variants_first_specimen", "variants_specimens_only", "variants_known", "specimens_with_new", "links", "links_new", "raw_variants")} == {
        "specimens": 5, "variants": 12, "variants_new": 8, "variants_first_specimen": 2, "variants_specimens_only": 2, "variants_known": 0, "specimens_with_new": 4, "links": 6, "links_new": 5, "raw_variants": None}
    assert t["by_region"]["ITS1"] == {"variants": 6, "variants_new": 4} and report["covers"] == "saved_sequences"
    assert report["genera_new"] == [{"genus": g, "variants_new": 2, "variants": n} for g, n in (("Amanita", 2), ("Mycena", 2), ("Psathyrella", 4))], "only validated ones, without a genus that adds nothing"
    assert {(f["name"], f["dm"], f["studies"], f["samples"]) for f in report["first_specimen"]} == {("Psathyrella duo", dm(its(2), r), 3, 12) for r in build.REGIONS}
    assert all(f["observations"] == ["inat:2"] and f["has_page"] for f in report["first_specimen"])


def test_a_copy_on_the_observation_of_a_specimen_of_the_run_is_no_other_specimen(edition):
    counts = lambda: [make(edition, entry())["totals"][k] for k in ("variants_new", "variants_specimens_only", "links_new")]
    records = f"{edition}/vouchers/voucher_sequences.parquet"

    def change(what):
        duckdb.execute(f"copy (select * replace ({what}) from '{records}') to '{records}.next' (format parquet)")
        os.replace(f"{records}.next", records)
    change("case when mm_id = 'MM1010' then 'mushroom_observer' else 'ont' end as method")
    assert counts() == [8, 2, 5], "of another specimen"
    change("case when mm_id = 'MM1010' then 'inat:4' else observation end as observation")
    assert counts() == [10, 0, 6]
    change("'ont' as method")
    assert counts() == [8, 2, 5], "an earlier run had it"


def test_the_second_sequence_of_a_validated_specimen_counts_for_its_genus(edition):
    records = f"{edition}/vouchers/voucher_sequences.parquet"
    report = lambda: make(edition, entry())
    before = report()

    def read(what):
        duckdb.execute(f"copy (select * replace (case when mm_id in ('MM2', 'MM5') then '{what}' else record_read end as record_read) from '{records}') to '{records}.next' (format parquet)")
        os.replace(f"{records}.next", records)
        return report()
    second, other = read("second"), read("other")
    assert (second["genera_new"], second["first_specimen"]) == (before["genera_new"], before["first_specimen"]) and before["first_specimen"]
    assert "Amanita" not in {g["genus"] for g in other["genera_new"]} and not other["first_specimen"], "a sequence that nobody validated has no say"


def test_a_genus_gets_all_that_is_near_its_specimens_validated_sequence(edition):
    records = f"{edition}/vouchers/voucher_sequences.parquet"

    def genus(flags="", bases="MM4"):
        """MM4 (or MM1011) becomes an unvalidated read of the specimen of MM1010, which has the bases of MM4."""
        duckdb.execute(f"""copy (select * replace (case when mm_id = 'MM1010' then 'mushroom_observer' else method end as method, case mm_id when '{bases}' then 'other' when 'MM1010' then 'main' else record_read end as record_read,
            case when mm_id = '{bases}' then 'inat:1010' else observation end as observation, case when mm_id = '{bases}' then '{flags}' else flags end as flags) from '{records}') to '{records}.{flags}{bases}' (format parquet)""")
        kept = f"{records}.kept"
        os.rename(records, kept)
        os.rename(f"{records}.{flags}{bases}", records)
        report = make(edition, entry())
        os.replace(kept, records)
        return {g["genus"]: (g["variants_new"], g["variants"]) for g in report["genera_new"]}
    assert genus()["Coprinopsis"] == (2, 2)
    assert "Coprinopsis" not in genus(flags="contaminant") and "Cladosporium" not in genus(bases="MM1011")
    assert genus(bases="MM1011").get("Coprinopsis", (0, 0))[1] <= 2, "another organism's DNA is not the genus's"


def test_other_dna_is_told_apart_from_what_most_likely_came_from_another_well(edition):
    report = make(edition, entry())
    assert [(f["mm"], f["group"], f["in_trash"], f["plate"], f["well"], f["specimen_name"]) for f in report["finds"]] == [
        ("MM1011", "found_with", False, 1, "A01", "Psathyrella duo"), ("MM902", "likely_carryover", True, 3, "H12", "Amanita quinque")], "one on the wrong specimen says nothing about it"
    found, carried = report["finds"]
    assert "came_from" not in found and carried["came_from"] == [{"plate": 3, "well": "D05", "name": "Mycena septem", "observation": "inat:700", "mm": "MM700"}]
    assert {v["dm"]: v["has_page"] for v in found["variants"]} == {dm(its(900), r): True for r in build.REGIONS} and all(v["percent_different"] > 10 for v in found["variants"])
    assert report["likely_carryover"] == {"finds": 1, "specimens": 1} and report["other_dna"]["found_with"] == {"finds": 1, "specimens": 1}
    assert report["plates"][2] == {"plate": 3, "found_with": 0, "in_many_wells": 0, "possible_stray": 0, "likely_carryover": 1} and len(report["plates"]) == 4


def test_the_same_dna_on_another_plate_and_place_is_a_possible_stray(edition):
    wells = [w if w["well"] != "D05" else {**w, "plate": 7} for w in entry()["wells"]]
    assert {f["mm"]: f["group"] for f in make(edition, entry(wells=wells))["finds"]}["MM902"] == "possible_stray"


def test_what_became_private_since_the_edition_is_left_out(edition):
    wells = [w for w in entry()["wells"] if w["well"] != "H12"] + [{"plate": 3, "well": "H12", "number": 1, "kind": "specimen"}]
    report = make(edition, entry(wells=wells))
    assert report["totals"]["specimens"] == 4 and "MM902" not in json.dumps(report) and "inat:5" not in json.dumps(report)


WELLS = [("W1", "1", "A01", "inat:2", [2, 1011]), ("W2", "3", "H12", "inat:5", [5]), ("W3", "4", "A01", "", [])]


@pytest.fixture
def cleaned(tmp_path):
    """What specimens/wells.py leaves of the wells: MM2's has a variant of its own, a fungus with both regions on a read, and one without. Well H12 has MM700's DNA."""
    d = tmp_path / "wells" / "9"
    d.mkdir(parents=True)
    con = duckdb.connect()
    (d / "wells.json").write_text(json.dumps({"wells": [dict(well=w, plate=p, position=at, observation=o, sequences=ids) for w, p, at, o, ids in WELLS]}))
    con.execute("create table finds (well varchar, region varchar, sequence varchar, reads bigint, belongs varchar, standing varchar, in_consensus bool, used bigint default 0, error_of varchar default '')")
    own = part(its(2), "ITS2")
    variant = own[:50] + ("A" if own[50] != "A" else "C") + own[51:]
    con.executemany("insert into finds (well, region, sequence, reads, belongs, standing, in_consensus) values (?, ?, ?, ?, ?, ?, ?)", [
        ("W1", "ITS2", own, 90, "own", "kept", True), ("W1", "ITS2", variant, 30, "own", "kept", False), ("W1", "ITS2", own[:-1], 5, "own", "error", False),
        ("W1", "ITS1", some(7001, 150), 20, "other", "kept", False), ("W1", "ITS2", some(7002, 160), 18, "other", "kept", False), ("W1", "ITS2", some(7003, 160), 9, "other", "kept", False),
        ("W1", "ITS1", part(its(900), "ITS1"), 40, "other", "kept", True), ("W1", "ITS2", part(its(900), "ITS2"), 41, "other", "kept", True),
        ("W2", "ITS2", part(its(5), "ITS2"), 80, "own", "kept", True), ("W2", "ITS2", part(TRASH["MM902"], "ITS2"), 12, "other", "kept", False), ("W3", "ITS2", some(7004, 160), 50, "other", "kept", False)])
    con.execute("create table links (well varchar, its1 varchar, its2 varchar, reads bigint)")
    con.executemany("insert into links values (?, ?, ?, ?)", [("W1", some(7001, 150), some(7002, 160), 17), ("W1", some(7001, 150), some(7003, 160), 1)])
    con.execute("create table wells (well varchar, its1_error double, its2_error double)")
    con.executemany("insert into wells values (?, ?, ?)", [("W1", 0.003, 0.004), ("W2", 0.002, None), ("W3", 0.03, 0.03)])
    for name in ("finds", "links", "wells"):
        con.execute(f"copy {name} to '{d}/{name}.parquet'")
    return str(d)


def test_all_reads_of_the_wells_add_variants_and_finds_that_no_saved_sequence_has(edition, cleaned):
    report = make(edition, entry(), cleaned)
    assert report["covers"] == "whole_wells" and (report["totals"]["raw_variants"], report["totals"]["raw_variants_new"]) == (1, 1), "likely errors are not counted"
    assert report["totals"]["variants"] == 12, "and what the reads add is kept apart"
    finds = [(f["mm"], f["well"], f["reads"], f["group"], len(f["variants"])) for f in report["finds"]]
    assert finds == [("MM1011", "A01", 41, "found_with", 2), (None, "A01", 20, "found_with", 2), (None, "A01", 9, "found_with", 1), ("MM902", "H12", 12, "likely_carryover", 2)], "an open well only, and each find once"
    assert [v["has_page"] for f in report["finds"] if f["mm"] is None for v in f["variants"]] == [False] * 3


def test_dna_that_leaked_from_the_same_place_on_another_plate_is_from_another_well(edition, cleaned):
    """Well A01 of plate 4 has the DNA 10 times as often. Nothing there is validated, so no MM number stands for it."""
    con, finds = duckdb.connect(), f"{cleaned}/finds.parquet"
    con.execute(f"create table f as from '{finds}'")
    con.execute("insert into f select * replace ('W3' as well, 200 as reads) from f where well = 'W1' and sequence = ?", [some(7001, 150)])
    con.execute(f"copy f to '{finds}'")
    kinds = lambda e: {f["reads"]: (f["group"], f.get("came_from")) for f in make(edition, e, cleaned)["finds"] if f["well"] == "A01" and f["mm"] is None and f["plate"] == 1}
    said = kinds(entry(wells=[*entry()["wells"], well(4, "A01", "inat:7", trashed=[903])]))
    assert said[20] == ("likely_carryover", [{"plate": 4, "well": "A01", "name": "Psathyrella candolleana", "observation": "inat:7", "mm": None}]), "both regions of the read go with the one that says so"
    assert said[9] == ("found_with", None), "what only this well has stays"
    assert kinds(entry())[20] == ("likely_carryover", []), "a well that is not open any more is not named"


def test_a_rebuilt_sequence_that_only_single_reads_come_near_counts(edition, cleaned):
    """Long ITS may have no read without an error. Runs that were read before this was known hold such a sequence as doubtful."""
    finds, long = f"{cleaned}/finds.parquet", some(7005, 160)
    con = duckdb.connect()
    con.execute(f"create table f as from '{finds}'")
    con.execute("insert into f values ('W2', 'ITS2', ?, 0, 'other', 'doubtful', false, 25, ?), ('W2', 'ITS2', ?, 1, 'other', 'few', false, 0, '')", [long, long[:-1], long[:-1]])
    con.execute(f"copy f to '{finds}'")
    seen = lambda: [f[4] for f in run_reports.raw_finds(cleaned, {5: ("3", "H12")}, {})[0] if f[3] == long]
    con.execute(f"copy f to '{finds}'")
    assert seen() == [25], "with the reads it was rebuilt from"
    con.execute(f"copy (select * replace (case when reads = 1 then 200 else reads end as reads) from f) to '{finds}'")
    assert seen() == [], "one that is far more common explains it"


def test_dna_in_a_well_whose_specimen_has_no_validated_sequence_is_not_called_anothers(edition, cleaned):
    unknown = [well(1, "A01", "inat:9999", trashed=[901]), well(3, "H12", "inat:5", 5)]
    report = make(edition, entry(wells=unknown), cleaned)
    assert [(f["well"], f["group"]) for f in report["finds"]] == [("H12", "found_with")]


def test_a_variant_of_noisy_reads_is_new_only_with_another_specimen_or_run(edition, cleaned):
    count = lambda e=edition: [make(e, entry(), cleaned)["totals"][k] for k in ("raw_variants", "raw_variants_new", "raw_variants_unconfirmed")]
    assert count() == [1, 1, 0]
    duckdb.execute(f"copy (select * replace (0.03 as its2_error) from '{cleaned}/wells.parquet') to '{cleaned}/noisy' (format parquet)")
    os.replace(f"{cleaned}/noisy", f"{cleaned}/wells.parquet")
    assert count() == [1, 0, 1], "it is shown, and not counted as new"
    finds = f"{cleaned}/finds.parquet"
    db = sqlite3.connect(f"{edition}/reads.sqlite")
    db.executescript(specimen_reads.SCHEMA)
    ((variant,),) = duckdb.execute(f"select sequence from '{finds}' where standing = 'kept' and belongs = 'own' and not in_consensus").fetchall()
    db.execute("insert into sequence values (?, ?, 1)", (hashlib.sha256(variant.encode()).digest(), build.REGIONS["ITS2"]))
    db.executemany("insert into run values (?, ?, '', 1)", [(1, "Run162"), (2, "Run163")])
    db.executemany("insert into well (number, run) values (?, ?)", [(1, 1), (2, 2)])
    db.execute("insert into find (region, number, well) values (?, 1, 1)", (build.REGIONS["ITS2"],))
    db.commit()
    assert count() == [1, 0, 1], "its own reads are no second run"
    db.execute("insert into find (region, number, well) values (?, 1, 2)", (build.REGIONS["ITS2"],))
    db.commit()
    db.close()
    assert count() == [1, 1, 0]
    os.remove(f"{edition}/reads.sqlite")
    alike = [well(1, "A01", "inat:4", 4), well(3, "H12", "inat:1010", 1010)]  # two specimens with one validated sequence
    theirs = part(its(4), "ITS2")
    variant = theirs[:50] + ("A" if theirs[50] != "A" else "C") + theirs[51:]
    for wells, expected in ((["W1"], [1, 0, 1]), (["W1", "W2"], [1, 1, 0])):
        duckdb.execute(f"copy (select unnest(?) as well, 'ITS2' as region, ? as sequence, 30 as reads, 'own' as belongs, 'kept' as standing, false as in_consensus, 30 as used, '' as error_of) to '{finds}' (format parquet)", [wells, variant])
        totals = make(edition, entry(wells=alike), cleaned)["totals"]
        assert [totals[k] for k in ("raw_variants", "raw_variants_new", "raw_variants_unconfirmed")] == expected


def test_whose_dna_the_reads_show_goes_by_the_validated_sequences_of_today(edition, cleaned):
    listed = make(edition, entry(), cleaned)
    finds = f"{cleaned}/finds.parquet"
    duckdb.execute(f"copy (select * replace (case belongs when 'own' then 'unsorted' else 'own' end as belongs) from '{finds}') to '{cleaned}/before' (format parquet)")
    os.replace(f"{cleaned}/before", finds)
    assert make(edition, entry(), cleaned) == listed, "not by what was validated when the reads were cleaned"

def test_an_old_run_that_was_read_before_it_had_an_id_is_matched_by_its_sequences_and_specimens(edition, cleaned):
    listed = make(edition, entry(), cleaned)
    with open(f"{cleaned}/wells.json", "w") as f:  # its places are numbers, and plate 3 was counted from H12
        json.dump({"wells": [dict(well=w, plate=p, position=at, observation=o, sequences=ids) for w, p, at, o, ids in [("W1", "1", "1", "", [2, 1011]), ("W2", "3", "1", "inat:5", []), ("W3", "4", "1", "inat:77", [])]]}, f)
    assert make(edition, entry(), cleaned) == listed


def test_the_daily_update_takes_in_the_cleaned_runs_once_each(tmp_path):
    for folder, name in (("Run152", "Run152"), ("9", "Run162"), ("Run162", "Run162"), (".cleaning-x", "Run1")):
        (tmp_path / folder).mkdir()
        (tmp_path / folder / "reads.json").write_text(json.dumps({"run": name}))
    assert specimen_reads.cleaned(str(tmp_path)) == [f"{tmp_path}/Run152", f"{tmp_path}/9"], "by its ID where MycoMap.org gave one"
    assert specimen_reads.cleaned(str(tmp_path / "none")) == []


def naming(tmp_path, monkeypatch, stop=None):
    """What closest_names asks its references for, each time. The one numbered `stop` never comes back, as when the job is stopped."""
    asked = []

    class References:
        def __init__(self, folder, near):
            pass

        def matches(self, sequences, region):
            asked.append(sorted(sequences.values()))
            if len(asked) == stop:
                raise KeyboardInterrupt
            return {}
    load = run_reports.importlib.util.module_from_spec

    def module(spec):
        made = load(spec)
        run = spec.loader.exec_module
        spec.loader.exec_module = lambda m: (run(m), setattr(m, "References", References))
        return made
    monkeypatch.setattr(run_reports.importlib.util, "module_from_spec", module)
    (tmp_path / "u.tsv.gz").write_text("one")
    return asked


def test_a_job_that_is_stopped_keeps_the_names_it_found(tmp_path, monkeypatch):
    monkeypatch.setattr(run_reports, "NAMED_AT_ONCE", 2)
    asked = naming(tmp_path, monkeypatch, stop=2)
    kept = tmp_path.with_name(tmp_path.name + ".sqlite")  # beside the references: a file in their folder with another date means new references
    wanted = {("ITS1", b) for b in ("AAAA", "CCCC", "GGGG", "TTTT", "TTTTA")}
    with pytest.raises(KeyboardInterrupt):
        run_reports.closest_names(str(tmp_path), sqlite3.connect(kept))(wanted)
    assert run_reports.closest_names(str(tmp_path), sqlite3.connect(kept))(wanted) == dict.fromkeys(wanted)
    assert asked == [["AAAA", "CCCC"], ["GGGG", "TTTT"], ["GGGG", "TTTT"], ["TTTTA"]]


def test_a_name_is_looked_for_once_until_the_references_change(tmp_path, monkeypatch):
    asked = naming(tmp_path, monkeypatch)
    db = sqlite3.connect(tmp_path.with_name(tmp_path.name + ".sqlite"))
    names = lambda *bases: run_reports.closest_names(str(tmp_path), db)({("ITS1", b) for b in bases})
    assert names("ACGT") == {("ITS1", "ACGT"): None} and set(names("ACGT", "TTTT")) == {("ITS1", "ACGT"), ("ITS1", "TTTT")}
    assert asked == [["ACGT"], ["TTTT"]]
    (tmp_path / "u.tsv.gz").write_text("another")
    names("ACGT")
    assert asked[2:] == [["ACGT"]]


def test_the_files_hold_the_report_as_text(edition):
    report = {**make(edition, entry()), "made": "2026-12-28T00:00:00Z"}
    report["finds"][0]["specimen_name"], report["run"]["name"] = "=1+1</script>", "Run<b>162"
    rows = list(csv.DictReader(io.StringIO(run_reports.table(report))))
    assert [(r["mm"], r["region"], r["kind"], r["came_from"]) for r in rows[1:3]] == [("MM1011", "ITS2", "found with", ""), ("MM902", "ITS1", "likely from another well of the same plate", "plate 3 D05 Mycena septem")]
    assert rows[0]["validated_name"] == "'=1+1</script>", "a spreadsheet does not run it"
    page = run_reports.page(report)
    assert page.count("</script>") == 2 and "<b>162" not in page
    assert json.loads(re.search(r'id="data">(.*?)</script>', page)[1]) == report


@pytest.mark.parametrize("plate, sources, said", [
    (3, [3], " of the same plate"), (3, [3, 3], " of the same plate"), (3, [4, 5], " of a different plate"),
    (3, [4, 3], " of the same plate or of a different plate"), (None, [3], ""), (3, [None], ""), (3, [], "")])
def test_what_likely_came_from_another_well_says_which_plate(plate, sources, said):
    find = {"group": "likely_carryover", "plate": plate, "came_from": [{"plate": p} for p in sources]}
    assert run_reports.kind_of(find) == "likely from another well" + said
    assert run_reports.kind_of({**find, "group": "possible_stray"}) == "possible stray"
    # The page says the same, in the browser.
    script = re.search(r"const KINDS = .*?\n};\n(?=const link)", open(f"{run_reports.HERE}/run_report.html").read(), re.S)[0]
    if node := shutil.which("node"):
        told = subprocess.run([node, "-e", f"{script}; console.log(kindOf({json.dumps(find)}))"], capture_output=True, text=True, check=True).stdout.strip()
        assert told == "Likely from another well" + said


def test_new_words_in_the_page_or_the_table_make_all_reports_again(edition, tmp_path, monkeypatch):
    lists(monkeypatch, ([entry()], "1"))
    run_reports.main(edition, str(tmp_path))
    lists(monkeypatch, None)
    run_reports.main(edition, str(tmp_path))
    before = written(tmp_path)[0]
    assert before[0] == 1, "nothing is new"
    db = sqlite3.connect(tmp_path / "reports.sqlite")
    # As an older program left them.
    db.execute("update report set finds = replace(finds, 'likely from another well of the same plate', 'likely carryover')")
    db.execute("update run set made_from = 'edition 1 '")
    db.commit()
    run_reports.main(edition, str(tmp_path))
    assert written(tmp_path)[0][0] == 2 and "likely from another well of the same plate" in db.execute("select finds from report").fetchone()[0]


def lists(monkeypatch, *pages):
    """MycoMap.org's list, one answer after another."""
    asked, left = [], list(pages)

    def ask(site, key, after):
        asked.append(after)
        answer = left.pop(0) if left else ([], after)
        return (answer, None) if isinstance(answer, str) else (None, "away") if answer is None else ({"runs": answer[0], "next": answer[1], "more": bool(left)}, None)
    monkeypatch.setattr(run_reports, "ask", ask)
    return asked


def written(folder):
    return sqlite3.connect(folder / "reports.sqlite").execute("select place, run, version, page is null, report from report order by place").fetchall()


def test_a_report_is_made_once_and_again_only_when_it_says_something_new(edition, tmp_path, monkeypatch, cleaned):
    reports = tmp_path / "reports"
    reports.mkdir()
    asked = lists(monkeypatch, ([entry()], "1"), ([{**entry(), "id": 10, "name": "Run163", "wells": [well(1, "A01", "inat:8", 8)]}], "2"))
    run_reports.main(edition, str(reports))
    assert asked == ["0", "1"] and [r[:4] for r in written(reports)] == [(1, 9, 1, 0), (2, 10, 1, 0)]
    first = json.loads(written(reports)[0][4])
    assert list(first)[:3] == ["format", "run", "made"]
    lists(monkeypatch, None)
    run_reports.main(edition, str(reports))
    lists(monkeypatch, "start over", ([entry()], "1"))
    run_reports.main(edition, str(reports))
    assert [r[0] for r in written(reports)] == [1, 2], "the list from its start again changes nothing"
    (reports / "wells").mkdir()
    os.rename(cleaned, reports / "wells/Run162")
    run_reports.main(edition, str(reports))
    assert [r[:2] for r in written(reports)] == [(2, 10), (3, 9)] and json.loads(written(reports)[1][4])["covers"] == "whole_wells"
    os.rename(reports / "wells/Run162", reports / "wells/9")
    lists(monkeypatch, ([{"id": 9, "removed": True, "version": 2, "changed_at": "x"}], "3"))
    run_reports.main(edition, str(reports))
    (_, run, version, no_page, report) = written(reports)[-1]
    assert (run, version, no_page) == (9, 2, 1) and "inat:" not in report and json.loads(report)["removed"]
    assert not (reports / "wells/9").exists(), "nothing of it is kept"


def test_a_run_whose_report_fails_does_not_stop_the_others(edition, tmp_path, monkeypatch):
    other = {**entry(), "id": 10, "name": "Run163"}
    lists(monkeypatch, ([entry(), other], "1"))
    run_reports.main(edition, str(tmp_path))
    good = run_reports.make
    monkeypatch.setattr(run_reports, "make", lambda e, *more: 1 / 0 if e["id"] == 9 else good(e, *more))
    lists(monkeypatch, ([entry(2), {**other, "version": 2, "wells": [well(1, "A01", "inat:8", 8)]}], "2"))
    with pytest.raises(SystemExit, match="runs 9$"):
        run_reports.main(edition, str(tmp_path))
    assert [(run, version, bool(no_page)) for _, run, version, no_page, _ in written(tmp_path)] == [(9, 2, True), (10, 2, False)], "the old report may show what is private now"
    monkeypatch.setattr(run_reports, "make", good)
    lists(monkeypatch, None)
    run_reports.main(edition, str(tmp_path))
    assert {(run, bool(no_page)) for _, run, _, no_page, _ in written(tmp_path)} == {(9, False), (10, False)}, "it is tried again"


def test_a_round_ends_after_a_while_and_new_and_changed_runs_come_first(edition, tmp_path, monkeypatch):
    runs = [{**entry(), "id": n, "name": f"Run{n}"} for n in (9, 10, 11)]
    lists(monkeypatch, (runs, "1"))
    run_reports.main(edition, str(tmp_path))
    db = sqlite3.connect(tmp_path / "reports.sqlite")
    db.execute("update run set made_from = 'older ' || substr(made_from, instr(made_from, ' ') + 1)")  # a newer edition than they were made from
    db.commit()
    made, good = [], run_reports.make
    monkeypatch.setattr(run_reports, "make", lambda e, *more: made.append(e["id"]) or good(e, *more))
    monkeypatch.setattr(run_reports, "ROUND", -1)
    lists(monkeypatch, None)
    run_reports.main(edition, str(tmp_path))
    assert made == [], "no time at all"
    clock = iter(range(0, 10_000, 400))
    monkeypatch.setattr(run_reports, "ROUND", 600)
    monkeypatch.setattr(run_reports.time, "monotonic", lambda: next(clock))
    lists(monkeypatch, ([{**runs[2], "version": 2}, {**runs[0], "id": 12, "name": "Run12"}], "2"))
    run_reports.main(edition, str(tmp_path))
    assert made == [11], "400 seconds a run"
    for _ in range(3):
        lists(monkeypatch, None)
        run_reports.main(edition, str(tmp_path))
    assert made == [11, 12, 9, 10]
    lists(monkeypatch, None)
    run_reports.main(edition, str(tmp_path))
    assert len(made) == 4, "nothing is left"


def test_a_held_run_gets_no_report_and_one_that_is_there_changes_only_with_the_run(edition, tmp_path, monkeypatch):
    runs = [{**entry(), "id": n, "name": f"Run{n}"} for n in (9, 10, 11)]
    lists(monkeypatch, (runs, "1"))
    run_reports.main(edition, str(tmp_path), hold=["9", "Run10"])
    assert [run for _, run, *_ in written(tmp_path)] == [11]
    lists(monkeypatch, None)
    run_reports.main(edition, str(tmp_path), hold=["9"])
    assert sorted(run for _, run, *_ in written(tmp_path)) == [10, 11]
    db = sqlite3.connect(tmp_path / "reports.sqlite")
    db.execute("update run set made_from = 'older ' || substr(made_from, instr(made_from, ' ') + 1) where id = 11")
    db.commit()
    made, good = [], run_reports.make
    monkeypatch.setattr(run_reports, "make", lambda e, *more: made.append(e["id"]) or good(e, *more))
    lists(monkeypatch, None)
    run_reports.main(edition, str(tmp_path), hold=["9", "10", "11"])
    assert made == [], "a newer edition alone doesn't make a held run's report again"
    private = entry(2, [{"plate": 1, "well": "A01", "number": 1, "kind": "specimen"}])
    lists(monkeypatch, ([{**runs[1], "version": 2}, {**private, "id": 11, "name": "Run11"}], "2"))
    run_reports.main(edition, str(tmp_path), hold=["9", "10", "11"])
    assert made == [10]
    assert {run: bool(json.loads(report).get("removed")) for _, run, *_, report in written(tmp_path)} == {10: False, 11: True}, "what became private leaves at once"
    lists(monkeypatch, None)
    run_reports.main(edition, str(tmp_path))
    assert made == [10, 9], "it is made once it is no longer held"


def test_a_run_with_nothing_public_left_is_taken_back(edition, tmp_path, monkeypatch):
    private = entry(2, [{"plate": 1, "well": "A01", "number": 1, "kind": "specimen"}])
    lists(monkeypatch, ([private], "1"))
    run_reports.main(edition, str(tmp_path))
    assert written(tmp_path) == [], "nobody was told of it"
    lists(monkeypatch, ([entry(3)], "2"))
    run_reports.main(edition, str(tmp_path))
    lists(monkeypatch, ([{**private, "version": 4}], "3"))
    run_reports.main(edition, str(tmp_path))
    ((_, run, version, no_page, report),) = written(tmp_path)
    assert (run, version, no_page) == (9, 4, 1) and json.loads(report)["removed"]


def test_a_run_waits_until_the_edition_has_its_sequences(edition, tmp_path, monkeypatch):
    late = entry(changed_at="2026-12-23T10:00:00Z", wells=[well(1, "A01", "inat:2", 2, *range(5000, 5010))])
    lists(monkeypatch, ([late], "1"))
    run_reports.main(edition, str(tmp_path))
    assert written(tmp_path) == []
    lists(monkeypatch, ([{**late, "changed_at": "2026-12-22T23:00:00Z"}], "2"))
    run_reports.main(edition, str(tmp_path))
    assert len(written(tmp_path)) == 1, "files of a later day have all that is public"
