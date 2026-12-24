"""Species by state from DNA, named by their closest match, for "Species of a genus in a place" on the Places page.

    python place_names.py make MATCHED GENERA PLACES OUT       # the page's files, in the folder OUT
    python place_names.py add EDITION OUT NEW                  # a new edition with them, in the folder NEW

MATCHED  what sequences/closest_names.py made: named, samples, groups, group_sample, group_place and other_place (parquet)
GENERA   genera.json, the species on MycoMap's sequenced specimens by state (the same file build.py takes)
PLACES   places.json that closest_names.py used: [country, state] for each number

The new edition shares every other file with the old one, which does not change, and those made from it later (refresh.py, update_specimens.py) keep
the names. Without them the page lists the species on specimens only.

A sequence's name is that of its closest reference, 99.2% alike or more: MycoMap's specimens first, then GenBank's types, then UNITE.
Each name is one species, whichever region or source it comes from. When several names are equally close, the sequence counts once:
under the name with the most specimens from that place, then one that other DNA there is sure of, then the name that explains the most samples there.
The page says how many samples rest on such sequences.

One species can be written in several ways ("claricolor Fr.", "ssp." and "subsp."): plain() makes them one, in the specimens' names too.

OUT gets genera.json with those names, index.json (places, and every genus with how many samples hold it), and for the first two letters of a genus:

    names/Ag.json   {genus: {name: [[place, samples, studies, source, sequences, [[sequence ID, region, studies there, samples there, percent alike]],
                              samples that may be another species, [the other names equally close], how many more]]}}
    others/Ag.json  {genus: [[place, sequences, those at least 99.2% like a specimen named only to genus, [[ID, region, samples, studies, name, percent]]]]}

Place -1 is all of North America. Sources are 0 for a MycoMap specimen, 1 for a GenBank type and 2 for UNITE.
"""
import heapq
import json
import os
import re
import shutil
import sqlite3
import sys
import tempfile
from collections import defaultdict

import duckdb
import numpy as np

from layout import write_manifest
from refresh import link

EVERYWHERE = -1
SOURCES = "MTU"
LISTED = 10  # sequences listed for a name, at most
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


def union(some):
    """The different samples in these arrays."""
    return np.unique(np.concatenate(some)) if some else np.array([], dtype=np.int32)


def share_out(groups, specimens):
    """Gives each group of equally close names one name. `groups` is {number: (names, samples)}, `specimens` how many of each name are from there.

    Returns {number: name}."""
    given, left, alone = {}, defaultdict(dict), defaultdict(list)
    for names, samples in groups.values():
        if len(names) == 1:
            alone[names[0]].append(samples)
    alone = {n: len(union(some)) for n, some in alone.items()}
    for g, (names, samples) in groups.items():
        there = [n for n in names if n in specimens or n in alone]
        if there:
            given[g] = min(there, key=lambda n: (-specimens.get(n, 0), -alone.get(n, 0), n))
        else:
            for n in names:
                left[n][g] = samples
    # The name that explains the most samples takes its groups, then the next. What a name explains only ever shrinks, so old counts are upper limits.
    waiting = [(-len(union(list(of.values()))), n) for n, of in left.items()]
    heapq.heapify(waiting)
    while waiting:
        was, name = heapq.heappop(waiting)
        still = {g: samples for g, samples in left[name].items() if g not in given}
        if not still:
            continue
        now = -len(union(list(still.values())))
        if now != was:
            heapq.heappush(waiting, (now, name))
            continue
        given |= dict.fromkeys(still, name)
    return given


