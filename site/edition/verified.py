"""Marks what repeats among MycoMap's sequenced specimens (Stephen, 2026-12-28). Used by update_specimens.py, after carryover.py.

  dominant               the variant that most reads of a specimen have, for ITS1 and ITS2 each. A second one with at least NEARLY of its reads is dominant
                         too: of 28 such specimens that were sequenced twice, the order turned around in half, and of 32 others in none
  verified secondary     another variant of the specimen itself, exactly the same in another specimen, or in another run of this one. Up to OWN from the validated
                         sequence it is the specimen's own. Up to OTHER it may be, so there it doesn't count where a well nearby or another species has it as its dominant one
  distinct               said of a verified secondary variant that is a type of its own, not a small change of the dominant one: at least DISTINCT percent, by adjusted
                         identity, from each dominant variant and from each verified one that is closer than that to a dominant one (Stephen, 2026-12-28). There is no
                         gap at that distance: over half of the secondary variants differ only in the length of a run of one base, and the farther, the fewer. Not said
                         where a well nearby or another species has it as its dominant one, so the second parent of a hybrid can be missed, nor beyond OTHER, where a
                         record with several validated sequences holds several organisms
  verified non-target    DNA of something else, exactly the same in two or more specimens of one species. It says nothing about why it is there: a mold that is
                         in hundreds of species gets it too, so `other_species` and `general` go with it
  second copy or relative  the same, but it may be the species' own: it is less than FAR from the validated sequence and no other species' validated DNA, or most of it
                         was read in one piece with the specimen's own ITS1 or ITS2. Some species, such as of Laetiporus, have ITS copies that differ that much.
                         Among what repeats, few differ by 30 to 35%, and the two groups on either side are clear (measured 2026-12-28)

A sequence of another specimen counts only where it can't have come from the same well: from another run, or from a well of this run that shares neither
the plate nor the place on another plate. All matches are exact, whole ITS1 or ITS2, without mixed letters. What isn't verified is "not yet repeated", not wrong.

The sequences are the public ones that MycoMap.org saved, and of the runs whose reads were cleaned (reads.sqlite) also those that cleaning kept. What is in the
Trash proves nothing here, nor do copies on iNaturalist and Mushroom Observer, and linked observations there are one specimen. Only specimens on a validated record count, for each
of these (Stephen, 2026-12-28), and not every one that carries the name.

Writes to specimens.sqlite:

  tag         for a saved sequence, by its MM number: its tag, and for its ITS1 and its ITS2 the tag, the DM number and in how many validated specimens it is: as
              their own variant, or for a non-target in those of `species`
  variant     each dominant or verified secondary variant of each specimen, by its DM number. from_dominant: percent from the closest dominant one, by adjusted identity
  beside      how many percent a verified secondary variant is from a dominant one, for each two that a specimen has together
  other_dna   each DNA of something else that any specimen has, and in how many specimens and species it is
  other_find  the specimens that have it, with their runs and wells: [[run, [[plate, place], ...]], ...]. differs: from the validated sequence.
              joined: a saved sequence of it also has the specimen's own ITS1 or ITS2. from_reads: the cleaned reads show it too
  other_pair  an ITS1 and an ITS2 of something else that were read in one piece, and in how many specimens

  specimen_name  each specimen that counts, with the name of its validated record. A sequence can still carry another

and downloads/mycomap-verified.tsv.gz and mycomap-non-targets.tsv.gz. A species here is the validated name of the day, with its varieties, forms and
codes, as on MycoMap.org's species pages (species_of). The site counts anew for the sequences that MycoMap.org
says a species has (site/server/src/edition/verified.rs), by the same rule.
"""
import csv
import gzip
import json
import math
import os
import re
import sqlite3
import subprocess
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from itertools import combinations, groupby, product

import edlib

import build
from carryover import near, runs_of

