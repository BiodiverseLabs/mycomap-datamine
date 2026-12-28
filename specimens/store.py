"""Keep the reads of a specimen run for good, in the tables that all of DataMine's runs are kept in (../sequences/schema.sql, format 1).

  python store.py pack RUN OUT [--name Run167] [--note "..."]    # after wells.py cut RUN
  python store.py drop OUT NAME WELL [WELL...]                   # takes wells out again, by their numbers in OUT/NAME.wells.parquet

pack writes one file for each table, OUT/NAME.TABLE.parquet. A well is a run of its own in them, called NAME.W0001. Together they hold every read untrimmed
(reads), its quality at each base (read_quality), where its ITS1, 5.8S and ITS2 begin and end (placements), and what was made of them.

OUT/NAME.wells.parquet says what each well is: plate, place, specimen, the numbers of its sequences on MycoMap.org, and the name, size and MD5 of each
original file. `more` holds whatever else MycoMap.org's list said of the well, such as its primers and its sequences in the Trash. It is written last, and only if every read of every original file is in the tables, base for base and as often as in the files.

The reads of private specimens are among them, so these files are not for publishing.
"""
import argparse
import hashlib
import json
import os
import re
import sys
from collections import Counter
from pathlib import Path

import duckdb

sys.path[:0] = [str(Path(__file__).parent), str(Path(__file__).parent.parent / "sequences")]
import wells  # noqa: E402
from common import reverse_complement, write_table  # noqa: E402

TABLES = "reads read_quality pairs placements observations consensus consensus_reads consensus_run run_report".split()
SORTED = {"reads": "run, read_no", "read_quality": "run, read_no", "placements": "run, read_no", "consensus_reads": "run, region, read_no"}


