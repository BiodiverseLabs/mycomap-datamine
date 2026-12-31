"""A report for each of MycoMap.org's sequencing runs: what it added to DataMine first, and what may not belong to its specimens last.

    DATAMINE_KEY=... python run_reports.py EDITION REPORTS_DIR [--references FOLDER] [--site SITE]

Reads MycoMap.org's list of runs (docs/run-changes.md of its code) on from where it stopped, and makes the report of each run that is new, that came again,
or whose edition is a newer one, and of all runs when this program or run_report.html changed. A report is only written when something in it or its files changed. A run waits until the edition has its sequences, which is the
next daily update at the latest. New and changed runs come first, and a round stops after ten minutes: the next one goes on.

REPORTS_DIR gets reports.sqlite, which the site reads (site/server/src/reports.rs):

  run       the runs as MycoMap.org gave them last
  report    the newest report of each as JSON, as a page and as a table. `place` goes up with every one that is written, and is the cursor of the API's list

REPORTS_DIR/wells/ID is what ../../specimens/wells.py left of all the reads of a run, if they were read. Without it a report covers the saved sequences only.

A report has specimens that are public, and no people or places. Every one that is named has its observation beside the name, and the page and the table name none
that the JSON doesn't, so that MycoMap.org can leave out what became private before the report is made again. The words are the ones MycoMap.org shows:

  variant           an exact ITS1 or ITS2, whole at both ends and without mixed letters
  new               in no public sample of the edition, which leaves out what was read once in all, and in no MycoMap sequence outside the run. A copy on the
                    iNaturalist or Mushroom Observer page of a specimen of the run does not count
  first specimen    public samples have it, but no specimen outside the run
  find              DNA over 10% from the validated sequence of its specimen, in one of four groups: see `Kinds`
"""
import argparse
import collections
import csv
import datetime
import hashlib
import html
import importlib.util
import io
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import time
import traceback
import urllib.error
import urllib.parse
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)  # python -I leaves it out
import duckdb  # noqa: E402

import build  # noqa: E402
from carryover import REPEATED, leaked, near, wide  # noqa: E402
from update_specimens import samples_of  # noqa: E402
from whose import OTHER, OWN, READS, differs, kept_after_all, own_of, whose  # noqa: E402

SITE, FORMAT = "https://mycomap.org", 1
NOISY = 0.01                            # read error of a well from which on a variant needs another specimen or run to count as new (Stephen, 2026-12-28)
COPIES = "inaturalist", "mushroom_observer"  # sequences that were taken from an observation there, not read by a run
GENERA, FIRST = 12, 12
NAMED_AT_ONCE = 200                     # sequences whose tentative names are kept together, so that a job that is stopped loses little of its work
ROUND = 10 * 60                         # seconds after which the rest waits for the next round, so that a new run needn't wait for all others
GROUPS = ("likely_carryover", "possible_stray", "in_many_wells", "found_with")  # a find whose ITS1 and ITS2 differ gets the first of these
SCHEMA = """
create table if not exists about (after text, said text);
create table if not exists run (id integer primary key, entry text, made_from text);
create table if not exists report (place integer primary key autoincrement, run integer unique, version int, made text, report text, page text, finds text);
"""
LISTS = "plate well specimen validated_name mm in_trash reads kind tentative_name region dm percent_different came_from".split()

Piece = collections.namedtuple("Piece", "id bases")


# ------------------------------------------------------------------------------------------------ what the edition has

