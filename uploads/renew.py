"""Renew the references that names.py names with, from the site's live edition. The site's server runs it every day (../site/deploy/refresh.sh naming).

  python renew.py EDITION SETS SEARCH [--taxonomy LIST] [--flanks FILE]

EDITION  the live edition: its vouchers/ are MycoMap's specimens of last night, and its genbank.* are GenBank's records of last week
SETS     a folder with a folder for each set, and the link `current` to the one in use. The first set is put there by hand
SEARCH   the folder with the programs its-search and near
LIST     MycoMap.org's list of the names it uses today. Without it, the list of the set before

Makes a new set when the specimens or GenBank's records are newer than those of the set in use, and prints its folder. Prints nothing if there is nothing newer.
Only what is newer is made again: M from the specimens, N from GenBank. The other references are hard links to the set before; they are renewed by hand.

A new set is used only when it isn't much smaller than the one before, and names known sequences about as well (`check`). If not, or if anything else goes wrong,
the one before stays, and SETS/problem.txt says why. The site emails that text (../site/server/src/uploads.rs). It also sends the new set to the storage where the
machines that check a pool find it. The names are tentative, and a report that is finished doesn't change with a new set.

about.json of a set: {"references": its name, "specimens", "genbank": the dates of its data, "rules": RULES, "counts", "check"}
"""
import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import traceback
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE)]  # python -I leaves it out
import names  # noqa: E402
import ordinary  # noqa: E402

RULES = "2026-12-28"         # change it with voucher_references.py or ordinary.py, so that the next run makes both again
KEPT = 14                    # sets
SMALLEST_SHARE = 0.98        # of the sequences and names of the set before
KNOWN = {"M": 500, "T": 250, "P": 250}      # sequences of each source and region that `check` names with both sets
FEWER = 0.01                 # of them that the new set may name otherwise more often than the one before: specimens do get other names
REGIONS = "ITS1", "ITS2"


def date_of(path, *keys):
    """A date in a JSON file, or nothing where the edition lacks the file."""
    if not os.path.exists(path):
        return ""
    with open(path, encoding="utf-8") as f:
        value = json.load(f)
    for k in keys:
        value = value.get(k) or {}
    return value or ""


def about(folder):
    with open(f"{folder}/about.json", encoding="utf-8") as f:
        return json.load(f)


def counts(folder):
    """{"M.ITS1": [sequences, names]} of what is renewed."""
    out = {}
    for source in "MN":
        for region in REGIONS:
            if os.path.exists(f"{folder}/{source}.{region}.seg"):
                called = names.References(folder, None).of(source, region)
                out[f"{source}.{region}"] = [len(called), len({row[0] for rows in called.values() for row in rows})]
    return out


def known(references, its_search):
    """{(region, bases): name} of sequences whose records all have one species name: always the same ones, as long as they are there."""
    out = {}
    for source, most in KNOWN.items():
        for region in REGIONS:
            bases = ordinary.whole_sequences(its_search, f"{references.folder}/{source}.{region}.seg")
            sure = []
            for number, rows in references.of(source, region).items():
                called = {names.same(references.current.get(ordinary.written(r[0]).lower(), ordinary.written(r[0]))) for r in rows}
                if number in bases and len(called) == 1 and all(r[1] for r in rows) and names.is_species(next(iter(called))):
                    sure.append((hashlib.sha256(bases[number].encode()).digest(), bases[number], called.pop()))
            out.update({(region, s): name for _, s, name in sorted(sure)[:most]})
    return out


def right(folder, near, asked):
    """How many of the known sequences get their own name with the references of `folder`."""
    references, n = names.References(folder, near), 0
    for region in REGIONS:
        called = names.look_up(references, sorted(s for r, s in asked if r == region), region)
        n += sum(names.same(name) == asked[region, s] for s, name in zip(called["sequence"], called["name"]))
    return n


