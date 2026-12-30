"""Put what the raw reads of MycoMap's specimens hold into an edition: the specimens' own variants, and the other organisms found with them.

  python specimen_reads.py OLD NEW RUN...      # makes the edition NEW from OLD, sharing its files. Each RUN is a folder that ../../specimens/wells.py finished

Writes to the edition:

reads.sqlite              sequence, name, run, well, find and link. A well has no name or place of its own: it lists its MycoMap sequences, and the site takes
                          the specimen from them as they are now. When none of them is public any more, the well shows nothing
reads.ITS1.seg, .ITS2.seg the bases, as a search file
downloads/mycomap-reads.tsv.gz

Whose DNA a sequence is was said when the run was cleaned, by the specimen's validated sequences of that day. Many specimens are validated later, and some otherwise, so the
daily update says it anew by those of the day (`finds_of`). A sequence that was the specimen's own until then has no tentative name.

Sequences read only once or twice, and those that most likely came from another well, stay in the run's own files and are not in the edition. Nothing here is in any other count of the site.
"""
import csv
import gzip
import hashlib
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
from collections import defaultdict

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))  # python -I leaves it out
import duckdb  # noqa: E402

import build  # noqa: E402
from carryover import REPEATED, with_strays  # noqa: E402
from layout import write_manifest  # noqa: E402
from refresh import link  # noqa: E402
from whose import READS, differs, kept_after_all, own_of, whose  # noqa: E402

MADE = ("reads.sqlite", "reads.ITS1.seg", "reads.ITS2.seg", "downloads/mycomap-reads.tsv.gz")
SCHEMA = """
create table sequence (id blob, region int, number int, primary key (id, region)) without rowid;
create unique index sequence_number on sequence (region, number);
create table name (region int, number int, name text, level text, kind text, why text, primary key (region, number)) without rowid;
create table run (number integer primary key, name text, reads_from text, wells int);
create table well (number integer primary key, run int, observation text, plate text, position text, kind text, sequences text);
create table find (region int, number int, well int, reads int, belongs text, standing text, differs real, in_consensus int, stray_of text, in_wells int, in_controls int, primary key (region, number, well)) without rowid;
create index find_well on find (well);
create table pair (its1 int, its2 int, well int, reads int, primary key (its1, its2, well)) without rowid;
create index pair_its2 on pair (its2);
"""
COLUMNS = ("DM", "region", "run", "plate", "well", "specimen", "mm_ids", "belongs", "evidence", "reads", "percent_different", "in_consensus", "same_as_main_sequence_of", "other_wells_of_run", "control_wells_of_run", "tentative_name", "name_level", "likely_group")


def cleaned(folder):
    """The runs in a folder that ../../specimens/new_runs.py fills. A run is called by its ID there, or by its name if it was read before MycoMap.org gave it one: then the ID counts."""
    found = {}
    for run in sorted(os.listdir(folder) if os.path.isdir(folder) else (), key=lambda n: (n.isdigit(), n)):
        if not run.startswith(".") and os.path.exists(f"{folder}/{run}/reads.json"):
            with open(f"{folder}/{run}/reads.json") as f:
                found[json.load(f)["run"]] = f"{folder}/{run}"
    return [found[name] for name in sorted(found)]


def number_them(edition, region, sequences):
    """Writes the search file of a region. Returns {bases: number}."""
    with tempfile.TemporaryDirectory(dir=edition, prefix=".reads-") as d:
        with open(f"{d}/pieces", "w") as f:
            f.writelines(f"x\t0\t{s}\n" for s in sequences)
        with open(f"{d}/pieces") as i, open(f"{d}/numbers", "w") as o:
            subprocess.run([build.prepare_vouchers.TOOL, "build", f"{d}/seg"], stdin=i, stdout=o, check=True)
        os.replace(f"{d}/seg", f"{edition}/reads.{region}.seg")
        with open(f"{d}/numbers") as f:
            return {s: int(line.split()[1]) for s, line in zip(sequences, f, strict=True)}


def validated_of(vouchers, work):
    """({(specimen, region): the whole ITS1 or ITS2 of its validated sequences (whose.own_of)}, {(region, bases): the specimens whose main one it is}), from what prepare_vouchers.py left in `work`.
    None if MycoMap.org's files don't say which sequences are validated: then what was said when the runs were cleaned stays."""
    con, held, mains = duckdb.connect(), defaultdict(lambda: {"main": set(), "second": set()}), defaultdict(set)
    if "record_read" not in {c[0] for c in con.execute(f"select * from '{vouchers}/voucher_sequences.parquet' limit 0").description}:
        return None
    for region in build.REGIONS:
        pieces = build.LISTED.format(f"{work}/work/{region}.pieces.tsv", "{'record': 'varchar', 'open_ends': 'int', 'bases': 'varchar'}")
        for specimen, read, bases in con.execute(f"""select v.observation, v.record_read, p.bases from {pieces} p join '{vouchers}/voucher_sequences.parquet' v on v.mm_id = p.record
                where p.open_ends = 0 and v.record_read in ('main', 'second') and v.observation <> '' and not regexp_matches(coalesce(v.flags, ''), 'contaminant|wrong')""").fetchall():
            held[specimen, region][read].add(bases)
            if read == "main":
                mains[region, bases].add(specimen)
    return {key: own_of(h["main"], h["second"]) for key, h in held.items()}, mains