NEARLY = 0.8
ENOUGH = 10                             # reads of the commonest variant from which on the cleaned reads say which is dominant; below it the saved sequences do
OWN, OTHER = 0.03, 0.10                 # as in ../../specimens/wells.py
FAR = 0.35
DISTINCT = 1.5
CHANCE = 0.001                          # a non-target at least this likely to be in as many specimens of the species by chance is `general`
COPIES = "('inaturalist', 'mushroom_observer')"  # taken from an observation there, not read by a run
MIXED = [(letter, base) for letter, bases in dict(R="AG", Y="CT", S="CG", W="AT", K="GT", M="AC", B="CGT", D="AGT", H="ACT", V="ACG", N="ACGT").items() for base in bases]
SECOND = "second copy or relative"
MADE = ("downloads/mycomap-verified.tsv.gz", "downloads/mycomap-non-targets.tsv.gz")
SCHEMA = """
create table tag (id text primary key, specimen text, species text, tag text, its1 text, id1 blob, specimens1 int, from_dominant1 real, distinct1 int, its2 text, id2 blob, specimens2 int, from_dominant2 real, distinct2 int) without rowid;
create table variant (region int, id blob, specimen text, tag text, reads int, share real, from_reads int, other_specimens int, other_runs int, from_dominant real, is_distinct int, primary key (region, id, specimen)) without rowid;
create index variant_specimen on variant (specimen);
create table beside (region int, id blob, dominant blob, percent real, primary key (region, id, dominant)) without rowid;
create table other_dna (region int, id blob, specimens int, species int, name text, name_from text, primary key (region, id)) without rowid;
create table other_find (region int, id blob, specimen text, runs text, mm_ids text, differs real, joined int, from_reads int, primary key (region, id, specimen)) without rowid;
create index other_find_specimen on other_find (specimen);
create table other_pair (its1 blob, its2 blob, specimens int, primary key (its1, its2)) without rowid;
create index other_pair_its2 on other_pair (its2);
create table specimen_name (specimen text primary key, name text) without rowid;
create table looked_at (specimens int);
"""


def is_species(name):
    """Whether a name is a species or a provisional one, such as Mycena sp. 'IN10', and no genus or 'sp.' alone."""
    return bool(re.match(r"[A-Z][a-z-]+ (?!(?:sp|cf|aff|spp)\b)[a-z][a-z-]+", name or "") or re.match(r"[A-Z].*'[^']+'", name or ""))


def species_of(name):
    """The species whose page on MycoMap.org a name belongs to: 'Genus species' takes in varieties, forms, the name with its author, and codes built on its epithet."""
    coded = re.match(r"([A-Z][a-z-]+) (?:sp\. )?'([a-z][a-z-]+)[- ][A-Z]+\d+'", name)
    return " ".join(coded.groups()) if coded else name if "'" in name else " ".join(name.split()[:2])


def distance(a, b):
    return edlib.align(a, b, additionalEqualities=MIXED)["editDistance"] / max(len(a), len(b))


def judged(bases, validated, belongs, differs):
    """Whose DNA cleaned reads show, and how far it is from a specimen's validated sequences. Cleaning (belongs, differs) also takes a record's second read as the
    specimen's own, but in about 3,200 of 81,000 specimens that is another organism's DNA (measured 2026-12-29). What cleaning said stays only for a region of which nothing is validated."""
    if not validated:
        return belongs, differs
    differs = min(distance(bases, v) for v in validated)
    return "own" if differs <= OWN else "other" if differs > OTHER else "unclear", differs


def dominant(reads):
    """{variant: reads} -> the dominant ones, commonest first."""
    if not reads:
        return []
    top = max(reads.values())
    return [v for v, n in sorted(reads.items(), key=lambda x: (-x[1], x[0])) if n >= NEARLY * top] if top else []


