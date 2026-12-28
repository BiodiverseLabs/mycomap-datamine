import gzip
import json
import os
import sqlite3
import sys

import duckdb
import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, os.path.join(HERE, "../../../genbank"))
import fetch  # noqa: E402
import from_genbank as genbank  # noqa: E402

# In place of its-search. `cut` takes "ITS1/ITS2+28S_D1/28S_D2" as a sequence, where ~ at an end of a piece means that the record stops inside it.
TOOL = """#!{python}
import sys
rows = [line.rstrip("\\n").split("\\t") for line in sys.stdin]
if sys.argv[1] == "cut":
    windows = "windows" in sys.argv[2]
    for record, bases in rows:
        bases = (bases + "+").split("+")[windows]
        if "/" not in bases:
            print(record, "unplaced", "", "", "", "", sep="\\t")
            continue
        for region, piece in zip(("28S_D1", "28S_D2") if windows else ("ITS1", "ITS2"), bases.split("/")):
            if piece:
                left, right = ("open" if piece[i] == "~" else "closed" for i in (0, -1))
                print(record, "placed", region, left, right, piece.strip("~"), sep="\\t")
else:
    order = {{x: n for n, x in enumerate(sorted({{(r[1], r[2]) for r in rows}}))}}
    open(sys.argv[2], "w").write(repr(order))
    for key, *x in rows:
        print(key, order[tuple(x)], sep="\\t")
"""


@pytest.mark.parametrize("said, seen", [
    ("iNat130176619", "inat:130176619"), ("CA FUNDIS iNaturalist # 219151435", "inat:219151435"), ("https://www.inaturalist.org/observations/98765432", "inat:98765432"),
    ("HUH iNat#184918039 v1", "inat:184918039"), ("MO123456", "mo:123456"), ("Mushroom Observer 54321", "mo:54321"), ("CORMO12345", None), ("MOR 12345", None), ("DAVFP:28197", None), ("MO1", None)])
def test_only_a_named_site_makes_an_observation(said, seen):
    assert genbank.observation({"specimen_voucher": [said]}) == seen


def test_what_a_record_is_of():
    assert genbank.kind("uncultured fungus", "Eukaryota; Fungi", {}) == "environmental"
    assert genbank.kind("Russula sp.", "Fungi; environmental samples", {"specimen_voucher": ["x"]}) == "environmental"
    assert genbank.kind("Russula sp.", "", {"specimen_voucher": ["x"], "strain": ["y"]}) == "specimen"
    assert genbank.kind("Fusarium sp.", "", {"strain": ["y"]}) == "culture"
    assert genbank.kind("Fusarium sp.", "", {"isolate": ["y"]}) == "unsaid"


def test_records_of_one_specimen_are_one_find():
    of = lambda **r: genbank.one_of({"id": "AA1", "kind": "specimen", "name": "Russula one"} | r)
    assert of(voucher="CBS H-5682") == of(voucher="CBS H 5682", id="AA2") != of(voucher="CBS H-5682", name="Amanita one")
    assert of(kind="culture", culture="CBS:591.71") == of(kind="culture", strain="CBS 591.71") != of(kind="culture", strain="CBS 5917.1")
    assert of(voucher="Lücking s.n.") == "AA1" and of(kind="unsaid", isolate="12") == "AA1" and of(kind="environmental", strain="12") == "AA1", "nothing says which one it is"
    assert of(voucher="X1", specimen="inat:1") == "inat:1"


def test_types_are_specimens_and_reference_strains_are_not_types():
    facts = lambda said, organism="Russula one": genbank.facts("AA1", organism, "Fungi", "", None, None, json.dumps(said), None)[0]
    assert genbank.names_specimen(facts({"strain": ["CBS 1"], "type_material": ["culture from holotype of Russula one"]})) == (True, True)
    assert genbank.names_specimen(facts({"strain": ["CBS 1"], "type_material": ["reference material of Russula one"]})) == (False, False)
    assert genbank.names_specimen(facts({"specimen_voucher": ["X"]})) == (True, False)
    assert genbank.names_specimen(facts({"specimen_voucher": ["X"], "type_material": ["holotype"]}, "uncultured fungus")) == (False, False)


def record(accession, name, bases, title="", **source):
    row = dict.fromkeys(fetch.COLUMNS) | {"accession": accession, "version": f"{accession}.1", "organism": name, "lineage": "Fungi", "title": title, "sequence": bases,
                                          "source": json.dumps({k: [v] for k, v in source.items()})}
    return tuple(row.values())