class Edition:
    def __init__(self, folder):
        self.folder = os.path.realpath(folder)
        with open(f"{folder}/manifest.json") as f:
            manifest = json.load(f)
        self.name, self.date = manifest["edition"], manifest.get("specimens", "")
        self.samples, self.own = samples_of(self.folder), self.open("specimens.sqlite")
        self.aside = self.open("aside.sqlite") if os.path.exists(f"{folder}/aside.sqlite") else None
        self.reads = self.open("reads.sqlite") if os.path.exists(f"{folder}/reads.sqlite") else None
        columns = "mm_id, observation, flags, record_read, coalesce(record_name, name), reads_in_consensus, method"
        self.about = {i: dict(specimen=o or i, flags=f.lower(), main=read == "main", second=read == "second", name=name or "", reads=int(n) if (n or "").isdigit() else None, copy=method in COPIES)
                      for i, o, f, read, name, n, method in duckdb.execute(f"select {columns} from '{folder}/vouchers/voucher_sequences.parquet'").fetchall()}
        self.links_aside = None
        self.by_specimen = collections.defaultdict(list)
        for i, a in self.about.items():
            self.by_specimen[a["specimen"]].append(i)

    def open(self, name):
        return sqlite3.connect(f"file:{self.folder}/{name}?immutable=1", uri=True)

    def whole(self, name, region, numbers):
        """{number: Piece} of those in a search file that are whole at both ends."""
        found, wanted = {}, set(numbers)
        with subprocess.Popen([build.prepare_vouchers.TOOL, "list", f"{self.folder}/{name}.{region}.seg"], stdout=subprocess.PIPE, text=True) as listed:
            for line in listed.stdout:
                number, open_ends, bases = line.rstrip("\n").split("\t")
                if open_ends == "0" and int(number) in wanted:
                    found[int(number)] = Piece(hashlib.sha256(bases.encode()).hexdigest(), bases)
        if listed.returncode:
            raise OSError(f"{name}.{region}.seg can't be read")
        return found

    def pieces(self, sequences, aside=False):
        """{MM number: {region: Piece}} of their whole pieces."""
        db, name = (self.aside, "aside") if aside else (self.own, "vouchers")
        held, out = collections.defaultdict(list), collections.defaultdict(dict)
        if aside and self.links_aside is None:  # aside.sqlite has no index to find the links of a record by
            self.links_aside = collections.defaultdict(list)
            for i, *link in db.execute("select r.id, l.region, l.number from link l join record r on r.number = l.record") if db else ():
                self.links_aside[i].append(link)
        for i in sequences:
            for region, number in self.links_aside.get(i, ()) if aside else db.execute("select l.region, l.number from record r join link l on l.record = r.number where r.id = ?", (i,)):
                held[region].append((number, i))
        for region, r in build.REGIONS.items():
            whole = self.whole(name, region, {n for n, _ in held[r]}) if held[r] else {}
            for number, i in held[r]:
                if number in whole:
                    out[i][region] = whole[number]
        return out

    def elsewhere(self, region, sid, run, specimens):
        """The MycoMap sequences outside a run that hold this one, but for those filed on the wrong specimen, and for what iNaturalist or Mushroom Observer
        says of the run's own specimens: that is most often a copy of what the run read."""
        found = self.own.execute(f"""select r.id from sequence s join link l on l.region = s.region and l.number = s.number join record r on r.number = l.record
            where s.id = ? and s.region = ? and s.collection = {build.VOUCHERS} and s.open_ends = 0""", (bytes.fromhex(sid), build.REGIONS[region]))
        return {i for i, in found if i in self.about and i not in run and "wrong" not in self.about[i]["flags"] and not (self.about[i]["copy"] and self.about[i]["specimen"] in specimens)}

    def public(self, region, sid):
        """(samples, studies) that have it. One that the summary doesn't list is in a single sample."""
        r = build.REGIONS[region]
        found = self.samples.execute(f"select number from sequence where id = ? and region = ? and collection = {build.SAMPLES} and open_ends = 0", (bytes.fromhex(sid), r)).fetchone()
        return found and (self.samples.execute("select samples, studies from summary where region = ? and number = ?", (r, found[0])).fetchone() or (1, 1))

    def has_page(self, region, sid):
        key = bytes.fromhex(sid), build.REGIONS[region]
        return any(db and db.execute("select 1 from sequence where id = ? and region = ? limit 1", key).fetchone() for db in (self.own, self.aside, self.reads, self.samples))


    def in_other_reads(self, region, sid, run):
        """Whether the reads of another run have it."""
        return self.reads is not None and self.reads.execute("""select 1 from sequence s join find f on f.region = s.region and f.number = s.number join well w on w.number = f.well join run r on r.number = w.run
            where s.id = ? and s.region = ? and r.name <> ? limit 1""", (bytes.fromhex(sid), build.REGIONS[region], run)).fetchone() is not None