def apart(a, b, places):
    """Whether two specimens have the same DNA without one well explaining it. a, b: (specimen, run)"""
    return a[0] != b[0] and (a[1] != b[1] or not a[1] or not near(a[0], places[a[1], a[0]], {b[0]: places[b[1], b[0]]}))


def by_chance(k, n, p):
    """How likely it is that k or more of n specimens have something that a share p of all has."""
    if p >= 1:
        return 1.0
    return max(0.0, 1 - sum(math.exp(math.lgamma(n + 1) - math.lgamma(i + 1) - math.lgamma(n - i + 1) + i * math.log(p) + (n - i) * math.log1p(-p)) for i in range(k)))


def repeats(specimen, runs, holders, places):
    """How many other specimens have a sequence, and how many runs of this one beyond the first. holders: {(specimen, run)}. Sanger reads have no run."""
    others = {o for o, r in holders if o != specimen and all(apart((specimen, mine), (o, r), places) for mine in runs)}
    return len(others), max(0, len({r for r in runs if r}) - 1)


def variants_of(held):
    """What one specimen's variants of one region are: {id: (tag or None, reads, share, from the cleaned reads?, runs)}.
    held: [(id, reads, run, from the cleaned reads?, mixed letters?)]. The well with the most reads decides, because reads of two wells don't add up."""
    wells = defaultdict(Counter)
    for i, n, run, cleaned, _ in held:
        wells[cleaned, run][i] += n or 0
    good = {w: c for w, c in wells.items() if not w[0] or max(c.values()) >= ENOUGH}
    if not good:
        good = wells
    best = max(sorted(good), key=lambda w: (w[0], sum(good[w].values())))
    first, total = dominant(good[best]), sum(good[best].values())
    out = {}
    for i in {h[0] for h in held}:
        runs = {run for j, _, run, _, _ in held if j == i}
        reads = good[best].get(i, 0) or max(c[i] for c in wells.values())
        out[i] = ("dominant" if i in first else None, reads, round(good[best][i] / total, 3) if total and i in good[best] else None, best[0], runs, any(m for j, *_, m in held if j == i))
    return out


def secondary(own, places, wider={}, names={}):
    """own: {(specimen, region): [(id, reads, run, cleaned, mixed)]}, wider: the same of what is OWN to OTHER from the validated sequence, names: {specimen: species}.
    The variants that are dominant or repeat: [(region, id, specimen, tag, reads, share, cleaned, other specimens, other runs, may a well nearby or another species explain it?)]"""
    holders, dominant_in, said = defaultdict(set), defaultdict(set), {key: variants_of(held) for key, held in own.items()}
    for (specimen, region), held in [*own.items(), *wider.items()]:
        for i, _, run, _, mixed in held:
            if not mixed:
                holders[region, i].add((specimen, run))
    for (specimen, region), of in said.items():
        for i, (tag, _, _, _, runs, _) in of.items():
            if tag:
                dominant_in[region, i] |= {(specimen, run) for run in runs}

    def explained(specimen, region, i, runs):
        there = {h for h in dominant_in[region, i] if h[0] != specimen}
        return any(names[o] != names.get(specimen) for o, _ in there if names.get(o)) or any(not apart((specimen, run), h, places) for run in runs for h in there)
    out = []
    for (specimen, region), of in said.items():
        for i, (tag, reads, share, cleaned, runs, mixed) in of.items():
            others, again = (0, 0) if mixed else repeats(specimen, runs, holders[region, i], places)
            if tag or others or again:
                out.append((region, i, specimen, tag or "verified secondary", reads, share, cleaned, others, again, not tag and explained(specimen, region, i, runs)))
    for (specimen, region), held in wider.items():
        for i in sorted({h[0] for h in held} - set(said.get((specimen, region), ()))):
            mine = [h for h in held if h[0] == i]
            runs = {h[2] for h in mine}
            others, again = repeats(specimen, runs, holders[region, i], places)
            if (others or again) and not explained(specimen, region, i, runs):
                out.append((region, i, specimen, "verified secondary", max(h[1] or 0 for h in mine), None, any(h[3] for h in mine), others, again, False))
    return out