def finds_of(con, folder, wells, live, validated):
    """[(well, region, sequence, reads, belongs, standing, differs, in the consensus, stray_of, wells, controls)] of a run, without likely carryover and what was read once or twice.
    With `validated` (validated_of), whose each is and where it may have come from is judged anew. live: {MM number: its specimen now}"""
    alone = kept_after_all(con, folder)
    if not validated:
        return [(*r[:5], "kept" if r[:3] in alone else r[5], *r[6:]) for r in con.execute(f"""select well, region, sequence, {READS}, belongs, standing, differs, in_consensus, stray_of, in_wells, in_controls
            from '{folder}/finds.parquet' where standing <> 'few' and not carryover""").fetchall()]
    own, mains = validated
    now = [{**w, "observation": next((live[f"MM{i}"] for i in w["sequences"] if f"MM{i}" in live), w["observation"])} for w in wells]
    specimen, places = {w["well"]: w["observation"] for w in now}, defaultdict(set)
    for w in now:
        if w["observation"] and w["plate"] and w["position"]:
            places[w["observation"]].add((w["plate"], w["position"]))
    rows = []
    for well, region, s, reads, standing, seen in con.execute(f"""select well, region, sequence, {READS}, standing, in_consensus from '{folder}/finds.parquet'
            where standing <> 'few' or reads >= {REPEATED}""").fetchall():
        theirs = own.get((specimen[well], region), ())
        rows.append((well, specimen[well], region, s, reads, None, whose(s, theirs), "kept" if (well, region, s) in alone else standing, differs(s, theirs), seen))
    here = {key: found for region, s in {(r[2], r[3]) for r in rows} if (found := mains.get(key := (region, s), set()) & places.keys())}
    return [(well, region, s, reads, belongs, standing, d, seen, stray, others, controls) for well, _, region, s, reads, _, belongs, standing, d, seen, stray, carried, others, controls
            in with_strays(rows, now, here, places) if standing != "few" and not carried]


def main(edition, runs, validated=None):
    for name in MADE:
        if os.path.exists(f"{edition}/{name}"):
            os.remove(f"{edition}/{name}")  # it may be a hard link to another edition's
    os.makedirs(f"{edition}/downloads", exist_ok=True)
    db = sqlite3.connect(f"{edition}/reads.sqlite")
    db.executescript("pragma journal_mode = off; pragma synchronous = off;" + SCHEMA)
    # One run after another: all of them at once would need more memory than the server gives.
    con, wells, held, names = duckdb.connect(), {}, {region: set() for region in build.REGIONS}, {}
    con.execute("set memory_limit = '1GB'")
    live = dict(con.execute(f"select mm_id, observation from '{edition}/vouchers/voucher_sequences.parquet' where observation <> ''").fetchall()) if validated else {}
    finds_in = lambda folder, made: finds_of(con, folder, made, live, validated)
    for r, folder in enumerate(runs, 1):
        with open(f"{folder}/wells.json") as f, open(f"{folder}/reads.json") as g:
            made, asked = json.load(f)["wells"], json.load(g)
        db.execute("insert into run values (?, ?, ?, ?)", (r, asked["run"], asked["reads_from"], len(made)))
        for w in made:
            n = wells[r, w["well"]] = len(wells) + 1
            db.execute("insert into well values (?, ?, ?, ?, ?, ?, ?)", (n, r, w["observation"], w["plate"], w["position"], w["kind"], json.dumps([f"MM{i}" for i in w["sequences"]])))
        for _, region, s, *_ in finds_in(folder, made):
            held[region].add(s)
        for region, s, *rest in con.execute(f"select region, sequence, name, level, group_, why from '{folder}/names.parquet'").fetchall():
            if s in held[region]:
                names.setdefault((region, s), rest)
    numbers = {}
    for region, r in build.REGIONS.items():
        numbers[region] = number_them(edition, region, sorted(held.pop(region)))
        db.executemany("insert into sequence values (?, ?, ?)", ((hashlib.sha256(s.encode()).digest(), r, n) for s, n in numbers[region].items()))
        db.executemany("insert into name values (?, ?, ?, ?, ?, ?)", ((r, n, *names[region, s]) for s, n in numbers[region].items() if (region, s) in names))
    for r, folder in enumerate(runs, 1):
        with open(f"{folder}/wells.json") as f:
            made = json.load(f)["wells"]
        finds = sorted(((build.REGIONS[region], numbers[region][s], wells[r, well]), rest) for well, region, s, *rest in finds_in(folder, made))
        db.executemany("insert into find values (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", ((*key, *rest) for key, rest in finds))
        # An ITS1 and ITS2 of one read, where both are good enough to be here.
        good, one, two = {key for key, _ in finds}, build.REGIONS["ITS1"], build.REGIONS["ITS2"]
        pairs = ((numbers["ITS1"].get(a), numbers["ITS2"].get(b), wells[r, well], n) for well, a, b, n in con.execute(f"select well, its1, its2, reads from '{folder}/links.parquet'").fetchall())
        db.executemany("insert into pair values (?, ?, ?, ?)", (p for p in pairs if (one, p[0], p[2]) in good and (two, p[1], p[2]) in good))
    db.commit()
    db.execute("analyze")
    counts = {t: db.execute(f"select count(*) from {t}").fetchone()[0] for t in ("run", "well", "sequence", "find", "pair")}
    db.close()
    write_list(edition)
    return counts


