"""MycoMap as a source of its own: its counts, the links between ITS1 and ITS2, and what its curators set aside.

data/trash-v4.tar.gz and -v5 are the same sequences, as `makeblastdb -parse_seqids` of BLAST+ writes them."""
import csv
import gzip
import hashlib
import json
import os
import re
import shutil
import sqlite3
import sys

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [os.path.dirname(HERE), HERE]
import blastdb  # noqa: E402
import from_genbank  # noqa: E402
import mycomap_source  # noqa: E402
import set_aside  # noqa: E402
import update_specimens  # noqa: E402
from layout import checksum  # noqa: E402
from test_specimens_update import FIRST, LSU, NEXT, S58, SSU_END, its, live, night  # noqa: E402, F401

_MIXED = its(404)
TRASH = {"MM901": its(4), "MM902": its(402), "MM903": its(403), "MM904": f"{_MIXED[:60]}RYN{_MIXED[63:200]}{'N' * 40}{_MIXED[240:]}K", "MM905": its(405)[:-1], "MM906": its(406), "MM6": its(6)}
FLAGS = {"MM901": "wrong,low", "MM902": "contaminant", "MM903": "contaminant,wrong", "MM905": "low"}


@pytest.fixture
def halves(live, tmp_path):  # noqa: F811
    """In place of its-search, a tool that cuts a whole ITS1 and a whole ITS2 out of what `its` makes."""
    tool = tmp_path / "tool"
    text = tool.read_text()
    whole = '        print(record, "cut", "ITS2", "closed", "closed", bases, sep="\\t")\n'
    assert whole in text
    tool.write_text(text.replace(whole, f"""        its1, _, its2 = bases.removeprefix("{SSU_END}").removesuffix("{LSU}").partition("{S58}")
        print(record, "cut", "ITS1", "closed", "closed", its1, sep="\\t")
        print(record, "cut", "ITS2", "closed", "closed", its2, sep="\\t")
"""))
    return live


def part(bases, region):
    return bases.removeprefix(SSU_END).removesuffix(LSU).partition(S58)[0 if region == "ITS1" else 2]


def dm(bases):
    return "DM" + hashlib.sha256(bases.encode()).hexdigest()[:12]


def with_trash(folder, url, version=5, only=None, listed=()):
    """Adds the Trash of the day to what `night` made."""
    columns = ["mm_id", "sequence_id", "name", "approved", "flags", "reads_in_consensus", "length", "observation", "observation_url", "run_name", "plate", "well", "updated_at"]
    names = [n for n in TRASH if only is None or n in only] + list(listed)
    rows = [[n, n[2:], "Amanita strayed", "yes", FLAGS.get(n, ""), "7", "500", "inat:5", "https://www.inaturalist.org/observations/5", "Run162", "03", "12", "2026-12-20"] for n in names]
    (folder / "trash-sequences.gz").write_bytes(gzip.compress("".join("\t".join(r) + "\n" for r in [columns, *rows]).encode()))
    shutil.copy(f"{HERE}/data/trash-v{version}.tar.gz", folder / "trash-blastdb.gz")
    page = json.loads((folder / "list.json").read_text())
    page["latest"]["files"] += [{"id": i, "url": f"file://{folder}/{i}.gz", "sha256": checksum(folder / f"{i}.gz")} for i in set_aside.FILES]
    (folder / "list.json").write_text(json.dumps(page))
    return url


def table(path):
    with gzip.open(path, "rt", newline="") as f:
        return list(csv.DictReader(f, delimiter="\t", quoting=csv.QUOTE_NONE))


def aside(edition):
    return {i: json.loads(f) for i, f in sqlite3.connect(f"{edition}/aside.sqlite").execute("select id, facts from record")}


@pytest.mark.parametrize("version", [4, 5])
def test_a_blast_database_is_read_with_its_unclear_letters(tmp_path, version):
    shutil.unpack_archive(f"{HERE}/data/trash-v{version}.tar.gz", tmp_path)
    assert dict(blastdb.read(f"{tmp_path}/trash/mycomap_trash")) == TRASH