def closest_names(references, db=None):
    """A function that gives tentative names, {(region, bases): name}. Without the references nothing is named. Naming takes most of the time of a report, so
    `db` keeps the names for the next one, until the references or the way of naming change."""
    root = os.path.join(HERE, "..", "..")
    root = root if os.path.exists(f"{root}/uploads/names.py") else os.path.join(HERE, "..")  # a release has the folders side by side
    if not references or not os.path.exists(f"{references}/u.tsv.gz"):
        return lambda asked: {}
    spec = importlib.util.spec_from_file_location("closest", f"{root}/uploads/names.py")  # this folder has another names.py
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    known = module.References(references, f"{root}/search/target/release/near")
    db = db or sqlite3.connect(":memory:")
    db.execute("create table if not exists name (region text, id text, name text, made_with text, primary key (region, id)) without rowid")
    with open(module.__file__, "rb") as f:
        source = hashlib.sha256(f.read()).hexdigest()
    files = sorted((e.name, e.stat().st_size, int(e.stat().st_mtime)) for e in os.scandir(references))
    made_with = hashlib.sha256(json.dumps([source, files]).encode()).hexdigest()
    with db:
        db.execute("delete from name where made_with <> ?", (made_with,))
    kept = lambda key: db.execute("select name from name where region = ? and id = ?", (key[0], hashlib.sha256(key[1].encode()).hexdigest())).fetchone()

    def named(asked):
        have = {key: found[0] for key in asked if (found := kept(key))}
        left = sorted(key for key in asked if key not in have)
        for i in range(0, len(left), NAMED_AT_ONCE):
            new = name(set(left[i:i + NAMED_AT_ONCE]))
            with db:
                db.executemany("insert or replace into name values (?, ?, ?, ?)", [(r, hashlib.sha256(s.encode()).hexdigest(), n, made_with) for (r, s), n in new.items()])
            have |= new
        return have

    def name(asked):
        out = {}
        for region in build.REGIONS:
            some = sorted({s for r, s in asked if r == region})
            found = known.matches({str(n): s for n, s in enumerate(some)}, region) if some else {}
            out |= {(region, s): module.name(found.get(str(n), []))[0] or None for n, s in enumerate(some)}
        return out
    return named


# ------------------------------------------------------------------------------------------------ the report of a run

def dm(sid):
    return f"DM{sid[:12].upper()}"


def wells_of(entry):
    """(plate, well, observation, public sequences, sequences in the Trash) of each open well, and last of those that no well is known of."""
    ids = lambda xs: [f"MM{int(i)}" for i in xs or ()]
    for w in entry["wells"]:
        if w.get("sequences") or w.get("trashed"):
            yield int(w["plate"]), w["well"], w.get("observation"), ids(w.get("sequences")), ids(w.get("trashed"))
    yield None, None, None, ids(entry.get("unplaced_sequences")), []


class Kinds:
    """Says for DNA that isn't the specimen's where else in the run it is. It may be in several wells, each held by a specimen.

      likely_carryover    exactly the validated sequence of a specimen that shares the plate, or the place on another plate, or by the raw reads far more common in the well
                          at that place, validated or not (`leaked` in carryover.py)
      in_many_wells       in at least 3 wells that carryover can't explain, and more of those than of others
      possible_stray      the main DNA of another well, that shares neither or has no validated sequence like it
      found_with          no other well of the run has it as its main DNA
    """
    def __init__(self, places):
        self.sources = {}                # (specimen, region, bases): the MM number of a validated sequence
        self.places, self.validated, self.main, self.held = places, *(collections.defaultdict(set) for _ in range(3))

    def of(self, region, bases, specimen):
        key, places = (region, bases), self.places
        held, validated, main = ([(o, places[o]) for o in self.held[key]], {o: places[o] for o in self.validated[key]}, self.main[key] | self.validated[key])
        if near(specimen, places[specimen], validated) and not wide(held, validated):
            return "likely_carryover"
        return "in_many_wells" if wide(held, {o: places[o] for o in main}) else "possible_stray" if main - {specimen} else "found_with"

    def came_from(self, region, bases, specimen):
        """The wells that likely carryover can have come from: (specimen, its MM number, plate, well)."""
        at = self.places[specimen]
        return {(o, self.sources[o, region, bases], *place) for o in self.validated[region, bases] - {specimen} for place in self.places[o] if near(specimen, at, {o: {place}})}


def places_in(folder, place_of, owner):
    """{well of the reads: its (plate, well) on MycoMap.org}. An old run that was read before it was listed there has only the numbers of its places, which some plates
    count the other way, so its wells are known by their sequences, or else by their specimen if that has one well."""
    with open(f"{folder}/wells.json") as f:
        wells = json.load(f)["wells"]
    of = collections.defaultdict(set)
    for place, specimen in owner.items():
        of[specimen].add(place)
    out = {}
    for w in wells:
        there = {(int(w["plate"]), w["position"])} if re.fullmatch(r"[A-H]\d\d", w["position"]) else {place_of[f"MM{i}"] for i in w["sequences"] if f"MM{i}" in place_of} or of.get(w["observation"], set())
        if len(there) == 1:
            out[w["well"]] = there.pop()
    return out


