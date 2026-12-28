import gzip
import json
import os
import sqlite3
import sys

import duckdb
import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [os.path.dirname(HERE), HERE]
import from_genbank  # noqa: E402
import genbank_release  # noqa: E402
from layout import checksum  # noqa: E402
from test_edition import live  # noqa: E402, F401


def files(folder, date, records=100, listed=100, genes=None):
    folder.mkdir()
    for name in from_genbank.FILES:
        if name.endswith(".seg"):
            (folder / name).write_bytes(date.encode())
    for stem, about in ("genbank", {"records": records, "as_of": date} | ({"genes": {"records": genes}} if genes else {})), ("genbank-sets", {"listed": listed}):
        db = sqlite3.connect(folder / f"{stem}.sqlite")
        db.execute("create table about (facts text)")
        db.execute("insert into about values (?)", [json.dumps(about)])
        db.commit()
        db.close()
    if genes:
        (folder / "genbank.28S_D1.seg").write_bytes(date.encode())
    for name in from_genbank.LISTS:
        (folder / name).write_bytes(gzip.compress(date.encode()))
    return folder


def releases(folder, *dated):
    page = [{"tag_name": "catalog-2099-01-05", "draft": False, "assets": []}]
    for date, source in dated:
        there = {n: p for n, p in (genbank_release.PACKED | genbank_release.WINDOWS).items() if (source / n).exists()}
        for name, packed in there.items():
            (source / packed).write_bytes(gzip.compress((source / name).read_bytes()))
        page.append({"tag_name": f"genbank-{date}", "draft": False, "assets": [
            {"name": n, "browser_download_url": f"file://{source}/{n}", "digest": f"sha256:{checksum(source / n)}"} for n in (*there.values(), *from_genbank.LISTS)]})
    (folder / "releases.json").write_text(json.dumps(page))
    return f"file://{folder}/releases.json"


@pytest.fixture
def with_genbank(live, tmp_path):  # noqa: F811
    target = live.parent / "with-genbank"
    from_genbank.add(str(files(tmp_path / "gb1", "2027-01-06")), str(live), str(target))
    return target


def test_a_newer_release_becomes_a_new_edition_and_the_old_one_stays_as_it_was(with_genbank, tmp_path):
    first, second = tmp_path / "gb1", files(tmp_path / "gb2", "2027-01-13", records=120)
    url = releases(tmp_path, ("2027-01-06", first), ("2027-01-13", second))
    made = genbank_release.update(str(with_genbank), str(with_genbank.parent), url)
    assert os.path.basename(made) == "2027-01-13-genbank"
    assert json.load(open(f"{made}/pages/genbank.json"))["records"] == {"records": 120, "as_of": "2027-01-13"}
    assert open(f"{made}/genbank.ITS1.seg").read() == "2027-01-13" and (with_genbank / "genbank.ITS1.seg").read_text() == "2027-01-06"
    listed = json.load(open(f"{made}/manifest.json"))["files"]
    assert listed["genbank.sqlite"]["sha256"] == checksum(f"{made}/genbank.sqlite")
    assert genbank_release.update(made, str(with_genbank.parent), url) is None, "the same files are not used twice"
    assert not [n for n in os.listdir(with_genbank.parent) if n.startswith(".")]


@pytest.mark.parametrize("fewer", [{"records": 90}, {"listed": 90}])
def test_a_release_that_lost_much_is_not_used(with_genbank, tmp_path, fewer):
    url = releases(tmp_path, ("2027-01-13", files(tmp_path / "gb2", "2027-01-13", **fewer)))
    with pytest.raises(SystemExit, match="down from 100"):
        genbank_release.update(str(with_genbank), str(with_genbank.parent), url)


def test_18s_and_28s_come_with_a_release_that_has_them_and_are_not_lost_again(with_genbank, tmp_path):
    genes = ("2027-01-13", files(tmp_path / "gb2", "2027-01-13", genes=50))
    made = genbank_release.update(str(with_genbank), str(with_genbank.parent), releases(tmp_path, genes))
    assert open(f"{made}/genbank.28S_D1.seg").read() == "2027-01-13" and "genbank.28S_D1.seg" in json.load(open(f"{made}/manifest.json"))["files"]
    without = releases(tmp_path, ("2027-01-20", files(tmp_path / "gb3", "2027-01-20")))
    with pytest.raises(SystemExit, match="of 18S and 28S, down from 50"):
        genbank_release.update(made, str(with_genbank.parent), without)


def test_an_edition_without_genbank_and_an_unfinished_release_change_nothing(live, with_genbank, tmp_path):  # noqa: F811
    url = releases(tmp_path, ("2027-01-13", files(tmp_path / "gb2", "2027-01-13")))
    assert genbank_release.update(str(live), str(live.parent), url) is None
    page = json.loads((tmp_path / "releases.json").read_text())
    page[1]["assets"].pop()  # one of the lists
    (tmp_path / "releases.json").write_text(json.dumps(page))
    assert genbank_release.update(str(with_genbank), str(live.parent), url) is None


def test_the_specimens_come_from_mycomaps_newest_files(tmp_path, monkeypatch):
    import synonymy
    import update_specimens
    import voucher_files
    (tmp_path / "list.json").write_text(json.dumps({"latest": {"files": [{"id": i, "url": "x"} for i in voucher_files.FILES]}}))
    got, asked = [], []
    monkeypatch.setattr(update_specimens, "download", lambda f, path: got.append(f["id"]))
    def main(work, out, earlier):
        asked.append((out, earlier))
        duckdb.sql(f"copy (select 'MM1' as mm_id, 12.5 as latitude, 8.5 as longitude, {', '.join(f"'x' as {c}" for c in voucher_files.PLACE if c not in ('latitude', 'longitude'))}) to '{out}' (format parquet)")
    monkeypatch.setattr(voucher_files, "main", main)
    monkeypatch.setattr(update_specimens, "linked_observations", lambda sequences, out: asked.append((sequences, out)))
    monkeypatch.setattr(synonymy, "update", lambda folder, fetch, address: asked.append(address))
    genbank_release.vouchers(str(tmp_path / "now"), "before.parquet", f"file://{tmp_path}/list.json")
    made = f"{tmp_path}/now/vouchers/voucher_sequences.parquet"
    assert got == list(voucher_files.FILES)
    assert asked == [(made, "before.parquet"), (made, f"{tmp_path}/now/vouchers/linked_observations.csv"), "file:///api/species/synonymy"]
    assert duckdb.sql(f"select mm_id, {', '.join(voucher_files.PLACE)} from '{made}'").fetchall() == [("MM1", *[None] * len(voucher_files.PLACE))], "this file is published, and says no places"
