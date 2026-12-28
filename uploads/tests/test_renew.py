"""Which references the names of pools rest on: a new set is used only when it is newer and about as good."""
import json
import sys
from pathlib import Path

import pytest

sys.path[:0] = [str(Path(__file__).parent.parent)]
import renew  # noqa: E402


@pytest.fixture
def site(tmp_path, monkeypatch):
    """An edition, a first set, and programs that write what they were asked for."""
    edition, sets, asked = tmp_path / "edition", tmp_path / "sets", []
    (edition / "pages").mkdir(parents=True)
    first = sets / "2026-01-01"
    first.mkdir(parents=True)
    for f in ("M.ITS1.seg", "N.ITS1.seg", "P.ITS1.seg", "taxonomy.json"):
        (first / f).write_text("old")
    (first / "about.json").write_text(json.dumps({"references": "2026-01-01", "specimens": "2026-01-01", "genbank": "2026-01-01", "rules": renew.RULES}))
    (sets / "current").symlink_to("2026-01-01")

    def run(script, *rest):
        asked.append(script.name)
        work = rest[2] if script.name.startswith("voucher") else rest[1]
        (Path(work) / f"{'M' if script.name.startswith('voucher') else 'N'}.ITS1.seg").write_text(f"new {len(asked)}")
    monkeypatch.setattr(renew, "run", run)
    monkeypatch.setattr(renew, "check", lambda *_: {"counts": {}, "check": {}})

    def dated(specimens, genbank):
        (edition / "manifest.json").write_text(json.dumps({"specimens": specimens}))
        (edition / "pages" / "genbank.json").write_text(json.dumps({"records": {"as_of": genbank}}))
        asked.clear()
        return renew.renew(edition, sets, "search", flanks="flanks.tsv")
    return sets, dated, asked, edition


def test_only_what_is_newer_is_made_again(site):
    sets, dated, asked, _ = site
    first = sets / "2026-01-01"
    assert dated("2026-01-01", "2026-01-01") is None and dated("2025-12-01", None) is None and not asked, "nothing newer, or an older edition"
    made = dated("2026-01-02", "2026-01-01")
    assert asked == ["voucher_references.py"] and made.name == "2026-01-02" == (sets / "current").readlink().name
    assert (made / "M.ITS1.seg").read_text() == "new 1" and (first / "M.ITS1.seg").read_text() == "old", "the set before stays as it was"
    assert (made / "P.ITS1.seg").samefile(first / "P.ITS1.seg") and (made / "N.ITS1.seg").samefile(first / "N.ITS1.seg")
    said = renew.about(made)
    assert (said["references"], said["specimens"], said["genbank"]) == ("2026-01-02", "2026-01-02", "2026-01-01")
    # Two sets of one day.
    assert dated("2026-01-02", "2026-01-02").name == "2026-01-02-2" and asked == ["ordinary.py"]
    assert not [f for f in sets.iterdir() if f.name.startswith(".")]


def test_new_rules_make_both_again(site, monkeypatch):
    _, dated, asked, _ = site
    monkeypatch.setattr(renew, "RULES", "other")
    assert dated("2026-01-01", "2026-01-01").name == "2026-01-01-2" and asked == ["voucher_references.py", "ordinary.py"]
    assert dated("2026-01-01", "2026-01-01") is None


def test_the_last_sets_are_kept(site):
    sets, dated, *_ = site
    for day in range(2, 20):
        dated(f"2026-01-{day:02}", "2026-01-01")
    kept = sorted(f.name for f in sets.iterdir() if f.is_dir() and not f.is_symlink())
    assert kept == [f"2026-01-{day:02}" for day in range(20 - renew.KEPT, 20)]


def test_a_set_that_is_not_good_enough_is_not_used_and_the_reason_is_left(site, monkeypatch):
    sets, dated, _, edition = site
    dated("2026-01-01", "2026-01-01")
    (edition / "manifest.json").write_text('{"specimens": "2026-01-05"}')

    def bad(*_):
        raise ValueError("M.ITS1 has 1 names, down from 9")
    good = renew.check
    monkeypatch.setattr(renew, "check", bad)
    monkeypatch.setattr(sys, "argv", ["renew.py", str(edition), str(sets), "search", "--flanks", "f"])
    with pytest.raises(SystemExit):
        renew.main()
    assert (sets / "current").readlink().name == "2026-01-01" and "down from 9" in (sets / "problem.txt").read_text()
    assert sorted(f.name for f in sets.iterdir()) == ["2026-01-01", "current", "problem.txt"]
    monkeypatch.setattr(renew, "check", good)
    renew.main()
    assert (sets / "current").readlink().name == "2026-01-05" and not (sets / "problem.txt").exists()


@pytest.mark.parametrize("sequences, called, used", [(98, 199, True), (97, 200, False), (100, 197, False), (100, 200, True)])
def test_what_is_good_enough(tmp_path, monkeypatch, sequences, called, used):
    before, now = tmp_path / "before", tmp_path / "now"
    before.mkdir()
    now.mkdir()
    monkeypatch.setattr(renew, "counts", lambda folder: {"M.ITS1": [sequences if folder == now else 100, 80]})
    monkeypatch.setattr(renew.names, "References", lambda *_: None)
    monkeypatch.setattr(renew, "known", lambda *_: dict.fromkeys(range(200), "x"))
    monkeypatch.setattr(renew, "right", lambda folder, *_: called if folder == now else 200)
    if used:
        assert renew.check(before, now, "s", "n")["check"] == {"known": 200, "right": called, "right_before": 200}
    else:
        with pytest.raises(ValueError, match="down from"):
            renew.check(before, now, "s", "n")


def test_other_rules_may_leave_more_out_but_not_everything(tmp_path, monkeypatch):
    (tmp_path / "now").mkdir()
    monkeypatch.setattr(renew.names, "References", lambda *_: None)
    monkeypatch.setattr(renew, "known", lambda *_: {1: "x"})
    monkeypatch.setattr(renew, "right", lambda *_: 1)
    for size, used in ((50, True), (0, False)):
        monkeypatch.setattr(renew, "counts", lambda folder, size=size: {"N.ITS1": [100, 80] if folder == tmp_path else [size, size]})
        if used:
            renew.check(tmp_path, tmp_path / "now", "s", "n", same_rules=False)
        with pytest.raises(ValueError):
            renew.check(tmp_path, tmp_path / "now", "s", "n", same_rules=used)


def test_a_set_without_a_file_it_had_is_not_used(tmp_path, monkeypatch):
    monkeypatch.setattr(renew, "counts", lambda folder: {"M.ITS1": [9, 9]} if folder == "before" else {})
    with pytest.raises(ValueError, match="M.ITS1 has 0"):
        renew.check("before", tmp_path, "s", "n")