def raw_finds(folder, place_of, owner):
    """What all reads of the wells gave: the finds that cleaning kept, as (plate, well, region, bases, reads, whose, in the consensus), {(plate, well): the links of its reads},
    and the (plate, well, region) with noisy reads.
    The run may have changed since. `make` leaves out the wells that are not open any more."""
    if not folder or not os.path.exists(f"{folder}/finds.parquet"):
        return None, {}, set()
    at = places_in(folder, place_of, owner)
    finds = duckdb.execute(f"select well, region, sequence, {READS} n, belongs, in_consensus, standing from '{folder}/finds.parquet' where standing in ('kept', 'doubtful') order by n desc, sequence").fetchall()
    alone = kept_after_all(duckdb, folder)
    finds = [f[:-1] for f in finds if f[-1] == "kept" or f[:3] in alone]
    links = collections.defaultdict(list)
    for well, *pair in duckdb.execute(f"select well, its1, its2 from '{folder}/links.parquet' order by reads desc, its1, its2").fetchall():
        if well in at:
            links[at[well]].append(tuple(pair))
    noisy = {(*at[well], region) for well, *errors in duckdb.execute(f"select well, its1_error, its2_error from '{folder}/wells.parquet'").fetchall() if well in at
             for region, error in zip(build.REGIONS, errors) if (error or 0) > NOISY}
    return [(*at[well], *rest) for well, *rest in finds if well in at], links, noisy