def test_what_was_set_aside_gets_dm_numbers_and_says_how_it_belongs_to_the_specimen(live, tmp_path):  # noqa: F811
    made = update_specimens.update(str(live), str(live.parent), with_trash(tmp_path / "next", night(tmp_path / "next", "2026-12-23", NEXT)))
    records = aside(made)
    assert set(records) == set(TRASH) - {"MM6"}, "one that is a specimen's sequence today is not set aside"
    assert {i: r["relation"] for i, r in records.items()} == {"MM901": "was filed under", "MM902": "found with", "MM903": "was filed under", "MM904": "filed under", "MM905": "filed under", "MM906": "filed under"}
    assert (records["MM901"]["reasons"], records["MM904"]["reasons"]) == (["wrong specimen", "few reads"], [])
    assert "name" not in records["MM901"] and "name" not in records["MM903"], "DNA on the wrong specimen never carries that specimen's name"
    assert records["MM902"]["name"] == "Amanita strayed"
    assert (records["MM901"]["run"], records["MM901"]["plate"], records["MM901"]["well"], records["MM901"]["reads"]) == ("Run162", "03", "12", 7)

    rows = {r["mm_id"]: r for r in table(f"{made}/downloads/mycomap-set-aside.tsv.gz")}
    assert rows["MM902"]["ITS2"] == dm(TRASH["MM902"]) and rows["MM904"]["set_aside_because"] == "no reason given"
    held = sqlite3.connect(f"{made}/specimens.sqlite")
    assert not held.execute("select 1 from record where id like 'MM90_'").fetchall(), "none of it is among the specimens"
    assert not any(re.search(r"MM90\d", str(r)) for name in mycomap_source.MADE for r in table(f"{made}/{name}")), "nor in the lists of sequences and links"
    counts = json.load(open(f"{made}/pages/mycomap.json"))
    assert (counts["set_aside"], counts["sequences"]) == (6, len(NEXT) - 1)
    assert set(set_aside.MADE) < set(json.load(open(f"{made}/manifest.json"))["files"])


def test_a_trash_that_is_missing_damaged_or_shrunk_keeps_yesterdays_and_the_specimens_go_on(live, tmp_path, capsys):  # noqa: F811
    first = update_specimens.update(str(live), str(live.parent), with_trash(tmp_path / "a", night(tmp_path / "a", "2026-12-23", NEXT)))
    was, edition = checksum(f"{first}/aside.sqlite"), first
    for day, more in ((24, None), (25, {"only": ["MM901", "MM902"]}), (26, {"listed": ["MM907"]})):
        folder = tmp_path / str(day)
        url = night(folder, f"2026-12-{day}", NEXT)
        edition = update_specimens.update(edition, str(live.parent), with_trash(folder, url, **more) if more else url)
        assert edition.endswith(f"2026-12-{day}-specimens") and checksum(f"{edition}/aside.sqlite") == was, day
        assert json.load(open(f"{edition}/pages/mycomap.json"))["set_aside"] == 6
    said = capsys.readouterr().err
    assert "down from 6" in said and "gives the bases of" in said


def test_an_edition_without_the_trash_is_made_too(live, tmp_path):  # noqa: F811
    made = update_specimens.update(str(live), str(live.parent), night(tmp_path / "next", "2026-12-23", NEXT))
    assert not os.path.exists(f"{made}/aside.sqlite") and "set_aside" not in json.load(open(f"{made}/pages/mycomap.json"))


