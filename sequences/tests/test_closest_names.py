"""Which sequences get a name, from which source, and what is counted by place."""
import hashlib
import os
import random
import stat
import sys
from pathlib import Path

import duckdb

sys.path.insert(0, str(Path(__file__).parents[1]))
import closest_names  # noqa: E402

R = random.Random(4)
# Stands in for the search program: a reference file holds "number bases edits" lines, and matches the sequences that are the same as its bases.
CLOSEST = """#!/usr/bin/env python3
import sys
refs = [l.split() for l in open(sys.argv[1])]
for line in sys.stdin:
    key, bases = line.split()
    found = [r for r in refs if r[1] == bases and int(r[2]) * 100 <= float(sys.argv[2]) * 1000]
    if found:
        best = min(int(r[2]) for r in found)
        print(key, best, 1000, ",".join(r[0] for r in found if int(r[2]) == best), sep="\\t")
"""


def test_names_and_places(tmp_path):
    seq = {n: "".join(R.choice("ACGT") for _ in range(100)) for n in ("specimen", "type", "tied", "plant", "far", "once", "error", "elsewhere")}
    keys = {n: i for i, n in enumerate(seq)}
    refs, counted, con = tmp_path / "refs", tmp_path / "counted", duckdb.connect()
    for d in (refs, counted / "found", counted / "sequences"):
        d.mkdir(parents=True)
    files = {"M": [("specimen", 2, "Aus bus", "Aus")], "T": [("specimen", 0, "Aus cus", "Aus"), ("type", 0, "Aus dus", "Aus")],
             "U": [("tied", 5, "Bus bus", "Bus"), ("tied", 5, "Bus aus", "Bus"), ("plant", 5, "Cus bus", "Cus"), ("elsewhere", 0, "Dus dus", "Dus"), ("once", 0, "Dus dus", "Dus"), ("error", 0, "Dus dus", "Dus")],
             "N": [("plant", 5, "Quercus alba", "Quercus")], "A": [("far", 30, "Aus bus", "Aus")]}
    for tier, rows in files.items():
        for region in (1, 2):
            here = rows if region == 2 else []
            (refs / f"{tier}.ITS{region}.seg").write_text("".join(f"{i} {seq[n]} {e}\n" for i, (n, e, *_) in enumerate(here)))
            (refs / f"{tier}.ITS{region}.names.tsv").write_text("".join(f"{i}\t{name}\t{genus}\t1\tR{i}\n" for i, (_, _, name, genus) in enumerate(here)))
    con.execute(f"copy (select * from (values ('b1', 0), ('b2', 0), ('b3', 1)) t(biosample, place)) to '{refs}/places.parquet'")
    con.execute(f"copy (select * from (values (1, 'b1', 'S1'), (2, 'b2', 'S2'), (3, 'b3', 'S2'), (4, 'b4', 'S3'), (5, 'b5', 'S3')) t(number, biosample, study_group)) to '{counted}/samples.parquet'")
    con.execute("create table s (key bigint, region int, id blob, open_ends int, sequence varchar)")
    con.executemany("insert into s values (?, 2, ?, 0, ?)", [(k, hashlib.sha256(seq[n].encode()).digest(), seq[n]) for n, k in keys.items()])
    con.execute(f"copy s to '{counted}/sequences/0.parquet'")
    con.execute("create table f (key bigint, sample int, reads int)")
    held = {"once": [1], "elsewhere": [4, 5]}
    con.executemany("insert into f values (?, ?, 10)", [(k, s) for n, k in keys.items() for s in held.get(n, [1, 2, 3, 4])])
    con.execute(f"copy f to '{counted}/found/0.parquet'")
    con.execute(f"copy (select substr(hex(id), 1, 32)::uuid as sequence_key from s where key = {keys['error']}) to '{tmp_path}/errors.parquet'")
    program = tmp_path / "closest"
    program.write_text(CLOSEST)
    os.chmod(program, program.stat().st_mode | stat.S_IXUSR)

    out = tmp_path / "out"
    closest_names.main(str(counted), f"{tmp_path}/errors.parquet", str(refs), str(program), str(out), 1, "1GB")
    named = {k: (t, n, bad) for k, t, n, bad in con.execute(f"select key, tier, names, nonfungal from '{out}/named.parquet'").fetchall()}
    assert named == {keys["specimen"]: ("M", ["Aus bus"], False), keys["type"]: ("T", ["Aus dus"], False),
                     keys["tied"]: ("U", ["Bus aus", "Bus bus"], False), keys["plant"]: ("U", ["Cus bus"], True)}
    groups = con.execute(f"select names, list(sample order by sample) from '{out}/groups.parquet' join '{out}/group_sample.parquet' using (g) group by names order by names").fetchall()
    assert groups == [(["Aus bus"], [1, 2, 3]), (["Aus dus"], [1, 2, 3]), (["Bus aus", "Bus bus"], [1, 2, 3])], "sample 4 is in no place"
    top = con.execute(f"select place, top[1].samples, top[1].studies, top[1].all from '{out}/groups.parquet' join '{out}/group_place.parquet' using (g) where names = ['Aus bus'] order by place").fetchall()
    assert top == [(0, 2, 2, 3), (1, 1, 1, 3)]
    other = con.execute(f"select genus, place, n, only_genus, top[1].name, top[1].pct::double from '{out}/other_place.parquet' order by place").fetchall()
    assert other == [("Aus", p, 1, 0, "Aus bus", 97.0) for p in (-1, 0, 1)]