def percent_apart(pairs, bases):
    """{(region, id, id): how many percent differ by adjusted identity}"""
    pairs, jobs = sorted(pairs), min(4, os.cpu_count() or 1)

    def measure(some):
        rows = "".join(f"{n}\t{bases[r, a]}\t{bases[r, b]}\n" for n, (r, a, b) in enumerate(some))
        lines = subprocess.run([build.prepare_vouchers.TOOL, "adjusted"], input=rows, capture_output=True, text=True, check=True).stdout.splitlines()
        return {some[int(n)]: 100 * int(edits) / max(1, int(scored)) for n, edits, scored, *_ in (line.split("\t") for line in lines)}
    with ThreadPoolExecutor(jobs) as pool:
        return {pair: x for part in pool.map(measure, [pairs[n::jobs] for n in range(jobs)]) for pair, x in part.items()}


def with_distances(variants, measure):
    """Puts from_dominant and is_distinct in place of the last value of what secondary() gives. measure: {(region, id, id)} -> {(region, id, id): percent}.
    Returns (variants, how far each secondary one is from each dominant one that a specimen has beside it)."""
    of = defaultdict(lambda: ([], []))
    for v in variants:
        of[v[2], v[0]][v[3] != "dominant"].append(v[1])
    first = measure({(region, i, d) for (_, region), (top, rest) in of.items() for i in rest for d in top})
    away = {(s, region, i): min(first[region, i, d] for d in top) for (s, region), (top, rest) in of.items() if top for i in rest}
    parts = {}
    for (s, region), (_, rest) in of.items():
        far = [i for i in rest if away.get((s, region, i), 0) >= DISTINCT]
        parts[s, region] = far, [i for i in rest if i not in far]
    second = measure({(region, i, j) for (_, region), (far, close) in parts.items() for i, j in product(far, close)})
    distinct = {(s, region, i) for (s, region), (far, close) in parts.items() for i in far if all(second[region, i, j] >= DISTINCT for j in close)}
    return [(*v[:9], away.get((v[2], v[0], v[1])), int((v[2], v[0], v[1]) in distinct and not v[9] and away[v[2], v[0], v[1]] <= 100 * OTHER)) for v in variants], first


def same_genus(species, name, source):
    return source == "tentative" and name.split()[0] == species.split()[0]


def maybe_own(told, elsewhere, same_genus=False):
    """Whether DNA that a species' specimens have may be the species' own. told: [(differs, joined)], one for each specimen. elsewhere: is it another species' validated DNA?
    same_genus: is the species' genus its tentative name? That is a guess from its closest match, so it may well be the species itself."""
    differs = min((d for d, _ in told if d is not None), default=None)
    return differs is not None and differs < FAR and not elsewhere or same_genus or 2 * sum(bool(j) for _, j in told) > len(told)


def non_targets(finds, told, names, places, sequenced, dna_of, called, also=None):
    """finds: {(region, id): {(specimen, run)}} of DNA that isn't the specimens' own, told: {(region, id, specimen): (differs, joined)}, names: {specimen: species}, sequenced: {species: specimens}, dna_of: {(region, id): the species
    whose own variant it is}, also: the same with those that are only OWN to OTHER from the validated sequence, called: {(region, id): (name, where the name is from)}. Returns [(species, region, id, its specimens, runs, general, may it be its own?)]. DNA that the species itself has is no other organism: one of the records has a mistake."""
    out, looked_at = [], sum(sequenced.values())
    for (region, i), where in sorted(finds.items()):
        species = defaultdict(set)
        for w in where:
            if names.get(w[0]):
                species[names[w[0]]].add(w)
        everywhere = len({o for o, _ in where})
        for name, here in sorted(species.items()):
            if name not in (dna_of if also is None else also).get((region, i), ()) and any(apart(a, b, places) for a, b in combinations(sorted(here), 2)):
                n = len({o for o, _ in here})
                general = by_chance(n, sequenced[name], everywhere / looked_at) >= CHANCE
                out.append((name, region, i, sorted({o for o, _ in here}), len({r for _, r in here if r}), general, maybe_own([told[region, i, o] for o in {o for o, _ in here}], bool(dna_of.get((region, i))), same_genus(name, *called[region, i]))))
    return out