def make(entry, edition, named, folder=None):
    """The report, without `made`."""
    wells = list(wells_of(entry))
    # The list is newer than the edition: what was moved to the Trash or taken away since is left out until the next one.
    place_of = {i: (plate, well) for plate, well, _, public, trashed in wells for i in public + trashed}
    public = [i for *_, ids, _ in wells for i in ids if i in edition.about and "wrong" not in edition.about[i]["flags"]]
    trashed = [i for *_, ids in wells for i in ids if i not in edition.about]
    run = set(public)
    specimen_at = {i: edition.about[i]["specimen"] for i in public}
    pieces = edition.pieces(public)
    specimens = set(specimen_at.values())
    places = collections.defaultdict(set)
    for plate, well, observation, ids, _ in wells:
        for specimen in {observation} | {specimen_at.get(i) for i in ids} if plate else ():
            if specimen:
                places[specimen].add((str(plate), well))

    # What the run added
    counted = {(region, p.id): p.bases for i in public for region, p in pieces.get(i, {}).items() if re.fullmatch("[ACGT]+", p.bases)}
    has = collections.defaultdict(set)
    for i in public:
        for region, p in pieces.get(i, {}).items():
            if (region, p.id) in counted:
                has[region, p.id].add(i)

    def standing(region, sid):
        others, samples = edition.elsewhere(region, sid, run, specimens), edition.public(region, sid)
        return ("known" if others else "first_specimen") if samples else "specimens_only" if others else "new"
    stands = {key: standing(*key) for key in counted}
    of = lambda kind, region=None: [k for k, s in stands.items() if s == kind and region in (None, k[0])]
    who = lambda key: {specimen_at[i] for i in has[key]}
    pair = lambda i: tuple(pieces[i][r].id for r in build.REGIONS) if all((r, pieces.get(i, {}).get(r, Piece("", "")).id) in counted for r in build.REGIONS) else None
    links = {p: i for i in public if (p := pair(i))}
    linked = lambda p: edition.elsewhere("ITS1", p[0], run, specimens) & edition.elsewhere("ITS2", p[1], run, specimens)
    totals = {"specimens": len(specimens), "variants": len(counted), **{f"variants_{k}": len(of(k)) for k in ("new", "first_specimen", "specimens_only", "known")},
              "variants_new_in_2_specimens": sum(len(who(k)) > 1 for k in of("new")), "specimens_with_new": len({s for k in of("new") for s in who(k)}),
              "by_region": {r: {"variants": sum(k[0] == r for k in counted), "variants_new": len(of("new", r))} for r in build.REGIONS},
              "links": len(links), "links_new": sum(not linked(p) for p in links), "raw_variants": None, "raw_variants_new": None, "raw_variants_unconfirmed": None}

    # The specimens' validated sequences: a main one, and often a second one. They may be of another run.
    owner = {w[:2]: w[2] for w in wells if w[2]}
    filed = {i: specimen_at.get(i) or owner.get(place_of[i]) for i in public + trashed}
    validated = {i: s for s in set(filed.values()) | set(owner.values()) if s for i in edition.by_specimen.get(s, ()) if (edition.about[i]["main"] or edition.about[i]["second"]) and not re.search("contaminant|wrong", edition.about[i]["flags"])}
    held = collections.defaultdict(lambda: (set(), set()))
    for i, found in edition.pieces(validated).items():
        for region, p in found.items():
            held[validated[i], region][not edition.about[i]["main"]].add(p.bases)
    own = collections.defaultdict(set, {key: own_of(*h) for key, h in held.items()})
    named_well = lambda i: not edition.about[i]["flags"] and edition.about[i]["name"] not in ("", "Fungi")
    good = lambda i: named_well(i) and (edition.about[i]["main"] or edition.about[i]["second"])
    names = {k: {edition.about[i]["name"] for i in has[k] if good(i)} for k in counted}
    # A genus also gets what else was read of its specimens' own DNA. What is far from the validated sequence may be another organism's.
    told = {s: edition.about[i]["name"] for i, s in validated.items() if edition.about[i]["main"] and named_well(i)}
    near_own = lambda i, k: (d := differs(counted[k], own[specimen_at[i], k[0]])) is not None and d <= OWN
    genera = collections.defaultdict(set)
    for key in counted:
        for i in has[key]:
            if good(i) or not edition.about[i]["flags"] and specimen_at[i] in told and near_own(i, key):
                genera[told.get(specimen_at[i], edition.about[i]["name"]).split()[0]].add(key)
    genera_new = sorted(({"genus": g, "variants_new": sum(stands[k] == "new" for k in keys), "variants": len(keys)} for g, keys in genera.items()), key=lambda g: (-g["variants_new"], g["genus"]))
    first = []
    for region, sid in of("first_specimen"):
        if len(names[region, sid]) == 1:
            samples, studies = edition.public(region, sid)
            first.append({"name": min(names[region, sid]), "region": region, "dm": dm(sid), "studies": studies, "samples": samples, "has_page": edition.has_page(region, sid), "observations": sorted(who((region, sid)))})
    first.sort(key=lambda f: (-f["studies"], -f["samples"], f["dm"]))

    # What else is in its wells
    kinds = Kinds(places)
    for i in public:
        for region, p in pieces.get(i, {}).items():
            kinds.held[region, p.bases].add(specimen_at[i])
            if edition.about[i]["main"] and "contaminant" not in edition.about[i]["flags"]:
                kinds.validated[region, p.bases].add(specimen_at[i])
                kinds.sources[specimen_at[i], region, p.bases] = i
    aside = edition.pieces(trashed, aside=True)
    said = {i: json.loads(f) for i in trashed for f, in edition.aside.execute("select facts from record where id = ?", (i,))} if edition.aside else {}
    found = []                          # (specimen, place, mm, reads, [(region, bases)])
    for i in public + [i for i in trashed if said.get(i, {}).get("relation") not in (None, "was filed under")]:
        specimen, far = filed[i], []
        for region, p in (pieces if i in run else aside).get(i, {}).items():
            if specimen and (d := differs(p.bases, own[specimen, region])) is not None and d > OTHER:
                far.append((region, p.bases))
                kinds.held[region, p.bases].add(specimen)
        if far:
            found.append((specimen, place_of[i], i, edition.about[i]["reads"] if i in run else said[i].get("reads"), far))
    raw, links_of, noisy = raw_finds(folder, place_of, owner)
    if raw is not None:
        # Whose each is, by the validated sequences of today. Many specimens are validated after their reads were cleaned.
        raw = [(plate, well, region, s, reads, whose(s, own[owner.get((plate, well)), region]), seen) for plate, well, region, s, reads, _, seen in raw]
        found = with_raw(found, raw, links_of, owner, kinds, own)
        more = collections.defaultdict(set)
        for plate, well, region, s, _, belongs, seen in raw:
            if belongs == "own" and not seen and (plate, well) in owner:
                more[region, hashlib.sha256(s.encode()).hexdigest()].add((owner[plate, well], (plate, well, region) in noisy))
        more = {k: v for k, v in more.items() if k not in counted}
        fresh = [k for k in more if standing(*k) == "new"]
        # Noisy reads make errors that look like variants, so one specimen of one run is not enough there.
        unsure = [k for k in fresh if all(rough for _, rough in more[k]) and len({o for o, _ in more[k]}) == 1 and not edition.in_other_reads(*k, entry["name"])]
        totals |= {"raw_variants": len(more), "raw_variants_new": len(fresh) - len(unsure), "raw_variants_unconfirmed": len(unsure)}
    else:
        # The saved sequence with the most reads stands for a specimen's main DNA, beside the validated one.
        for specimen in specimens:
            held = [i for i in edition.by_specimen[specimen] if i in run and i in pieces]
            if held:
                for region, p in pieces[max(held, key=lambda i: (edition.about[i]["reads"] or 0, i))].items():
                    kinds.main[region, p.bases].add(specimen)
    called = named({key for *_, far in found for key in far})
    leaks = raw_leaks(folder, place_of, owner)
    finds = [described(f, edition, kinds, own, called, leaks, owner) for f in found]
    finds.sort(key=lambda f: (f["plate"] is None, f["plate"] or 0, f["well"] or "", -(f["reads"] or 0), f["variants"][0]["dm"]))
    group = lambda g: {"finds": sum(f["group"] == g for f in finds), "specimens": len({f["observation"] for f in finds if f["group"] == g})}
    on = lambda plate: {g: sum(f["plate"] == plate and f["group"] == g for f in finds) for g in reversed(GROUPS)}
    return {"format": FORMAT, "run": {"id": entry["id"], "name": entry["name"], "version": entry["version"]}, "edition": edition.name, "covers": "saved_sequences" if raw is None else "whole_wells",
            "totals": totals, "genera_new": [g for g in genera_new if g["variants_new"]][:GENERA], "first_specimen": first[:FIRST],
            "other_dna": {g: group(g) for g in ("found_with", "in_many_wells", "possible_stray")}, "likely_carryover": group("likely_carryover"),
            "plates": [{"plate": p, **on(p)} for p in sorted({w["plate"] for w in entry["wells"]})], "finds": finds}