def test_mycomap_is_counted_apart_and_only_validated_specimens_link(halves, tmp_path):  # noqa: F811
    # MM301 is a second sequence of MM2's specimen, MM302 has MM4's ITS1 with another ITS2, MM303 is not validated, and MM304 is on the wrong specimen.
    more = [(301, its(2), "Psathyrella candolleana", "inat:2", True), (302, SSU_END + part(its(4), "ITS1") + S58 + part(its(302), "ITS2") + LSU, "Psathyrella candolleana", "inat:302", True),
            (303, its(303), "Psathyrella candolleana", "inat:303", False), (304, its(304), "Psathyrella candolleana", "inat:304", True)]
    folder = tmp_path / "next"
    url = night(folder, "2026-12-23", NEXT + more)
    names = folder / "mycomap-sequences.gz"
    text = gzip.decompress(names.read_bytes()).decode().replace("\tyes\tyes\t\t\t\tinat:304\t", "\tyes\tyes\tlow,wrong\t\t\tinat:304\t")
    assert "low,wrong" in text
    names.write_bytes(gzip.compress(text.encode()))
    page = json.loads((folder / "list.json").read_text())
    next(f for f in page["latest"]["files"] if f["id"] == "mycomap-sequences")["sha256"] = checksum(names)
    (folder / "list.json").write_text(json.dumps(page))
    made = update_specimens.update(str(halves), str(halves.parent), url)
    counts = json.load(open(f"{made}/pages/mycomap.json"))
    sequences = {r["mm_id"]: r for r in table(f"{made}/downloads/mycomap-sequences.tsv.gz")}
    links = {(r["ITS1"], r["ITS2"]): r for r in table(f"{made}/downloads/mycomap-its1-its2.tsv.gz")}

    good = {x[3] for x in NEXT + more if x[4] and x[0] not in (3, 304)}
    assert counts["sequences"] == len(sequences) == len(NEXT + more) - 1, "MM3 is left out"
    assert (counts["specimens"], counts["validated_specimens"]) == (len(sequences) - 1, len(good))
    assert "AB1" not in sequences, "GenBank's types are not MycoMap's"
    one = sequences["MM2"]
    assert (one["mycomap_url"], one["specimen_url"], one["validated"], one["ITS1_whole"]) == ("https://mycomap.org/sequences/2", "https://www.inaturalist.org/observations/2", "yes", "yes")
    assert (one["ITS1"], one["ITS2"]) == (dm(part(its(2), "ITS1")), dm(part(its(2), "ITS2")))
    assert sequences["MM304"]["flags"] == "low,wrong"
    assert (links[one["ITS1"], one["ITS2"]]["specimens"], links[one["ITS1"], one["ITS2"]]["mm_ids"]) == ("1", "MM2 MM301"), "two sequences of one specimen are one find"
    assert (counts["links"]["pairs"], counts["links"]["specimens"]) == (len(links), len(good)) == (len(good), len(good))
    four = links[sequences["MM4"]["ITS1"], sequences["MM4"]["ITS2"]]
    assert (four["specimens"], four["specimens_with_ITS1"], four["specimens_with_ITS2"]) == ("1", "2", "1"), "how strong it is, both ways"
    linked = {i for r in links.values() for i in r["mm_ids"].split()}
    assert not linked & {"MM1", "MM303", "MM304"}, "what is not validated, or is on the wrong specimen, links nothing"


def test_the_next_day_only_new_sequences_are_looked_up_among_the_samples_and_all_if_those_changed(live, tmp_path, monkeypatch):  # noqa: F811
    first = update_specimens.update(str(live), str(live.parent), night(tmp_path / "a", "2026-12-23", FIRST))
    looked = []

    class Counting:
        def __init__(self, con):
            self.con = con

        def execute(self, query, *rest):
            if "limit 1" in query:
                looked.append(rest)
            return self.con.execute(query, *rest)
    main = mycomap_source.main
    monkeypatch.setattr(mycomap_source, "main", lambda con, edition, work, samples, own, old=None: main(con, edition, work, Counting(samples), own, old))
    second = update_specimens.update(first, str(live.parent), night(tmp_path / "b", "2026-12-24", NEXT))
    assert len(looked) == 1, "only what came with MM201"
    has = {name: json.load(open(f"{name}/pages/mycomap.json"))["regions"]["ITS2"] for name in (first, second)}
    assert [x["sequences"] - x["nowhere_else"] for x in has.values()] == [1, 2]

    db = f"{second}/datamine.sqlite"
    shutil.copy(db, f"{db}.new")
    os.rename(f"{db}.new", db)  # other samples
    looked.clear()
    assert not mycomap_source.same_samples(first, second)
    update_specimens.update(second, str(live.parent), night(tmp_path / "c", "2026-12-25", NEXT[1:]))
    assert len(looked) == 0, "the edition after it holds the same samples as it"


def test_what_genbank_has_is_not_found_nowhere_else(live, tmp_path):  # noqa: F811
    before = update_specimens.update(str(live), str(live.parent), night(tmp_path / "a", "2026-12-23", NEXT))
    ours = sqlite3.connect(f"{before}/specimens.sqlite").execute("select id, region from in_samples where region = 2 and not found order by id").fetchall()
    db = from_genbank.database(f"{before}/genbank.sqlite")
    db.execute("insert into sequence values (?, ?, 0, 0)", ours[0])
    db.execute("insert into sequence values (?, ?, 1, 2)", ours[1])
    db.commit()
    db.close()
    after = update_specimens.update(before, str(live.parent), night(tmp_path / "b", "2026-12-24", NEXT))
    was, now = (json.load(open(f"{name}/pages/mycomap.json")) for name in (before, after))
    assert was["regions"]["ITS2"]["nowhere_else"] - now["regions"]["ITS2"]["nowhere_else"] == 1, "one that stops inside the region there doesn't count"
    assert "all_of_genbank" not in was and now["all_of_genbank"]