@pytest.fixture
def made(tmp_path, monkeypatch):
    tool = tmp_path / "tool"
    tool.write_text(TOOL.format(python=sys.executable))
    tool.chmod(0o755)
    monkeypatch.setattr(genbank.prepare_vouchers, "TOOL", str(tool))
    a, b, c, d, e = "ACGT" * 15, "GGCC" * 15, "TTAA" * 15, "CCAA" * 15, "GTTC" * 45
    db = sqlite3.connect(tmp_path / "records.sqlite")
    db.executescript(fetch.TABLES)
    db.executemany(f"insert into record values ({', '.join('?' * len(fetch.COLUMNS))})", [
        record("AA1", "Russula one", f"{a}/{b}", specimen_voucher="X1"),                    # MM1's own accession
        record("AA2", "Russula two", f"{a}/{c}", isolate="iNat 22222222", lat_lon="40.12345 N 86.1 W"),
        record("AA3", "Quercus alba", f"~{a}/{c}", specimen_voucher="MO 123456"),           # of the herbarium in Missouri
        record("AA4", "Amanita four", f"{d}R/{b}", specimen_voucher="MO 123456"),
        record("AA5", "uncultured fungus", f"~ACG/{b}~", title="UNVERIFIED: uncultured fungus"),
        record("AA6", "Russula six", f"ACGT+{e}/")])
    others = sqlite3.connect(tmp_path / "genes.sqlite")
    others.executescript(fetch.TABLES)
    others.executemany(f"insert into record values ({', '.join('?' * len(fetch.COLUMNS))})", [
        record("AA6", "Russula six", f"+{e}/"),                                             # it mentions ITS now, and the other copy has it too
        record("BB1", "Russula six", f"+{e}/~{'GA' * 25}", specimen_voucher="iNat 22222222"),
        record("BB2", "uncultured fungus", f"+~{e}/{'GA' * 201}~"),                        # runs on past an end that wasn't recognised
        record("BB3", "uncultured fungus", f"+{'CT' * 24}~/"),                              # too short to say anything
        record("BB4", "Boletus", f"{a}/{b}+")])                                             # ITS that its title doesn't mention
    others.commit()
    db.execute("insert into said values ('full_on', '2026-12-27')")
    db.commit()
    vouchers = tmp_path / "vouchers"
    vouchers.mkdir()
    duckdb.sql(f"""copy (select *, 'verified' as validation, 'yes' as on_validated_record from (values ('MM1', 'AA1.1', 'inat:11111111', '', 'Russula', 'Russula renamed', true),
        ('MM2', '', 'inat:22222222', '', 'Russula', 'Russula two', true), ('MM3', '', 'mo:123456', '', 'Amanita', 'Amanita wrong', false)) t(mm_id, genbank_accession, observation, record_number, genus, name, pilot_core)) to '{vouchers}/voucher_sequences.parquet'""")
    (vouchers / "linked_observations.csv").write_text("inat,mo,from_inat\n99,98,true\n")
    (tmp_path / "pages").mkdir()
    (tmp_path / "pages/synonymy.json").write_text(json.dumps({"as_of": "", "names": {"russula one": ["Russula older list"], "amanita four": ["Amanita iv", "Amanita 4"]}}))
    sets = tmp_path / "sets"
    sets.mkdir()
    listed = {n: {"accession": n, "organism": "soil metagenome", "lineage": "", "title": "TLS", "created": None, "updated": None, "source": {}, "paper": None, "project": "PRJ1", "sequences": 2}
              for n in ("KAAA00000000", "KAAB00000000", "KAAC00000000")}
    (sets / "sets.json").write_text(json.dumps(listed))
    for n, second in ("KAAA", b), ("KAAB", c):                                              # the third has not come yet
        with gzip.open(sets / f"{n}00000000.tsv.gz", "wt") as f:
            f.write(f"{n}01000001\t/{b}\n{n}01000002\t/{second}~\n")
    listed = tmp_path / "listed"
    listed.mkdir()
    duckdb.sql(f"copy (select 'ITS1' as region, substr(sha256('{a}'), 1, 32)::uuid as key, 3 as samples) to '{listed}/00.parquet'")
    out = tmp_path / "out"
    for asked in (["records", tmp_path / "records.sqlite", vouchers], ["sets", sets]):
        monkeypatch.setattr(sys, "argv", [str(x) for x in ("from_genbank.py", *asked, out, "--listed", listed, "--memory", "1GB")])
        genbank.main()
    return out


