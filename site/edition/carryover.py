"""Which sequences of a sequencing run most likely came from another well. Reads of one well turn up in others, mostly on the same plate or at the same
place on another plate: in Run167, 81% of the foreign DNA that was exactly another specimen's shared one or the other, against 12% by chance. Such a
sequence says nothing about the specimen, so it is not listed as found with it (Stephen, 2026-12-28).

Only a specimen's validated sequence counts as where it came from. A well whose commonest DNA is something else may share a parasite, a host or a
contaminant with its neighbor, so that is no more than a possible stray. DNA in many wells that this can't explain is no carryover either.

The raw reads tell more. The barcodes of some plates are alike, so that a few reads of a well go to the same place on another plate, whatever they are and whether the
well is validated or not. `leaked` finds them: in 20 runs, 779 more finds of other DNA were at least 10 times as common at the same place on another plate, and 18 would be by
chance (2026-12-31). Stephen: "Just mark them as trash". For a specimen's own variants it is no more than chance (29 and 22), and nor is it for DNA that is only like
that of the other well (95 and 82), so those stay.

../../specimens/wells.py goes by this for the raw reads of a run. Here it is for the sequences that MycoMap flags as non-target, public or in the Trash:

  carryover           in specimens.sqlite, their MM numbers. A flag that MycoMap takes back since makes it the specimen's own again
  likely_carryover    the last column of the two lists to download that have them
"""
import csv
import gzip
import os
import re
import sqlite3
from collections import defaultdict
from itertools import combinations

LISTS = ("downloads/mycomap-sequences.tsv.gz", "downloads/mycomap-set-aside.tsv.gz")
WIDE = 3                                # wells that carryover can't explain, from which on it is no carryover if they are most of them
TIMES = 10                              # a well at the same place on another plate with this many times the reads is where they come from
REPEATED = 3                            # reads that make a sequence count as being in another well


def near(specimen, places, sources):
    """Whether another specimen of `sources`, {specimen: its (plate, place) pairs}, shares a plate with one of `places`, or the place on another plate."""
    return any(plate and plate == p or place and place == q for other, there in sources.items() if other != specimen for p, q in there for plate, place in places)


def wide(held, sources):
    """Whether carryover explains too few of the wells that have a sequence. held: [(specimen, places)]"""
    others = [h for h in held if h[0] not in sources]
    explained = sum(near(*h, sources) for h in others)
    return len(others) - explained >= max(WIDE, explained + 1)


def leaked(held):
    """{(well, key): the well at the same place on another plate that its reads came from}. held: {key: [(well, plate, place, reads)]} of all wells of a run that have a sequence
    REPEATED times or more, and of others where it counts all the same. DNA in many wells that this can't explain is left out. Plates that only number their places may count them differently, so those say nothing."""
    out = {}
    for key, wells in held.items():
        at, found = defaultdict(list), {}
        for well, plate, place, reads in wells:
            if plate and re.fullmatch(r"[A-H]\d\d", place or ""):
                at[place].append((reads, plate, well))
        for among in at.values():
            for reads, plate, well in among:
                if (most := max(((n, w) for n, p, w in among if p != plate), default=(0, ""))) and most[0] >= TIMES * reads:
                    found[well] = most[1]
        if found and len({w for w, *_, reads in wells if reads >= REPEATED} - found.keys() - set(found.values())) < max(WIDE, len(found) + 1):
            out.update({(well, key): source for well, source in found.items()})
    return out


def with_strays(finds, wells, mains, places):
    """The finds with the columns that say where else in the run a sequence is. mains: {(region, sequence): the specimens it is the validated sequence of}."""
    wells = {w["well"]: w for w in wells}
    tops, sources, seen = defaultdict(int), defaultdict(set), defaultdict(set)
    for well, _, region, _, reads, _, _, standing, *_ in finds:
        if standing == "kept":
            tops[well, region] = max(tops[well, region], reads)
    for key, specimens in mains.items():
        sources[key] |= specimens
    for well, observation, region, sequence, reads, _, belongs, standing, *_ in finds:
        if observation and standing == "kept" and reads == tops[well, region]:
            sources[region, sequence].add(observation)
        if reads >= REPEATED and belongs != "own":
            seen[region, sequence].add(well)

    def at(well):
        w = wells[well]
        return w["observation"], places.get(w["observation"]) or {(w["plate"], w["position"])}
    there = {key: {o: places.get(o, set()) for o in found} for key, found in mains.items()}
    everywhere = {key for key, among in seen.items() if wide([at(w) for w in among], there.get(key, {}))}
    held = defaultdict(list)
    for well, _, region, sequence, reads, *_ in finds:
        if reads:
            held[region, sequence].append((well, wells[well]["plate"], wells[well]["position"], reads))
    leaks, out = leaked(held), []
    for find in finds:
        well, observation, region, sequence, reads, _, belongs, standing = find[:8]
        strays, others = sources[region, sequence] - {observation}, seen[region, sequence] - {well}
        # Without a validated sequence, a well's commonest DNA may well be the specimen itself.
        itself = belongs == "own" or belongs == "unsorted" and standing == "kept" and reads == tops[well, region]
        carryover = not itself and ((region, sequence) not in everywhere and near(*at(well), there.get((region, sequence), {})) or (well, (region, sequence)) in leaks)
        out.append((*find, ",".join(sorted(strays)), carryover, len(others), sum(wells[w]["kind"] not in ("specimen", "edna") for w in others)))
    return out