def species_of(groups, specimens, sources, study, top, count):
    """[name, samples, studies, source, how many sequences, some of them] of one place. If some of its samples only hold sequences that are as close
    to other names, also how many samples, those names (the commonest three) and how many more there are. `study` is an array: the study of each sample."""
    of = defaultdict(list)
    for g, name in share_out(groups, specimens).items():
        of[name].append(g)
    for name, held in sorted(of.items()):
        samples = union([groups[g][1] for g in held])
        sequences = sorted((x for g in held for x in top.get(g, [])), key=lambda x: (-x[2], -x[3], x[0]))
        row = [name, len(samples), len(np.unique(study[samples])), min(sources[g] for g in held), sum(count.get(g, 0) for g in held), sequences[:LISTED]]
        unsure = np.setdiff1d(samples, union([groups[g][1] for g in held if len(groups[g][0]) == 1]), assume_unique=True)
        if len(unsure):
            others = defaultdict(list)
            for g in held:
                if len(groups[g][0]) > 1 and np.isin(groups[g][1], unsure, assume_unique=True).any():
                    for n in groups[g][0]:
                        if n != name:
                            others[n].append(groups[g][1])
            ranked = sorted(others, key=lambda n: (-len(union(others[n])), n))
            row += [len(unsure), ranked[:3], len(ranked) - len(ranked[:3])]
        yield row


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
    specimens = defaultdict(lambda: defaultdict(int))
    for genus, species in base["genera"].items():
        for name, held in species.items():
            for p, n in held:
                specimens[at[p]][f"{genus} {name}"] += n
                specimens[EVERYWHERE][f"{genus} {name}"] += n
    names, sources = {}, {}
    for g, tier, called in con.execute(f"select g, tier, names from '{matched}/groups.parquet'").fetchall():
        names[g] = sorted({f"{n.split(' ')[0]} {plain(n.partition(' ')[2])}" for n in called})
        sources[g] = SOURCES.index(tier)
    seen = con.execute(f"select number, dense_rank() over (order by study_group) as study, place from '{matched}/samples.parquet'").fetchnumpy()
    study = np.zeros(seen["number"].max() + 1, dtype=np.int32)
    study[seen["number"]] = seen["study"]

    def groups_in(p):
        """{group: (names, samples)} of one place."""
        here = "" if p == EVERYWHERE else f"join '{matched}/samples.parquet' s on s.number = sample where place = {p}"
        rows = con.execute(f"select g, sample::int as sample from '{matched}/group_sample.parquet' {here} order by g").fetchnumpy()
        g, starts = np.unique(rows["g"], return_index=True)
        return {int(g): (names[g], samples) for g, samples in zip(g, np.split(np.asarray(rows["sample"]), starts[1:]))}

    top, count = defaultdict(lambda: defaultdict(list)), defaultdict(dict)
    everywhere = defaultdict(dict)
    for g, p, n in con.execute(f"select g, place, n from '{matched}/group_place.parquet'").fetchall():
        count[p][g] = n
    count[EVERYWHERE] = dict(con.execute(f"select g, count(*) from '{matched}/named.parquet' join '{matched}/groups.parquet' using (tier, names) where not nonfungal group by g").fetchall())
    for g, p, k, region, studies, samples, all_studies, all_samples, alike in con.execute(f"""
            with listed as (select g, place, unnest(top) as x from '{matched}/group_place.parquet')
            select g, place, x.k, x.region, x.studies, x.samples, n.studies, n.samples, floor(1000 - 1000.0 * n.edits / n.scored) / 10
            from listed join '{matched}/named.parquet' n on n.k = x.k and n.region = x.region""").fetchall():
        top[p][g].append([k.hex, region, studies, samples, float(alike)])
        everywhere[g][k.hex, region] = [k.hex, region, all_studies, all_samples, float(alike)]
    top[EVERYWHERE] = {g: sorted(x.values(), key=lambda x: (-x[2], -x[3], x[0]))[:LISTED] for g, x in everywhere.items()}

    found, samples_of = defaultdict(lambda: defaultdict(lambda: defaultdict(list))), {}
    for p in [EVERYWHERE, *sorted(set(seen["place"].tolist()))]:
        for name, *row in species_of(groups_in(p), specimens[p], sources, study, top[p], count[p]):
            genus = name.split(" ")[0]
            found[genus[:2]][genus][name[len(genus) + 1:]].append([p, *row])
            if p == EVERYWHERE:
                samples_of[genus] = max(samples_of.get(genus, 0), row[0])
    for letters, of in found.items():
        dump(f"{out}/names/{letters}.json", of)
    others = defaultdict(lambda: defaultdict(list))
    for genus, p, n, only, listed in con.execute(f"select genus, place, n, only_genus, top from '{matched}/other_place.parquet' order by genus, place").fetchall():
        others[genus[:2]][genus].append([p, n, only, [[x["k"].hex, x["region"], x["samples"], x["studies"], x["name"], float(x["pct"])] for x in listed[:10]]])
        samples_of.setdefault(genus, 0)
    for letters, of in others.items():
        dump(f"{out}/others/{letters}.json", of)
    dump(f"{out}/index.json", {"places": places, "genera": dict(sorted(samples_of.items()))})


def held_by(edition, made):
    """How many sequences the lists link to, of some, and how many of those the edition has."""
    linked = set()
    for file in sorted(os.listdir(f"{made}/names")):
        with open(f"{made}/names/{file}") as f:
            linked |= {(region, sid) for species in json.load(f).values() for rows in species.values() for row in rows for sid, region, *_ in row[5]}
    some = sorted(linked, key=lambda x: x[1])[:COMPARED]  # IDs are checksums, so the first ones are a random sample
    db = sqlite3.connect(f"file:{edition}/datamine.sqlite?mode=ro", uri=True)
    has = sum(db.execute("select 1 from sequence where id between ? and ? and region = ?", [(k := bytes.fromhex(sid)) + b"\0" * 16, k + b"\xff" * 16, region]).fetchone() is not None
              for region, sid in some)
    return len(some), has


def add(edition, made, target):
    """Makes the new edition in the folder `target`, whose name is the edition's, with the files that make() put in `made`."""
    if os.path.exists(target):
        sys.exit(f"{target} exists")
    edition, target = os.path.realpath(edition), os.path.abspath(target)
    with open(f"{edition}/manifest.json") as f:
        old = json.load(f)
    with open(f"{edition}/pages/place-genera.json") as f, open(f"{made}/genera.json") as g:
        if merged(json.load(f)) != json.load(g):
            sys.exit("the lists were made from another genera.json than the edition has; nothing changed")
    with tempfile.TemporaryDirectory(dir=os.path.dirname(target), prefix=".place-names-") as work:
        compared, has = held_by(edition, made)
        if not compared or has < compared:
            sys.exit(f"of {compared} sequences the lists link to, the edition has only {has}: they were counted from other runs; nothing changed")
        new = f"{work}/edition"
        link(edition, new)
        # Hard links to the old edition's files: take them away, never write into them.
        os.remove(f"{new}/pages/place-genera.json")
        shutil.rmtree(f"{new}/pages/place-names", ignore_errors=True)
        shutil.copyfile(f"{made}/genera.json", f"{new}/pages/place-genera.json")
        shutil.copytree(made, f"{new}/pages/place-names", ignore=shutil.ignore_patterns("genera.json"))
        write_manifest(new, os.path.basename(target), old["counts"], old["checks"], old.get("catalog", old["edition"]), old.get("specimens"), old.get("changes_after"), edition)
        os.rename(new, target)
    print(f"made {target}; it has all {compared} sequences compared")


if __name__ == "__main__":
    if len(sys.argv) == 6 and sys.argv[1] == "make":
        make(*sys.argv[2:])
    elif len(sys.argv) == 5 and sys.argv[1] == "add":
        add(*sys.argv[2:])
    else:
        sys.exit(__doc__)