def raw_leaks(folder, place_of, owner):
    """{((plate, well), (region, bases)): the (plate, well) that the reads came from}, by all reads of the run."""
    if not folder or not os.path.exists(f"{folder}/finds.parquet"):
        return {}
    at, held = places_in(folder, place_of, owner), collections.defaultdict(list)
    for well, region, s, reads in duckdb.execute(f"select well, region, sequence, {READS} n from '{folder}/finds.parquet' where n > 0 and (n >= {REPEATED} or standing <> 'few')").fetchall():
        if well in at:
            held[region, s].append((at[well], *at[well], reads))
    return leaked(held)


def with_raw(saved, raw, links_of, owner, kinds, own):
    """The finds of all reads. A saved sequence that they have too is the same find, and one that they lack is kept beside them. An ITS1 and an ITS2 are one
    find if a read holds both."""
    for plate, well, region, bases, _, belongs, _ in raw:
        if specimen := owner.get((plate, well)):
            if belongs != "own":
                kinds.held[region, bases].add(specimen)
    top = {}
    for plate, well, region, bases, *_ in raw:
        top.setdefault((plate, well, region), bases)
    for (plate, well, region), bases in top.items():
        if specimen := owner.get((plate, well)):
            kinds.main[region, bases].add(specimen)
    far = collections.defaultdict(dict)
    for plate, well, region, bases, reads, belongs, _ in raw:
        if belongs == "other" and (plate, well) in owner:
            far[plate, well][region, bases] = reads
    out, used = [], set()
    for specimen, place, mm, reads, held in saved:
        there = [k for k in held if k in far.get(place, {})]
        used |= {(place, k) for k in there}
        out.append((specimen, place, mm, max([far[place][k] for k in there], default=reads), held))
    for place, held in far.items():
        left = [k for k in held if (place, k) not in used]
        for one, two in links_of.get(place, ()):
            if ("ITS1", one) in left and ("ITS2", two) in left:
                both = [("ITS1", one), ("ITS2", two)]
                left = [k for k in left if k not in both]
                out.append((owner[place], place, None, max(held[k] for k in both), both))
        out += [(owner[place], place, None, held[k], [k]) for k in left]
    return out


def described(found, edition, kinds, own, called, leaks=None, owner=None):
    """`leaks` is what raw_leaks gives, and `owner` the specimen of each (plate, well)."""
    specimen, (plate, well), mm, reads, far = found
    sources = {leaks[(plate, well), k] for k in far if ((plate, well), k) in leaks} if leaks else set()
    group = "likely_carryover" if sources else min((kinds.of(*k, specimen) for k in far), key=GROUPS.index)
    main = next((edition.about[i]["name"] for i in edition.by_specimen.get(specimen, ()) if edition.about[i]["main"] and "wrong" not in edition.about[i]["flags"]), None)
    sid = lambda bases: hashlib.sha256(bases.encode()).hexdigest()
    out = {"plate": plate, "well": well, "observation": specimen, "specimen_name": main or None, "mm": mm, "in_trash": bool(mm) and mm not in edition.about, "reads": reads, "group": group,
           "tentative_name": next((called[k] for k in sorted(far) if called.get(k)), None),
           "variants": [{"region": r, "dm": dm(sid(s)), "percent_different": round(100 * differs(s, own[specimen, r]), 1), "has_page": edition.has_page(r, sid(s))} for r, s in sorted(far)]}
    if group == "likely_carryover":
        name = lambda o: next((edition.about[i]["name"] for i in edition.by_specimen[o] if edition.about[i]["main"]), None)
        came = {(int(p), w): (o, i) for k in sorted(far) for o, i, p, w in sorted(kinds.came_from(*k, specimen))}
        # A well that is known only by its reads may have no validated sequence like it, and then no MM number stands for it.
        came = {at: (owner[at], None) for at in sources if (owner or {}).get(at) in kinds.places} | came
        out["came_from"] = [{"plate": p, "well": w, "name": name(o), "observation": o, "mm": i} for (p, w), (o, i) in sorted(came.items())]
    return out