def run_of(name):
    """The run by its number, because MycoMap.org has the sequences of some runs under several names, such as Run24_Summary and ONT024-BH5."""
    found = re.search(r"(?i)(rerun|rr|run|ont)[\s_-]*0*(\d+)", name or "")
    return f"{'rerun' if found[1].lower() in ('rerun', 'rr') else 'run'} {found[2]}" if found else name or ""


def runs_of(wells):
    """{name: run}. Some numbers were given twice, or each part of a run counted its plates from 1, so that a plate and well is two specimens. The names of
    such a number are kept apart. wells: (name, plate, place, specimen)"""
    held, names = defaultdict(lambda: defaultdict(set)), {}
    for name, plate, place, specimen in wells:
        names[name] = run_of(name)
        if plate and place and specimen:
            held[names[name], plate, place][name].add(specimen)
    tally = defaultdict(lambda: [0, 0])  # wells that two names share: with the same specimen, with others
    for (run, *_), there in held.items():
        if len(there) > 1:
            tally[run][any(not a & b for a, b in combinations(there.values(), 2))] += 1
    apart = {run for run, (same, other) in tally.items() if other >= 2 and other > same}
    return {name: f"{run}: {name}" if run in apart else run for name, run in names.items()}


def carried(sequences):
    """The IDs of the non-target sequences that most likely came from another well. sequences: [(id, specimen, run, plate, place, flags, is it the
    specimen's validated main sequence, [(region, bases or an ID of them)])], all of MycoMap's with a run."""
    places, sources, held = defaultdict(set), defaultdict(set), defaultdict(set)
    right = [s for s in sequences if s[1] and s[2] and "wrong" not in s[5]]
    for _, specimen, run, plate, place, flags, main, pieces in right:
        if plate and place:
            places[run, specimen].add((plate, place))
        for region, bases in pieces:
            held[run, region, bases].add(specimen)
            if main and "contaminant" not in flags:
                sources[run, region, bases].add(specimen)
    out, is_wide = set(), {}
    for i, specimen, run, _, _, flags, _, pieces in right:
        if "contaminant" not in flags:
            continue
        for region, bases in pieces:
            key = run, region, bases
            there = {o: places[run, o] for o in sources[key]}
            if near(specimen, places[run, specimen], there):
                if key not in is_wide:
                    is_wide[key] = wide([(o, places[run, o]) for o in held[key]], there)
                if not is_wide[key]:
                    out.add(i)
    return out


def mark(path, found):
    """Adds the column to a list, or writes it anew. The list may be a hard link to another edition's, so it is replaced and not written over."""
    form = dict(delimiter="\t", quoting=csv.QUOTE_NONE, quotechar=None)
    with gzip.open(path, "rt", newline="") as f, gzip.open(f"{path}.new", "wt", newline="") as o:
        rows, out = csv.reader(f, **form), csv.writer(o, lineterminator="\n", **form)
        columns = [c for c in next(rows) if c != "likely_carryover"]
        out.writerow([*columns, "likely_carryover"])
        out.writerows([*row[:len(columns)], "yes" if row[0] in found else "no"] for row in rows)
    os.replace(f"{path}.new", path)


def main(con, own, edition):
    """`con` holds mycomap_pieces, as mycomap_source.py left it. Writes the table to specimens.sqlite (`own`), and returns how many there are."""
    vouchers = f"{edition}/vouchers/voucher_sequences.parquet"
    own.execute("create table carryover (id text primary key) without rowid")
    if not {"run_name", "record_read"} <= {c for c, in con.execute(f"select column_name from (describe select * from '{vouchers}')").fetchall()}:
        return None  # made before 2026-12-28: the next daily update adds the runs
    sequences = [(i, o, run, (plate or "").lstrip("0"), place or "", flags.lower(), main, [(r, bytes(x)) for r, x in zip(regions, ids)]) for i, o, run, plate, place, flags, main, regions, ids in con.execute(f"""
        select mm_id, observation, run_name, plate, well, flags, record_read = 'main', list(p.region), list(p.id)
          from '{vouchers}' join (select record, region, id from mycomap_pieces where open_ends = 0) p on p.record = mm_id where run_name <> '' group by all""").fetchall()]
    if os.path.exists(f"{edition}/aside.sqlite"):
        db = sqlite3.connect(f"file:{edition}/aside.sqlite?immutable=1", uri=True)
        sequences += [(i, o or "", run, (plate or "").lstrip("0"), place or "", "wrong" if relation == "was filed under" else "contaminant" if relation == "found with" else "", False,
                       [(int(p[0]), bytes.fromhex(p[1:])) for p in pieces.split()]) for i, o, run, plate, place, relation, pieces in db.execute("""
            select r.id, r.facts ->> 'observation', r.facts ->> 'run', r.facts ->> 'plate', r.facts ->> 'well', r.facts ->> 'relation', group_concat(s.region || hex(s.id), ' ')
              from record r join link l on l.record = r.number join sequence s on s.region = l.region and s.number = l.number and s.open_ends = 0 where r.facts ->> 'run' <> '' group by r.number""")]
        db.close()
    runs = runs_of((s[2], s[3], s[4], s[1]) for s in sequences if "wrong" not in s[5])
    found = carried([(i, o, runs.get(run, run), *rest) for i, o, run, *rest in sequences])
    own.executemany("insert into carryover values (?)", ((i,) for i in sorted(found)))
    for name in LISTS:
        if os.path.exists(f"{edition}/{name}"):
            mark(f"{edition}/{name}", found)
    return len(found)