def write_list(edition):
    """The list to download, without wells and specimens that are not public any more. update_specimens.py writes it anew every day."""
    path, regions = f"{edition}/{MADE[-1]}", {r: region for region, r in build.REGIONS.items()}
    if os.path.exists(path):
        os.remove(path)  # it may be a hard link to another edition's
    live = dict(duckdb.execute(f"select mm_id, observation from '{edition}/vouchers/voucher_sequences.parquet'").fetchall())
    public = set(live.values())
    db = sqlite3.connect(f"file:{edition}/reads.sqlite?immutable=1", uri=True)
    with gzip.open(path, "wt", newline="") as f:
        out = csv.writer(f, delimiter="\t", lineterminator="\n", quoting=csv.QUOTE_NONE, quotechar=None)
        out.writerow(COLUMNS)
        for sid, region, run, plate, position, observation, ids, belongs, standing, reads, away, seen, stray, others, controls, *name in db.execute("""
                select s.id, f.region, r.name, w.plate, w.position, w.observation, w.sequences, f.belongs, f.standing, f.reads, f.differs, f.in_consensus, f.stray_of, f.in_wells, f.in_controls, n.name, n.level, n.kind
                from find f join well w on w.number = f.well join run r on r.number = w.run join sequence s on s.region = f.region and s.number = f.number
                left join name n on n.region = f.region and n.number = f.number order by w.number, f.region, f.reads desc, s.id"""):
            if ids := [i for i in json.loads(ids) if i in live]:
                stray = " ".join(o for o in stray.split(",") if o in public)
                out.writerow([f"DM{sid.hex()[:12]}", regions[region], run, plate, position, live[ids[0]] or observation, " ".join(ids), belongs, standing, reads,
                              "" if away is None else f"{100 * away:.1f}", "yes" if seen else "no", stray, others, controls, *(x or "" for x in name)])
    db.close()


def summary(edition, samples):
    """What the home page and the downloads say of it: different sequences that count, and how many of them no public sample has. `samples` answers for those.
    Wells without a public sequence are left out, as they are from the list."""
    live = {i for i, in duckdb.execute(f"select mm_id from '{edition}/vouchers/voucher_sequences.parquet'").fetchall()}
    db = sqlite3.connect(f"file:{edition}/reads.sqlite?immutable=1", uri=True)
    wells = {n: run for n, run, ids in db.execute("select number, run, sequences from well") if live.intersection(json.loads(ids))}
    out = {"runs": len(set(wells.values())), "wells": len(wells)}
    for key, belongs in (("own", "own"), ("found_with", "other")):
        found = {(sid, region) for sid, region, well in db.execute("""select s.id, s.region, f.well from find f join sequence s on s.region = f.region and s.number = f.number
            where f.belongs = ? and f.standing = 'kept'""", (belongs,)) if well in wells}
        public = sum(samples.execute(f"select 1 from sequence where id = ? and region = ? and collection = {build.SAMPLES} limit 1", x).fetchone() is not None for x in sorted(found))
        out[key] = {"sequences": len(found), "in_no_public_sample": len(found) - public}
    db.close()
    return out


def into(old, new, runs):
    """Makes the edition `new`: `old` with what the runs hold."""
    import update_specimens  # it uses this file too
    link(old, new)
    counts = main(new, runs)
    with open(f"{old}/pages/mycomap.json") as f:
        source = json.load(f)
    source["reads"] = summary(new, update_specimens.samples_of(new))
    update_specimens.mycomap_source.write(new, source)
    with open(f"{old}/manifest.json") as f:
        m = json.load(f)
    write_manifest(new, os.path.basename(new), m["counts"], m["checks"], m.get("catalog", m["edition"]), m.get("specimens"), m.get("changes_after"), old)
    return counts | source["reads"]


if __name__ == "__main__":
    if len(sys.argv) < 4:
        sys.exit(__doc__)
    print(json.dumps(into(*(path.rstrip("/") for path in sys.argv[1:3]), sys.argv[3:])))