# ------------------------------------------------------------------------------------------------ files

def kind_of(find):
    """The kind of a find in words, as Stephen chose them for likely_carryover on 2026-12-28. run_report.html says the same."""
    if find["group"] != "likely_carryover":
        return find["group"].replace("_", " ")
    plates = {c["plate"] == find["plate"] for c in find.get("came_from", ()) if None not in (c["plate"], find["plate"])}
    return "likely from another well" + {(): "", (True,): " of the same plate", (False,): " of a different plate"}.get(tuple(plates), " of the same plate or of a different plate")


def table(report):
    """The finds as a table for spreadsheets: a line for each ITS1 and ITS2. A cell never starts a formula."""
    out = io.StringIO()
    lines = csv.writer(out, lineterminator="\r\n")
    lines.writerow(LISTS)
    safe = lambda x: "" if x is None else f"'{x}" if isinstance(x, str) and x.startswith(tuple("=+-@\t\r")) else x
    for f in report["finds"]:
        came = "; ".join(f"plate {c['plate']} {c['well']} {c['name'] or ''}".strip() for c in f.get("came_from", ()))
        for v in f["variants"]:
            lines.writerow(map(safe, (f["plate"], f["well"], f["observation"], f["specimen_name"], f["mm"], "yes" if f["in_trash"] else "no", f["reads"], kind_of(f),
                                      f["tentative_name"], v["region"], v["dm"], v["percent_different"], came)))
    return out.getvalue()


def page(report):
    with open(f"{HERE}/run_report.html", encoding="utf-8") as f:
        text = f.read()
    return text.replace("{{title}}", html.escape(report["run"]["name"])).replace("{{data}}", json.dumps(report, ensure_ascii=False, separators=(",", ":")).replace("<", "\\u003c"))


# ------------------------------------------------------------------------------------------------ the list of runs