def tag_of(parts):
    """The tag of a whole sequence, from those of its ITS1 and ITS2. It is the dominant variant if both are, and verified if what isn't dominant is verified."""
    known = [p for p in parts if p]
    if not known or None in parts:
        return None
    return known[0] if len(set(known)) == 1 else "verified secondary" if set(known) == {"dominant", "verified secondary"} else None


def read_bases(edition, wanted, bases_of):
    """Adds the bases of the cleaned reads' sequences. wanted: {region: {number: id}}"""
    for name, region in build.REGIONS.items():
        if wanted[region]:
            with subprocess.Popen([build.prepare_vouchers.TOOL, "list", f"{edition}/reads.{name}.seg"], stdout=subprocess.PIPE, text=True) as listed:
                for line in listed.stdout:
                    number, _, bases = line.rstrip("\n").split("\t")
                    if (i := wanted[region].get(int(number))) is not None:
                        bases_of[region, i] = bases
            if listed.returncode:
                raise subprocess.CalledProcessError(listed.returncode, listed.args)


def saved(con, edition, work):
    """MycoMap's public sequences, ordered by specimen: (mm, specimen, run, plate, place, flags, record_read, reads, name of the record, its own name, region, id, bases)"""
    bases = " union all ".join(f"select record, {r} as region, bases from " + build.LISTED.format(f"{work}/work/{region}.pieces.tsv", "{'record': 'varchar', 'open_ends': 'int', 'bases': 'varchar'}")
                               + " where open_ends = 0" for region, r in build.REGIONS.items())
    con.execute(f"""create or replace temp table saved as select mm_id, p.specimen, coalesce(run_name, '') as run, ltrim(coalesce(plate, ''), '0') as plate, ltrim(coalesce(well, ''), '0') as place,
            lower(coalesce(flags, '')) as flags, coalesce(record_read, '') as record_read, try_cast(reads_in_consensus as int) as reads, coalesce(record_name, '') as record_name, coalesce(name, '') as name, p.region, p.id, b.bases
          from '{edition}/vouchers/voucher_sequences.parquet' v join mycomap_pieces p on p.record = mm_id and p.open_ends = 0 join ({bases}) b on b.record = mm_id and b.region = p.region
         where coalesce(method, '') not in {COPIES} and p.specimen not like 'gb:%' and lower(coalesce(flags, '')) not like '%wrong%'""")


