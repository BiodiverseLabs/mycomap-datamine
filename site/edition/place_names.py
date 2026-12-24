"""Species by state from DNA, named by their closest match, for "Species of a genus in a place" on the Places page.

    python place_names.py make MATCHED GENERA PLACES OUT       # the page's files, in the folder OUT
    python place_names.py add EDITION MATCHED PLACES NEW       # a new edition with them, in the folder NEW

MATCHED  what sequences/closest_names.py made: samples, groups, group_sample, group_place and other_place (parquet)
GENERA   genera.json, the species on MycoMap's sequenced specimens by state (the same file build.py takes)
PLACES   places.json that closest_names.py used: [country, state] for each number

The new edition shares every other file with the old one, which does not change, and those made from it later (refresh.py, update_specimens.py) keep
the names. Without them the page lists the species on specimens only.

A sequence's name is that of its closest reference, 99.2% alike or more: MycoMap's specimens first, then GenBank's types, then UNITE.
Each name is one species, whichever region or source it comes from. When several names are equally close, the sequence counts once:
under a name already known from that place if there is one, and otherwise under the name that explains the most samples there.

One species can be written in several ways ("claricolor Fr.", "ssp." and "subsp."): plain() makes them one, in the specimens' names too.

OUT gets genera.json with those names, index.json (places, and every genus with how many samples hold it), and for each first letter of a genus:

    names/A.json    {genus: {name: [[place, samples, studies, source, [[sequence ID, region, studies there]], [other names equally close]]]}}
    others/A.json   {genus: [[place, sequences, those at least 99.2% like a specimen named only to genus, [[ID, region, samples, studies, name, percent]]]]}

Place -1 is all of North America. Sources are 0 for a MycoMap specimen, 1 for a GenBank type and 2 for UNITE.
"""
import json
import os
import re
import shutil
import sqlite3
import sys
import tempfile
from collections import defaultdict

import duckdb

from layout import write_manifest
from refresh import link

EVERYWHERE = -1
SOURCES = "MTU"
LISTED = 3  # sequences listed for a name
COUNTRY = {"US": "USA", "CA": "Canada", "MX": "Mexico"}
COMPARED = 2000  # sequences that `add` looks for in the edition


def plain(name):
    """A name without its authors, and with one way to write a subspecies. Provisional names stay as they are."""
    if "'" not in name and "sensu" not in name:
        name = re.sub(r"(?<=[a-zë]) (\(?[A-ZÀ-Ý]|&).*$", "", name)
    return re.sub(r" ssp\. ", " subsp. ", name)


def merged(base):
    """genera.json with each species under one name."""
    genera = {}
    for genus, species in base["genera"].items():
        one = defaultdict(lambda: defaultdict(int))
        for name, held in species.items():
            for p, n in held:
                one[plain(name)][p] += n
        genera[genus] = {name: [[p, n] for p, n in held.items()] for name, held in sorted(one.items())}
    return base | {"genera": genera}


def share_out(groups, known):
    """Gives each group of equally close names one name. `groups` is {number: (names, samples)}, `known` the names certain to be there.

    Returns {number: name}."""
    given, left = {}, {}
    known = known | {names[0] for names, _ in groups.values() if len(names) == 1}
    for g, (names, samples) in groups.items():
        there = [n for n in names if n in known]
        if there:
            given[g] = there[0]
        else:
            left[g] = (names, samples)
    while left:
        covers = defaultdict(set)
        for names, samples in left.values():
            for n in names:
                covers[n] |= samples
        best = min(covers, key=lambda n: (-len(covers[n]), n))
        for g in [g for g, (names, _) in left.items() if best in names]:
            given[g] = best
            del left[g]
    return given


def species_of(groups, known, sources, study, top):
    """[name, samples, studies, source, sequences, other names equally close] of one place."""
    of = defaultdict(list)
    for g, name in share_out(groups, known).items():
        of[name].append(g)
    for name, held in sorted(of.items()):
        samples = set().union(*(groups[g][1] for g in held))
        sequences = sorted((x for g in held for x in top.get(g, [])), key=lambda x: (-x[2], x[0]))
        # Other names are worth a word only where nothing says which of them it is.
        sure = name in known or any(len(groups[g][0]) == 1 for g in held)
        others = [] if sure else sorted(set.intersection(*(set(groups[g][0]) for g in held)) - {name})
        yield name, len(samples), len({study[s] for s in samples}), min(sources[g] for g in held), sequences[:LISTED], others


def dump(path, value):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        json.dump(value, f, ensure_ascii=False, separators=(",", ":"))