def level(q):
    """The step of a quality score in read_quality."""
    return min(q // 6, 6)


def originals(paths):
    """{read, turned as in the tables: copies} and, for reads found once, {read: its scores in steps}."""
    seen, copies, scores = set(), Counter(), {}
    for path in paths:
        for found in wells.records(path):
            if not found:
                continue
            head, bases, quality = found
            name = head[1:].split()[0] if head[1:].split() else ""
            if wells.MARKER in head or not bases or name and name in seen:
                continue
            seen.add(name)
            bases, steps = bases.upper(), "".join(str(level(ord(c) - 33)) for c in quality)
            turned = reverse_complement(bases)
            if turned < bases:
                bases, steps = turned, steps[::-1]
            copies[bases] += 1
            scores[bases] = steps
    return copies, {s: scores[s] for s, n in copies.items() if n == 1}


def differences(con, folder, name, wanted):
    """The wells whose reads in the tables are not those of their files."""
    con.execute(f"create or replace temp table held as select r.run, sequence, copies, quality7 from '{folder}/{name}.reads.parquet' r "
                f"left join '{folder}/{name}.read_quality.parquet' q using (run, read_no)")
    wrong = []
    for well, paths in wanted:
        copies, scores = originals(paths)
        rows = con.execute("select sequence, copies, quality7 from held where run = ?", [f"{name}.{well}"]).fetchall()
        if {s: n for s, n, _ in rows} != dict(copies) or len(rows) != len(copies) or any(n == 1 and q != scores[s] for s, n, q in rows):
            wrong.append(well)
    return wrong


def more(info, well):
    """What the list says of a well beyond the columns of the table, as JSON."""
    listed = info["wells"][int(well[1:]) - 1] if info["reads_from"] == "whole wells" else {}
    said = {k: v for k, v in listed.items() if k not in ("plate", "well", "kind", "observation", "sequences", "reads")}
    pools = {f["name"]: f["primer_pool"] for f in listed.get("reads") or () if f.get("primer_pool")}
    return json.dumps(dict(said, **({"primer_pool_of_file": pools} if pools else {})), sort_keys=True)


def md5(path):
    with open(path, "rb") as f:
        return hashlib.file_digest(f, "md5").hexdigest()


def pack(run, out, name=None, note=""):
    run, out = Path(run), Path(out)
    info, made = json.loads((run / "reads.json").read_text()), json.loads((run / "wells.json").read_text())
    name = name or info["run"]
    if not re.fullmatch(r"[\w-]+", name):
        raise ValueError(f"{name} can't name files")
    out.mkdir(parents=True, exist_ok=True)
    last = out / f"{name}.wells.parquet"
    last.unlink(missing_ok=True)
    reads = {w["well"]: w for w in made["wells"]}
    rows, wanted = [], []
    for w in wells.wells_of(info):
        paths = [f"{run}/files/{wells.local_name(f)}" for f in w["files"]]
        files = [dict(name=f["name"], size=os.path.getsize(p), md5=md5(p)) for f, p in zip(w["files"], paths)]
        for f, x in zip(w["files"], files):
            if f.get("md5") and f["md5"] != x["md5"] or f.get("size") not in (None, x["size"]):
                raise ValueError(f"{f['name']} is not the file that the list describes")
        rows.append(dict(run=f"{name}.{w['well']}", well=w["well"], plate=w["plate"], place=w["position"], kind=w["kind"], observation=w["observation"],
                         sequences=[str(s) for s in w["sequences"]], reads=reads[w["well"]]["reads"], damaged=reads[w["well"]]["damaged"], files=files,
                         reads_from=info["reads_from"], flanks=made["flanks"], note=note, more=more(info, w["well"])))
        wanted.append((w["well"], paths))
    if missing := [w for w, x in reads.items() if x["reads"] and not (run / f"runs/{w}.run_report.parquet").exists()]:
        raise ValueError(f"{len(missing)} wells are not cut yet, such as {missing[0]}")

    con = duckdb.connect()
    con.execute("set preserve_insertion_order = false")
    for table in TABLES:
        order = f" order by {SORTED[table]}" if table in SORTED else " order by run"
        write_table(con, f"(select * replace ('{name}.' || run as run) from read_parquet('{run}/runs/W*.{table}.parquet'){order})", f"{out}/{name}.{table}.parquet")
    if wrong := differences(con, out, name, wanted):
        raise ValueError(f"{len(wrong)} wells differ from their files, such as {wrong[0]}")
    listed = run / "stored.json"
    listed.write_text(json.dumps(rows))
    con.execute(f"""create table wells as select * from read_json('{listed}', columns = {{run: 'varchar', well: 'varchar', plate: 'varchar', place: 'varchar',
        kind: 'varchar', observation: 'varchar', sequences: 'varchar[]', reads: 'bigint', damaged: 'integer', files: 'struct(name varchar, size bigint, md5 varchar)[]',
        reads_from: 'varchar', flanks: 'varchar', note: 'varchar', more: 'varchar'}})""")
    write_table(con, "(from wells order by run)", str(last))
    size = sum(p.stat().st_size for p in out.glob(f"{name}.*.parquet"))
    print(f"{name}: {len(rows)} wells, {sum(r['reads'] for r in rows)} reads, {size / 1e6:.0f} MB. Every read is as in its file")


def drop(out, name, gone):
    """Takes all that came from some wells out of a run's files."""
    con = duckdb.connect()
    con.execute("create table gone as select unnest(?::varchar[]) as run", [[f"{name}.{w}" for w in gone]])
    held = f"{out}/{name}.wells.parquet"
    if con.execute(f"select count(*) from '{held}' semi join gone using (run)").fetchone()[0] != len(set(gone)):
        raise ValueError(f"{name} does not hold all of these wells")
    for table in [*TABLES, "wells"]:                                    # the list of wells last, so that a drop that was cut short can be run again
        path = f"{out}/{name}.{table}.parquet"
        write_table(con, f"(select * from '{path}' anti join gone using (run) order by {SORTED.get(table, 'run')})", path)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    steps = parser.add_subparsers(dest="step", required=True)
    step = steps.add_parser("pack")
    step.add_argument("run")
    step.add_argument("out")
    step.add_argument("--name")
    step.add_argument("--note", default="")
    step = steps.add_parser("drop")
    step.add_argument("out")
    step.add_argument("name")
    step.add_argument("well", nargs="+")
    a = parser.parse_args()
    if a.step == "pack":
        pack(a.run, a.out, a.name, a.note)
    else:
        drop(a.out, a.name, a.well)