def main(con, own, edition, work):
    """`con` holds mycomap_pieces, as mycomap_source.py left it, and `own` is specimens.sqlite with carryover's table. Returns the counts, or None if the files are too old."""
    has = {c for c, in con.execute(f"select column_name from (describe select * from '{edition}/vouchers/voucher_sequences.parquet')").fetchall()}
    if not {"run_name", "record_read", "reads_in_consensus", "record_name"} <= has:
        return None
    saved(con, edition, work)
    run = runs_of(con.execute("select distinct run, plate, place, specimen from saved").fetchall())
    carried = {i for i, in own.execute("select id from carryover")}
    wider, bases_of, validated = defaultdict(list), {}, defaultdict(set)
    held, finds, told, names, exact, places, read = defaultdict(list), defaultdict(set), {}, {}, {}, defaultdict(set), set()

    def found_in(region, i, specimen, where, differs, joined=False):
        finds[region, i].add((specimen, where))
        before = told.get((region, i, specimen), (None, False))
        told[region, i, specimen] = min((d for d in (before[0], differs) if d is not None), default=None), before[1] or joined
    sequenced, lab, pieces, specimen_of, right = Counter(), defaultdict(Counter), defaultdict(dict), {}, set()
    cursor = con.execute("select * from saved order by specimen, mm_id, region")
    rows = (row for some in iter(lambda: cursor.fetchmany(20_000), []) for row in some)
    for specimen, group in groupby(rows, key=lambda r: r[1]):
        group = list(group)
        main_ones = [r for r in group if r[6] == "main" and "contaminant" not in r[5]]
        for mm, _, run_name, plate, place, *_ in group:
            specimen_of[mm] = specimen, run.get(run_name, run_name)
            if run_name and plate and place:
                places[specimen_of[mm][1], specimen].add((plate, place))
        if not main_ones:
            continue
        right.add(specimen)
        for r in main_ones:
            validated[specimen, r[10]].add(r[12])
        exact[specimen] = name = main_ones[0][8] or main_ones[0][9]
        if is_species(name):
            names[specimen] = species_of(name)
            sequenced[names[specimen]] += 1
        for mm, _, _, _, _, flags, _, reads, _, its_name, region, i, bases in group:
            i, where, flagged, mixed = bytes(i), specimen_of[mm][1], "contaminant" in flags, bool(re.search("[^ACGT]", bases))
            differs = min((distance(bases, r[12]) for r in main_ones if r[10] == region), default=None)
            if mm in carried:
                continue
            if differs is not None and differs <= OWN and not flagged:
                held[specimen, region].append((i, reads, where, False, mixed))
                bases_of[region, i] = bases
                pieces[mm][region] = "own", i
            elif not mixed and (flagged and (differs is None or differs > OWN) or differs is not None and differs > OTHER):
                found_in(region, i, specimen, where, differs)
                pieces[mm][region] = "other", i
                if flagged and is_species(its_name) and species_of(its_name) != names.get(specimen):
                    lab[region, i][its_name] += 1
            elif not mixed and not flagged and differs is not None:
                wider[specimen, region].append((i, reads, where, False, False))
                bases_of[region, i] = bases
                pieces[mm][region] = "wider", i
            else:
                pieces[mm][region] = "", i
        for mm in {r[0] for r in group}:
            if {kind for kind, _ in pieces[mm].values()} == {"own", "other"}:
                region, i = next((r, i) for r, (kind, i) in pieces[mm].items() if kind == "other")
                found_in(region, i, *specimen_of[mm], None, True)
    pairs = defaultdict(set)
    for mm, parts in pieces.items():
        if len(parts) == 2 and parts[1][0] == parts[2][0] == "other":
            pairs[parts[1][1], parts[2][1]].add(specimen_of[mm][0])
    tentative = {}
    if os.path.exists(f"{edition}/reads.sqlite"):
        db, about, unread = sqlite3.connect(f"file:{edition}/reads.sqlite?immutable=1", uri=True), {}, defaultdict(dict)
        numbered = "select distinct f.region, s.id, f.number from find f join sequence s on s.region = f.region and s.number = f.number where f.standing = 'kept'"
        for region, i, number in db.execute(numbered):
            if (region, i) not in bases_of:
                unread[region][number] = i
        read_bases(edition, unread, bases_of)
        for number, plate, position, sequences in db.execute("select number, plate, position, sequences from well"):
            if mine := next((specimen_of[m] for m in json.loads(sequences) if m in specimen_of), None):
                about[number] = mine
                places[mine[1], mine[0]].add((plate.lstrip("0"), position.lstrip("0")))
        for region, i, well, reads, belongs, differs, stray in db.execute("""select f.region, s.id, f.well, f.reads, f.belongs, f.differs, f.stray_of from find f join sequence s on s.region = f.region and s.number = f.number
                where f.standing = 'kept' and f.belongs in ('own', 'unclear', 'other', 'unsorted') order by f.well, f.region, s.id"""):
            specimen, where = about.get(well, ("", ""))
            if specimen not in right:
                continue
            belongs, differs = judged(bases_of[region, i], validated[specimen, region], belongs, differs)
            if belongs == "own":
                held[specimen, region].append((i, reads, where, True, False))
            # The commonest DNA of a neighbor, whatever it is, may have come from there
            elif belongs != "unsorted" and not near(specimen, places[where, specimen], {o: places.get((where, o), ()) for o in stray.split(",") if o}):
                if belongs == "unclear":
                    wider[specimen, region].append((i, reads, where, True, False))
                    continue
                found_in(region, i, specimen, where, differs)
                read.add((region, i, specimen))
        for well, a, b in db.execute("select p.well, a.id, b.id from pair p join sequence a on a.region = 1 and a.number = p.its1 join sequence b on b.region = 2 and b.number = p.its2"):
            specimen = about.get(well, ("",))[0]
            if (1, a, specimen) in told and (2, b, specimen) in told:
                pairs[a, b].add(specimen)
        tentative = {(r, i): n for r, i, n in db.execute("select n.region, s.id, n.name from name n join sequence s on s.region = n.region and s.number = n.number where n.name <> ''")}
        db.close()
    variants, beside = with_distances(secondary(held, places, wider, names), lambda pairs: percent_apart(pairs, bases_of))
    dna_of, named, own_ones = defaultdict(set), defaultdict(Counter), {(*key, h[0]) for key, of in held.items() for h in of}
    for region, i, specimen, *_ in variants:
        # What is only OWN to OTHER from a specimen's validated sequence gives no other DNA a name
        if specimen in names and (specimen, region, i) in own_ones:
            dna_of[region, i].add(names[specimen])
            named[region, i][exact[specimen]] += 1
    called = {}
    for key in finds:
        called[key] = next(((min(c.items(), key=lambda x: (-x[1], x[0]))[0], by) for c, by in ((named.get(key), "validated specimen"), (lab.get(key), "MycoMap")) if c), None) or \
            ((tentative[key], "tentative") if key in tentative else ("", ""))
    also = defaultdict(set)
    for region, i, specimen, *_ in variants:
        if specimen in names:
            also[region, i].add(names[specimen])
    found = non_targets(finds, told, names, places, sequenced, dna_of, called, also)
    carriers = defaultdict(set)
    for (specimen, region), of in [*held.items(), *wider.items()]:
        for i, *_ in of:
            carriers[region, i].add(specimen)
    return write(own, edition, variants, beside, finds, told, found, places, names, sequenced, pieces, specimen_of, called, carriers, pairs, read, exact)