def test_records_are_counted_once_and_joined_with_mycomap(made):
    db = sqlite3.connect(made / "genbank.sqlite")
    facts = {r["id"]: r for r in (json.loads(f) for f, in db.execute("select facts from record"))}
    assert {k: v.get("specimen") for k, v in facts.items()} == {"AA1": "inat:11111111", "AA2": "inat:22222222", "AA3": None, "AA4": "mo:123456", "AA5": None, "AA6": None}
    assert "observation" not in facts["AA3"] and facts["AA5"]["flags"] == "unverified" and "40.12" not in json.dumps(facts)
    about = json.loads(db.execute("select facts from about").fetchone()[0])
    assert (about["records"], about["placed"], about["with_both"], about["links"], about["links_without_mixed_letters"]) == (6, 5, 3, 3, 2)
    assert about["also_on_mycomap"] == {"records": 3, "specimens": 3, "by": {"accession": 1, "observation": 2}}
    # The bases of AA3 stop inside ITS1, but AA1 has the same ones whole.
    assert about["sequences"] == {"ITS1": 2, "ITS2": 2} and about["partial"] == {} and about["not_in_samples"] == {"ITS1": 1, "ITS2": 2}
    whole = "select distinct record, region, id from link join sequence using (region, number) where open_ends = 0"
    assert len(db.execute(f"select distinct a.id, b.id from ({whole}) a join ({whole}) b using (record) where a.region = 1 and b.region = 2").fetchall()) == 3
    linked = db.execute("select region, number, count(*) from link where region <= 2 group by 1, 2 order by 3 desc").fetchall()
    assert sum(n for *_, n in linked) == 9, "a piece of three bases says nothing"
    assert "genes" not in about, "without the other copy nothing is said of 18S and 28S"


@pytest.fixture
def with_genes(made, tmp_path, monkeypatch):
    """The same with the records of 18S and 28S that don't mention ITS, and a set of 28S."""
    sets, out = tmp_path / "sets", tmp_path / "both"
    listed = json.loads((sets / "sets.json").read_text())
    listed["KBBB00000000"] = listed["KAAA00000000"] | {"accession": "KBBB00000000", "of": "genes", "project": "PRJ2", "sequences": 1}
    (sets / "sets.json").write_text(json.dumps(listed))
    with gzip.open(sets / "KBBB00000000.tsv.gz", "wt") as f:
        f.write(f"KBBB01000001\t+{'GTTC' * 45}/\n")
    for asked in (["records", tmp_path / "records.sqlite", tmp_path / "vouchers"], ["sets", sets]):
        more = ["--genes", tmp_path / "genes.sqlite"] if asked[0] == "records" else []
        monkeypatch.setattr(sys, "argv", [str(x) for x in ("from_genbank.py", *asked, out, *more, "--memory", "1GB")])
        genbank.main()
    return out


def test_18s_and_28s_are_counted_apart_from_its(made, with_genes):
    db = sqlite3.connect(with_genes / "genbank.sqlite")
    about, before = (genbank.counts_in(f"{x}/genbank.sqlite") for x in (with_genes, made))
    assert (about["records"], about["kinds"], about["links"]) == (before["records"], before["kinds"], before["links"]), "the counts of ITS records stay"
    assert about["genes"]["records"] == 4 and about["genes"]["kinds"] == {"specimen": 1, "environmental": 2, "unsaid": 1}
    assert about["genes"]["placed"] == {"18S": 0, "28S": 3} and about["genes"]["sequences"] == {"28S_D1": 1} and about["genes"]["partial"] == {"28S_D2": 1}
    assert about["also_on_mycomap"] == before["also_on_mycomap"]
    # AA6 is in both copies and counts once. BB2 stops inside D1 with the same bases, and what runs on past the end of D2 is left out, as is what is too short.
    held = {(sid[:6], o): (n, e) for sid, o, n, e in db.execute("select lower(hex(id)), open_ends, records, environmental from held join sequence using (region, number) where region = 9")}
    assert sorted(held.values()) == [(0, 1), (2, 0)]
    assert [i for i, in db.execute("select id from record join link on record = record.number where region = 10")] == ["BB1"]
    assert json.loads(db.execute("select facts from record where id = 'BB1'").fetchone()[0])["specimen"] == "inat:22222222"
    listed = {r["accession"]: r for r in rows(with_genes / "genbank-records.tsv.gz")}
    assert len(listed) == 10 and listed["BB1"]["28S_D2_whole"] == "no" and listed["AA6"]["28S_D1"] == listed["BB1"]["28S_D1"] != "" == listed["BB3"]["28S_D1"]


def test_its_in_a_record_that_does_not_mention_it_is_found(with_genes):
    listed = {r["accession"]: r for r in rows(with_genes / "genbank-records.tsv.gz")}
    assert (listed["BB4"]["ITS1"], listed["BB4"]["ITS2"]) == (listed["AA1"]["ITS1"], listed["AA1"]["ITS2"]) and listed["BB4"]["ITS1"]