def make(matched, genera, places, out):
    con = duckdb.connect()
    places = json.load(open(places))
    base = merged(json.load(open(genera)))
    dump(f"{out}/genera.json", base)
    numbers = {tuple(p): i for i, p in enumerate(places)}
    at = [numbers[COUNTRY[c], s] for c, s, _ in base["places"]]
    specimens = defaultdict(set)
    for genus, species in base["genera"].items():
        for name, held in species.items():
            for p, _ in held:
                specimens[at[p]].add(f"{genus} {name}")
                specimens[EVERYWHERE].add(f"{genus} {name}")
    names, sources = {}, {}
    for g, tier, called in con.execute(f"select g, tier, names from '{matched}/groups.parquet'").fetchall():
        names[g] = sorted({f"{n.split(' ')[0]} {plain(n.partition(' ')[2])}" for n in called})
        sources[g] = SOURCES.index(tier)
    study, place = {}, {}
    for number, group, p in con.execute(f"select number, study_group, place from '{matched}/samples.parquet'").fetchall():
        study[number], place[number] = group, p
    held = defaultdict(lambda: defaultdict(set))
    for g, samples in con.execute(f"select g, list(sample) from '{matched}/group_sample.parquet' group by g").fetchall():
        held[EVERYWHERE][g] = set(samples)
        for s in samples:
            held[place[s]][g].add(s)
    top = defaultdict(lambda: defaultdict(list))
    everywhere = defaultdict(dict)
    for g, p, listed in con.execute(f"select g, place, top from '{matched}/group_place.parquet'").fetchall():
        for x in listed:
            sid = x["k"].hex
            top[p][g].append([sid, x["region"], x["studies"]])
            everywhere[g][sid] = [sid, x["region"], x["all"]]
    top[EVERYWHERE] = {g: sorted(x.values(), key=lambda x: (-x[2], x[0]))[:LISTED] for g, x in everywhere.items()}

    found, samples_of = defaultdict(lambda: defaultdict(lambda: defaultdict(list))), {}
    for p in sorted(held):
        for name, samples, studies, source, sequences, others in species_of({g: (names[g], s) for g, s in held[p].items()}, specimens[p], sources, study, top[p]):
            genus = name.split(" ")[0]
            found[genus[0]][genus][name[len(genus) + 1:]].append([p, samples, studies, source, sequences, others])
            if p == EVERYWHERE:
                samples_of[genus] = max(samples_of.get(genus, 0), samples)
    for letter, of in found.items():
        dump(f"{out}/names/{letter}.json", of)
    others = defaultdict(lambda: defaultdict(list))
    for genus, p, n, only, listed in con.execute(f"select genus, place, n, only_genus, top from '{matched}/other_place.parquet' order by genus, place").fetchall():
        others[genus[0]][genus].append([p, n, only, [[x["k"].hex, x["region"], x["samples"], x["studies"], x["name"], float(x["pct"])] for x in listed[:10]]])
        samples_of.setdefault(genus, 0)
    for letter, of in others.items():
        dump(f"{out}/others/{letter}.json", of)
    dump(f"{out}/index.json", {"places": places, "genera": dict(sorted(samples_of.items()))})


def held_by(edition, made):
    """How many sequences the lists link to, of some, and how many of those the edition has."""
    linked = set()
    for file in sorted(os.listdir(f"{made}/names")):
        with open(f"{made}/names/{file}") as f:
            linked |= {(region, sid) for species in json.load(f).values() for rows in species.values() for row in rows for sid, region, _ in row[4]}
    some = sorted(linked, key=lambda x: x[1])[:COMPARED]  # IDs are checksums, so the first ones are a random sample
    db = sqlite3.connect(f"file:{edition}/datamine.sqlite?mode=ro", uri=True)
    has = sum(db.execute("select 1 from sequence where id between ? and ? and region = ?", [(k := bytes.fromhex(sid)) + b"\0" * 16, k + b"\xff" * 16, region]).fetchone() is not None
              for region, sid in some)
    return len(some), has


def add(edition, matched, places, target):
    """Makes the new edition in the folder `target`, whose name is the edition's."""
    if os.path.exists(target):
        sys.exit(f"{target} exists")
    edition, target = os.path.realpath(edition), os.path.abspath(target)
    with open(f"{edition}/manifest.json") as f:
        old = json.load(f)
    with tempfile.TemporaryDirectory(dir=os.path.dirname(target), prefix=".place-names-") as work:
        make(matched, f"{edition}/pages/place-genera.json", places, f"{work}/made")
        compared, has = held_by(edition, f"{work}/made")
        if not compared or has < compared:
            sys.exit(f"of {compared} sequences the lists link to, the edition has only {has}: they were counted from other runs; nothing changed")
        new = f"{work}/edition"
        link(edition, new)
        # Hard links to the old edition's files: take them away, never write into them.
        os.remove(f"{new}/pages/place-genera.json")
        shutil.rmtree(f"{new}/pages/place-names", ignore_errors=True)
        os.rename(f"{work}/made/genera.json", f"{new}/pages/place-genera.json")
        os.rename(f"{work}/made", f"{new}/pages/place-names")
        write_manifest(new, os.path.basename(target), old["counts"], old["checks"], old.get("catalog", old["edition"]), old.get("specimens"), old.get("changes_after"), edition)
        os.rename(new, target)
    print(f"made {target}; it has all {compared} sequences compared")


if __name__ == "__main__":
    if len(sys.argv) == 6 and sys.argv[1] in ("make", "add"):
        {"make": make, "add": add}[sys.argv[1]](*sys.argv[2:])
    else:
        sys.exit(__doc__)