def check(before, now, its_search, near, same_rules=True):
    """What about.json says of a new set. Raises ValueError where it should not be used."""
    was, made = counts(before), counts(now)
    # Other rules may leave more out, but they still have to give the names.
    for file, numbers in was.items():
        for what, a, b in zip(("sequences", "names"), numbers, made.get(file, (0, 0))):
            if not b or same_rules and b < SMALLEST_SHARE * a:
                raise ValueError(f"{file} has {b:,} {what}, down from {a:,}")
    # With one list of names for both: a name that MycoMap.org changed is not a mistake of the new set.
    with tempfile.TemporaryDirectory(dir=Path(now).parent, prefix=".before-") as same:
        link(before, same, leave=("taxonomy.json",))
        if os.path.exists(f"{now}/taxonomy.json"):
            os.link(f"{now}/taxonomy.json", f"{same}/taxonomy.json")
        asked = known(names.References(same, near), its_search)
        then, today = right(same, near, asked), right(now, near, asked)
    if not asked or today < then - FEWER * len(asked):
        raise ValueError(f"it names {today:,} of {len(asked):,} known sequences rightly, down from {then:,}")
    return {"counts": made, "check": {"known": len(asked), "right": today, "right_before": then}}


def link(old, new, leave=()):
    for f in os.scandir(old):
        if f.is_file() and f.name not in leave:
            os.link(os.path.realpath(f.path), f"{new}/{f.name}")


def run(*command):
    subprocess.run([sys.executable, *(["-I"] if sys.flags.isolated else []), *map(str, command)], stdout=sys.stderr, check=True)


def renew(edition, sets, search, taxonomy=None, flanks=None):
    edition, sets, before = os.path.realpath(edition), Path(sets).resolve(), os.path.realpath(f"{sets}/current")
    had = about(before)
    now = {"specimens": date_of(f"{edition}/manifest.json", "specimens"), "genbank": date_of(f"{edition}/pages/genbank.json", "records", "as_of")}
    # An edition that someone went back to is older than the set. The set stays.
    newer = {k: v > had.get(k, "") or bool(v) and had.get("rules") != RULES for k, v in now.items()}
    if not any(newer.values()):
        return None
    its_search, near = f"{search}/its-search", f"{search}/near"
    flanks = flanks or max((HERE.parent / "sequences").glob("flanks-*.tsv"))
    date, n = max(now["specimens"], now["genbank"], re.match(r"[\d-]{10}", had["references"])[0]), 1
    while (target := sets / (date if n == 1 else f"{date}-{n}")).exists():
        n += 1
    with tempfile.TemporaryDirectory(dir=sets, prefix=".making-") as work:
        os.chmod(work, 0o755)
        made = [f"{s}.{r}.{end}" for s, what in (("M", "specimens"), ("N", "genbank")) if newer[what] for r in REGIONS for end in ("seg", "names.tsv", "names.parquet")]
        link(before, work, leave=("about.json", *made, *(["taxonomy.json"] if taxonomy else [])))
        if taxonomy:
            names.taxonomy(taxonomy)            # can it be read
            shutil.copyfile(taxonomy, f"{work}/taxonomy.json")
        vouchers = f"{edition}/vouchers"
        if newer["specimens"]:
            left_out = f"{vouchers}/leave_out.txt"
            run(HERE / "voucher_references.py", vouchers, its_search, work, "--flanks", flanks, *(["--leave-out", left_out] if os.path.exists(left_out) else []))
        if newer["genbank"]:
            run(HERE / "ordinary.py", edition, work, vouchers, its_search, near)
        said = {"references": target.name, **{k: v if newer[k] else had.get(k, "") for k, v in now.items()}, "rules": RULES, **check(before, work, its_search, near, had.get("rules") == RULES)}
        with open(f"{work}/about.json", "w", encoding="utf-8") as f:
            json.dump(said, f)
        os.rename(work, target)
        os.mkdir(work)                          # for TemporaryDirectory to remove
    os.symlink(target.name, f"{sets}/current.next")
    os.replace(f"{sets}/current.next", f"{sets}/current")
    # By when they were made, because the names of one day's sets don't sort.
    for old in sorted((f for f in sets.iterdir() if f.is_dir() and not f.is_symlink() and not f.name.startswith(".")), key=lambda f: (f / "about.json").stat().st_mtime_ns)[:-KEPT]:
        shutil.rmtree(old)
    return target


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    for x in ("edition", "sets", "search"):
        p.add_argument(x)
    p.add_argument("--taxonomy")
    p.add_argument("--flanks")
    a = p.parse_args()
    problem = Path(a.sets) / "problem.txt"
    try:
        made = renew(a.edition, a.sets, a.search, a.taxonomy, a.flanks)
    except Exception as e:  # noqa: BLE001
        traceback.print_exc()
        problem.write_text(f"The references that name eDNA pools were not renewed, and the ones before are still used: {e}\n", encoding="utf-8")
        sys.exit(1)
    problem.unlink(missing_ok=True)
    if made:
        print(made)


if __name__ == "__main__":
    main()