def test_sets_of_28s_are_counted_apart(made, with_genes):
    about, before = (genbank.counts_in(f"{x}/genbank-sets.sqlite") for x in (with_genes, made))
    assert about.pop("genes") == {"sets": 1, "projects": 1, "listed": 1, "placed": {"18S": 0, "28S": 1}, "sequences": {"28S_D1": 1}, "partial": {}}
    assert about == {k: v for k, v in before.items() if "in_samples" not in k}
    assert (with_genes / "genbank-sets.28S_D1.seg").exists() and not (with_genes / "genbank-sets.28S_D2.seg").exists()


def test_a_set_is_one_record(made):
    db = sqlite3.connect(made / "genbank-sets.sqlite")
    about = json.loads(db.execute("select facts from about").fetchone()[0])
    assert (about["sets"], about["projects"], about["listed"], about["placed"]) == (2, 1, 4, 4)
    assert db.execute("select count(*) from record").fetchone() == (2,) and db.execute("select count(*) from link").fetchone() == (4,)


def rows(path):
    with gzip.open(path, "rt") as f:
        head, *rest = (line.rstrip("\n").split("\t") for line in f)
    return [dict(zip(head, x)) for x in rest]


def test_links_count_each_record_once_and_environmental_ones_apart(made):
    db = sqlite3.connect(made / "genbank.sqlite")
    assert [i for i, in db.execute("select id from record order by number")] == ["AA1", "AA3", "AA4", "AA2", "AA6", "AA5"], "specimens, then what doesn't say, then environmental ones"
    assert sorted(db.execute("select records, environmental, on_mycomap from pair")) == [(1, 0, 1)] * 3
    by_id = {sid[:12]: n for sid, *n in db.execute("select lower(hex(id)), records, environmental, records_with_both, environmental_with_both from held join sequence using (region, number)")}
    assert sorted(db.execute("select finds, specimens, types from pair")) == [(1, 1, 0)] * 3, "AA2 names an observation instead of a voucher"
    pairs, listed = rows(made / "genbank-its1-its2.tsv.gz"), {r["accession"]: r for r in rows(made / "genbank-records.tsv.gz")}
    assert {(p["accessions"], p["records"], p["records_with_ITS1"], p["records_with_ITS2"]) for p in pairs} == {("AA1", "1", "2", "2"), ("AA2", "1", "2", "1"), ("AA4", "1", "1", "2")}
    # AA3 stops inside its ITS1, so its whole ITS2 is linked to nothing. It still counts as a record with it.
    assert by_id[listed["AA3"]["ITS2"][2:]] == [2, 0, 1, 0] and (listed["AA3"]["ITS1_whole"], listed["AA3"]["ITS2_whole"]) == ("no", "yes")
    # A specimen's own name on MycoMap comes before the list of earlier names, but only if it is a confirmed one.
    assert {k: v["current_name_on_mycomap"] for k, v in listed.items() if v["current_name_on_mycomap"]} == {"AA1": "Russula renamed", "AA4": "Amanita iv or Amanita 4"}
    assert json.loads(db.execute("select facts from record where id = 'AA4'").fetchone()[0])["mycomap"] == "MM3"
    assert db.execute("select name.name, records, environmental, count(*) from name join named on named.name = name.number group by 1 order by 1").fetchone() == ("amanita four", 1, 0, 1)
    assert (listed["AA2"]["mycomap_specimen"], listed["AA6"]["ITS1"], listed["AA5"]["kind"]) == ("inat:22222222", "", "environmental")


def test_an_edition_gets_it_without_changing_the_old_one(made, tmp_path):
    old = tmp_path / "old"
    (old / "pages").mkdir(parents=True)
    (old / "genbank.sqlite").write_text("before")
    (old / "manifest.json").write_text(json.dumps({"edition": "old", "counts": {"x": 1}, "checks": [], "specimens": "2026-12-27", "files": {}}))
    genbank.add(str(made), str(old), str(tmp_path / "new"))
    manifest = json.loads((tmp_path / "new/manifest.json").read_text())
    assert (old / "genbank.sqlite").read_text() == "before" and manifest["edition"] == "new" and manifest["specimens"] == "2026-12-27"
    assert {*genbank.FILES, "pages/genbank.json", *(f"downloads/{n}" for n in genbank.LISTS)} <= manifest["files"].keys()
    page = json.loads((tmp_path / "new/pages/genbank.json").read_text())
    assert (page["records"]["records"], page["sets"]["sets"]) == (6, 2)
    with pytest.raises(SystemExit):
        genbank.add(str(made), str(old), str(tmp_path / "new"))


def test_genbanks_doubt_about_a_name_is_kept():
    def flags(title):
        return genbank.facts("MF1", "uncultured Lamiales", "Eukaryota", title, None, None, "{}", None)[0].get("flags")
    assert [flags(t) for t in ("UNVERIFIED_ORG: x", "UNVERIFIED: x", "x")] == ["organism unverified", "unverified", None]