def ask(site, key, after):
    request = urllib.request.Request(f"{site}/api/runs/changes?" + urllib.parse.urlencode({"after": after, "limit": 5}), headers={"User-Agent": "datamine-server", "X-DataMine-Key": key, "Accept": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=120) as r:
            return json.load(r), None
    except urllib.error.HTTPError as e:
        if e.code == 410:
            return "start over", None
        if e.code in (404, 429, 500, 502, 503, 504):
            return None, "MycoMap.org's list of runs is not ready"
        sys.exit(f"MycoMap.org refused to give its list of runs: status {e.code}")
    except (OSError, ValueError):
        return None, "MycoMap.org does not answer"


def read_list(db, site, key):
    """Reads the list to its end, keeping each page with the place it goes up to."""
    again = False
    while True:
        answer, why = ask(site, key, db.execute("select after from about").fetchone()[0])
        if answer is None:
            return why
        if answer == "start over":
            if again:
                return "MycoMap.org's list of runs can't be read from its start"
            again = True
            with db:
                db.execute("update about set after = '0'")
            continue
        with db:
            for run in answer["runs"]:
                # What is private or gone now must leave at once, so nothing of an earlier version is kept to fall back on.
                db.execute("insert into run values (?, ?, null) on conflict (id) do update set entry = excluded.entry, made_from = null", (int(run["id"]), json.dumps(run)))
            db.execute("update about set after = ?", (str(answer["next"]),))
        if not answer["more"]:
            return "following MycoMap.org's list of runs"


def ready(entry, edition):
    """Whether the edition has the run: its files are of a later day than the run, or lack almost none of its sequences."""
    ids = [i for *_, public, _ in wells_of(entry) for i in public]
    return edition.date > entry.get("changed_at", "")[:10] or sum(i not in edition.about for i in ids) <= 0.02 * len(ids)


def write(db, run, version, report):
    """Keeps a report if it, its page or its table says something new. Returns whether it did."""
    same = lambda r: {k: v for k, v in r.items() if k not in ("made", "edition")}
    was = db.execute("select report, page, finds from report where run = ?", (run,)).fetchone()
    if was and same(old := json.loads(was[0])) == same(report) and (report.get("removed") or (page(old), table(old)) == was[1:]):
        return False
    now = datetime.datetime.now(datetime.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    report = {**dict(list(report.items())[:2]), "made": now, **report}
    gone = report.get("removed")
    db.execute("delete from report where run = ?", (run,))
    db.execute("insert into report (run, version, made, report, page, finds) values (?, ?, ?, ?, ?, ?)",
               (run, version, now, json.dumps(report, ensure_ascii=False, separators=(",", ":")), None if gone else page(report), None if gone else table(report)))
    return True


def main(folder, reports, references=None, site=SITE, hold=()):
    db = sqlite3.connect(f"{reports}/reports.sqlite")
    db.execute("pragma busy_timeout = 10000")
    db.executescript(SCHEMA)
    if not db.execute("select 1 from about").fetchone():
        db.execute("insert into about values ('0', '')")
        db.commit()
    says = read_list(db, site, os.environ.get("DATAMINE_KEY", ""))
    edition_id = os.path.basename(os.path.realpath(folder))
    # A run that was read before MycoMap.org listed it has its name there (specimen_reads.cleaned).
    whole = lambda run, entry: next((f for f in (f"{reports}/wells/{run}", f"{reports}/wells/{os.path.basename(entry.get('name') or str(run))}") if os.path.exists(f"{f}/finds.parquet")), "")
    program = hashlib.sha256(b"".join(open(f"{HERE}/{name}", "rb").read() for name in ("run_reports.py", "run_report.html"))).hexdigest()[:12]
    waiting = []
    for run, entry, made_from in db.execute("select id, entry, made_from from run order by id").fetchall():
        entry = json.loads(entry)
        done = f"{edition_id} {program} {entry['version']} {whole(run, entry) and os.path.getmtime(whole(run, entry) + '/finds.parquet')}"
        # A held run gets no report, and keeps the one it has until MycoMap.org changes the run: something in it may be private now.
        if {str(run), os.path.basename(entry.get("name") or "")} & set(hold) and ((made_from or "").split(" ")[2:] == done.split(" ")[2:] or not db.execute("select 1 from report where run = ?", (run,)).fetchone()):
            continue
        if made_from != done:
            waiting.append((run, entry, done, (made_from or "").split(" ")[2:] == done.split(" ")[2:]))
    # First the runs that are new, changed or were read since. Those that only a newer edition or program makes again come after.
    waiting.sort(key=lambda w: w[3])
    if waiting:
        edition, named, failed = Edition(folder), closest_names(references, db), []
        began = time.monotonic()
        for run, entry, done, _ in waiting:
            if time.monotonic() - began > ROUND:
                break
            gone = entry.get("removed")
            if gone:
                shutil.rmtree(f"{reports}/wells/{run}", ignore_errors=True)
            if gone or not any(public for *_, public, _ in wells_of(entry)):  # nothing of it is public any more
                had = db.execute("select 1 from report where run = ?", (run,)).fetchone()
                report = had and {"format": FORMAT, "run": {"id": run, "version": entry["version"]}, "removed": True}
            elif ready(entry, edition):
                try:
                    report = make(entry, edition, named, whole(run, entry))
                except Exception:  # the other runs still get theirs, and this one is tried again next time
                    traceback.print_exc()
                    failed.append(run)
                    was = db.execute("select version from report where run = ?", (run,)).fetchone()
                    if was and was[0] != entry["version"]:  # it may show what is private now
                        with db:
                            write(db, run, entry["version"], {"format": FORMAT, "run": {"id": run, "version": entry["version"]}, "removed": True})
                    continue
            else:
                continue
            with db:
                if report and write(db, run, entry["version"], report):
                    print(f"report of run {run} {'taken back' if report.get('removed') else 'made'}")
                db.execute("update run set made_from = ? where id = ?", (done, run))
    if says != db.execute("select said from about").fetchone()[0]:
        print(says)
        with db:
            db.execute("update about set said = ?", (says,))
    db.close()
    if waiting and failed:
        sys.exit(f"no report could be made of the runs {', '.join(map(str, failed))}")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("edition")
    p.add_argument("reports")
    p.add_argument("--references")
    p.add_argument("--hold", default="", help="numbers or names of runs that get no report for now, with commas between them")
    p.add_argument("--site", default=SITE)
    a = p.parse_args()
    main(a.edition, a.reports, a.references, a.site, [r for r in a.hold.split(",") if r])