def write(own, edition, variants, beside, finds, told, found, places, names, sequenced, pieces, specimen_of, called, carriers, pairs, read, exact):
    own.executescript(SCHEMA)
    own.executemany("insert into specimen_name values (?, ?)", exact.items())
    own.executemany("insert into other_pair values (?, ?, ?)", ((a, b, len(of)) for (a, b), of in pairs.items()))
    own.executemany("insert into variant values (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", variants)
    own.executemany("insert into beside values (?, ?, ?, ?)", ((*pair, percent) for pair, percent in beside.items()))
    looked_at = sum(sequenced.values())
    own.execute("insert into looked_at values (?)", (looked_at,))
    said = {(region, i, specimen): tag for region, i, specimen, tag, *_ in variants}
    away = {(v[0], v[1], v[2]): (None if v[9] is None else round(v[9], 2), v[10]) for v in variants}
    mm_of = defaultdict(list)  # the saved sequences that have DNA of something else
    for mm, parts in pieces.items():
        for region, (kind, i) in parts.items():
            if kind == "other":
                mm_of[region, i, specimen_of[mm][0]].append(mm)
    known = {}
    for (region, i), where in finds.items():
        specimens = defaultdict(set)
        for o, r in where:
            specimens[o].add(r)
        known[region, i] = len(specimens), len({names[o] for o in specimens if o in names}), *called[region, i]
        own.execute("insert into other_dna values (?, ?, ?, ?, ?, ?)", (region, i, *known[region, i]))
        own.executemany("insert into other_find values (?, ?, ?, ?, ?, ?, ?, ?)", ((region, i, o, json.dumps([[r, sorted(places.get((r, o), ()))] for r in sorted(rs)]), json.dumps(sorted(mm_of[region, i, o])), *told[region, i, o], (region, i, o) in read) for o, rs in specimens.items()))
    lines, within = [], {}
    for species, region, i, specimens, runs, general, own_dna in found:
        everywhere, all_species, name, source = known[region, i]
        for o in specimens:
            said[region, i, o] = SECOND if own_dna else "verified non-target"
            within[region, i, o] = len(specimens)
        lines.append((species, f"DM{i.hex()[:12]}", f"ITS{region}", name, source, len(specimens), sequenced[species], runs, all_species - 1, everywhere, looked_at, "yes" if general else "no", "yes" if own_dna else "no", " ".join(specimens)))
    tags = []
    for mm, parts in sorted(pieces.items(), key=lambda x: int(re.sub(r"\D", "", x[0]))):
        specimen = specimen_of[mm][0]
        each = {region: said.get((region, i, specimen)) if kind else None for region, (kind, i) in parts.items()}
        if any(each.values()):
            of = {region: (each[region], i, within.get((region, i, specimen)) or len(carriers.get((region, i), ())) if each[region] else None, *away.get((region, i, specimen), (None, 0))) for region, (_, i) in parts.items()}
            other = any(within.get((region, i, specimen)) for region, (_, i) in parts.items())
            tags.append((mm, specimen, names.get(specimen) if other else None, tag_of(list(each.values())), *of.get(1, (None,) * 5), *of.get(2, (None,) * 5)))
    own.executemany("insert into tag values (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", tags)
    shown = [[f"DM{x.hex()[:12]}" if isinstance(x, bytes) else x for x in t] for t in tags]
    lists = {MADE[0]: (("mm_id", "specimen", "non_target_of", "tag", "ITS1", "ITS1_DM", "ITS1_specimens", "ITS1_percent_from_dominant", "ITS1_distinct", "ITS2", "ITS2_DM", "ITS2_specimens", "ITS2_percent_from_dominant", "ITS2_distinct"), shown),
             MADE[1]: (("species", "DM", "region", "name", "name_from", "specimens", "of_specimens", "runs", "other_species", "specimens_of_all_species", "of_all_specimens", "general", "may_be_its_own", "found_in"), lines)}
    os.makedirs(f"{edition}/downloads", exist_ok=True)
    for path, (columns, rows) in lists.items():
        if os.path.exists(f"{edition}/{path}"):
            os.remove(f"{edition}/{path}")  # it may be a hard link to another edition's
        with gzip.open(f"{edition}/{path}", "wt", newline="") as f:
            out = csv.writer(f, delimiter="\t", lineterminator="\n", quoting=csv.QUOTE_NONE, quotechar=None)
            out.writerow(columns)
            out.writerows([re.sub(r"[\t\r\n]+", " ", str("" if x is None else x)) for x in row] for row in rows)
    count = Counter(v[3] for v in variants)
    return {"dominant": count["dominant"], "verified_secondary": count["verified secondary"], "distinct": sum(v[10] for v in variants), "specimens_with_distinct": len({v[2] for v in variants if v[10]}), "verified_non_targets": len({x[1:3] for x in found if not x[6]}),
            "species_with_non_targets": len({x[0] for x in found if not x[6]}), "second_copies_or_relatives": len({x[1:3] for x in found if x[6]}), "tagged_sequences": Counter(t[3] for t in tags if t[3])}
