"""Index what MycoMap's curators set aside, their Trash, which MycoMap.org publishes every night. It counts for nothing and names nothing: the site shows
it apart, in a closed section of a sequence's page. The DNA is real even where the label was wrong, so it gets DM numbers like any other.

Used by update_specimens.py. Writes to an edition:

aside.sqlite              sequence, record and link, as in datamine.sqlite. What `facts` says of a record is in `facts_of`
aside.ITS1.seg, .ITS2.seg the search files
downloads/mycomap-set-aside.tsv.gz
"""
import csv
import gzip
import hashlib
import json
import os
import re
import sqlite3
import subprocess
import sys
import tarfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))  # python -I leaves it out
import blastdb  # noqa: E402
import build  # noqa: E402

FILES = {"trash-blastdb": "trash.tar.gz", "trash-sequences": "trash.tsv.gz"}
MADE = ("aside.sqlite", "aside.ITS1.seg", "aside.ITS2.seg", "downloads/mycomap-set-aside.tsv.gz")
STEM = "mycomap_trash"
# The flags of MycoMap.org's data dictionary, in words. One it adds later is shown as it is.
REASONS = {"low": "few reads", "wrong": "wrong specimen", "contaminant": "non-target", "orientation": "orientation", "review": "needs review", "mycotroph": "mycotroph"}
SCHEMA = """
create table sequence (id blob, region int, number int, open_ends int, primary key (id, region, number)) without rowid;
create table record (number integer primary key, id text unique, facts text);
create table link (region int, number int, record int, primary key (region, number, record)) without rowid;
"""
COLUMNS = ("mm_id", "set_aside_because", "relation", "filed_under", "filed_under_url", "run", "plate", "well", "reads", "length", "approved", "name", "ITS1", "ITS1_whole", "ITS2", "ITS2_whole")


def facts_of(row):
    """What the site says about a sequence that was set aside. DNA on the wrong specimen gets nothing of that specimen's but where it was filed: its name may
    be the specimen's, so it is left out. What is only another organism was found with the specimen."""
    flags = [f.strip() for f in row["flags"].split(",") if f.strip()]
    facts = {
        "id": row["mm_id"], "url": f"https://mycomap.org/sequences/{row['mm_id'].removeprefix('MM')}",
        "relation": "was filed under" if "wrong" in flags else "found with" if "contaminant" in flags else "filed under",
        "reasons": [REASONS.get(f, f) for f in flags], "observation": row["observation"], "observation_url": row["observation_url"],
        "run": row["run_name"], "plate": row["plate"], "well": row["well"], "reads": int(row["reads_in_consensus"]) if row["reads_in_consensus"].isdigit() else None,
        "length": int(row["length"]) if row["length"].isdigit() else None, "approved": row["approved"] == "yes", "name": "" if "wrong" in flags else row["name"],
    }
    return {k: v for k, v in facts.items() if v not in (None, "")}


def unpack(path, folder):
    """The three files of the database that hold its sequences. Whatever else the archive has, or where it says they go, is not used."""
    with tarfile.open(path) as tar:
        for member in tar:
            name = os.path.basename(member.name)
            if member.isfile() and re.fullmatch(rf"{STEM}\.(nin|nhr|nsq)", name):
                with tar.extractfile(member) as source, open(f"{folder}/{name}", "wb") as out:
                    while part := source.read(1 << 20):
                        out.write(part)
    return f"{folder}/{STEM}"


def main(files, edition, work, live=frozenset()):
    """`live` are the MM numbers of the edition's specimens: one of those is not set aside, whatever this list says. Returns how many it holds."""
    os.makedirs(work, exist_ok=True)
    with gzip.open(f"{files}/{FILES['trash-sequences']}", "rt", newline="") as f:
        about = {r["mm_id"]: facts_of(r) for r in csv.DictReader(f, delimiter="\t", quoting=csv.QUOTE_NONE) if r["mm_id"] not in live}
    raw = f"{work}/raw.tsv"
    held = set()
    with open(raw, "w") as f:
        for name, bases in blastdb.read(unpack(f"{files}/{FILES['trash-blastdb']}", work)):
            if name in about:
                held.add(name)
                f.write(f"{name}\t{bases}\n")
    # Without its bases a sequence has no DM number, and a list much longer than the bases is a failed export.
    if len(held) < 0.99 * len(about):
        raise ValueError(f"MycoMap.org lists {len(about):,} sequences set aside, and gives the bases of {len(held):,}")
    for name in MADE:
        if os.path.exists(f"{edition}/{name}"):
            os.remove(f"{edition}/{name}")  # it may be a hard link to the old edition's
    db = sqlite3.connect(f"{edition}/aside.sqlite")
    db.executescript("pragma journal_mode = off; pragma synchronous = off;" + SCHEMA)
    numbered = {name: n for n, name in enumerate(sorted(held, key=lambda x: int(x.removeprefix("MM"))))}
    db.executemany("insert into record values (?, ?, ?)", ((n, name, json.dumps(about[name], ensure_ascii=False, separators=(",", ":"))) for name, n in numbered.items()))
    cuts = build.prepare_vouchers.cut(raw, f"{edition}/flanks.tsv", f"{work}/pieces.tsv")
    pieces = {region: f"{work}/{region}.tsv" for region in build.REGIONS}
    out, found = {region: open(path, "w") for region, path in pieces.items()}, {}
    for path in cuts:
        with open(path) as f:
            for line in f:
                name, _, region, left, right, bases = (line.rstrip("\n").split("\t") + [""] * 5)[:6]
                if region not in out or "missed" in (left, right):
                    continue
                open_ends = (left == "open") + 2 * (right == "open")
                out[region].write(f"{name}\t{open_ends}\t{bases}\n")
                found.setdefault(name, {})[region] = (hashlib.sha256(bases.encode()).digest(), open_ends)
    for f in out.values():
        f.close()
    for region, r in build.REGIONS.items():
        with open(pieces[region]) as i, open(f"{work}/{region}.numbers", "w") as o:
            subprocess.run([build.prepare_vouchers.TOOL, "build", f"{edition}/aside.{region}.seg"], stdin=i, stdout=o, check=True)
        with open(pieces[region]) as a, open(f"{work}/{region}.numbers") as b:
            for line, made in zip(a, b, strict=True):
                (name, open_ends, bases), (same, number) = line.rstrip("\n").split("\t"), made.split()
                assert name == same
                db.execute("insert or ignore into sequence values (?, ?, ?, ?)", (hashlib.sha256(bases.encode()).digest(), r, int(number), int(open_ends)))
                db.execute("insert or ignore into link values (?, ?, ?)", (r, int(number), numbered[name]))
    db.commit()
    db.execute("analyze")
    db.close()
    os.makedirs(f"{edition}/downloads", exist_ok=True)
    with gzip.open(f"{edition}/{MADE[-1]}", "wt", newline="") as f:
        w = csv.writer(f, delimiter="\t", lineterminator="\n", quoting=csv.QUOTE_NONE, quotechar=None)
        w.writerow(COLUMNS)
        for name in numbered:
            x, has = about[name], found.get(name, {})
            w.writerow([name, ", ".join(x["reasons"]) or "no reason given", x["relation"], *(x.get(k, "") for k in ("observation", "observation_url", "run", "plate", "well", "reads", "length")), "yes" if x["approved"] else "no", x.get("name", "")]
                       + [v for region in build.REGIONS for v in ((f"DM{has[region][0].hex()[:12]}", "no" if has[region][1] else "yes") if region in has else ("", ""))])
    return {"sequences": len(numbered), "with_its": len(found)}
