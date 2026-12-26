"""The nearest other whole sequences in DataMine of each sequence of a pool.

  python neighbours.py SEQUENCES EDITION NEAR OUT --counted COUNTED

SEQUENCES  a parquet file with region and sequence (listed.py find --near)
EDITION    the folder of the public edition, for its search files samples.REGION*.seg
NEAR       the program search/src/bin/near.rs
COUNTED    the folder of counted sequences the edition was built from, for reads, samples and studies of each neighbour

It looks close first, and further only for sequences with nothing close, because looking far among hundreds of millions of sequences is slow.
"""
import argparse
import glob
import subprocess

import duckdb

SHOWN = 6                       # one more than the report shows, as the sequence itself may be among them
STEPS = ((1.0, 2), (3.0, 4))    # percent by adjusted identity, percent by plain count


def search(edition, near, region, sequences, percent, look):
    """[(number of the sequence, edits, scored, bases)]"""
    text, out = "".join(f"{i}\t{s}\n" for i, s in sequences), []
    for segment in sorted(glob.glob(f"{edition}/samples.{region}.seg") + glob.glob(f"{edition}/samples.{region}.*.seg")):
        done = subprocess.run([near, segment, str(percent), str(look), str(SHOWN), "whole"], input=text, capture_output=True, text=True, check=True)
        for line in done.stdout.splitlines():
            key, _, edits, scored, bases = line.split("\t")
            out.append((int(key), int(edits), int(scored), bases))
    return out


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    for x in ("sequences", "edition", "near", "out"):
        p.add_argument(x)
    p.add_argument("--counted", required=True)
    a = p.parse_args()
    con, rows = duckdb.connect(), []
    for region in ("ITS1", "ITS2"):
        left = list(enumerate(s for s, in con.execute(f"select sequence from '{a.sequences}' where region = '{region}' order by 1").fetchall()))
        bases = dict(left)
        for percent, look in STEPS:
            hits = [h for h in search(a.edition, a.near, region, left, percent, look) if h[3] != bases[h[0]]]
            per = {}
            for h in sorted(hits, key=lambda h: (h[1] / h[2], h[3])):
                per.setdefault(h[0], []).append(h)
            rows += [(region, bases[i], e, n, s) for i, found in per.items() for _, e, n, s in found[:50]]
            left = [(i, s) for i, s in left if i not in per]
        print(f"{region}: {len(bases) - len(left)} of {len(bases)} sequences have a neighbour", flush=True)
    con.execute("create table hit (region varchar, sequence varchar, edits int, scored int, neighbour varchar)")
    if rows:
        con.executemany("insert into hit values (?, ?, ?, ?, ?)", rows)
    con.execute(f"""create table k as select s.key, w.region, w.neighbour from read_parquet('{a.counted}/sequences/*.parquet') s
        join (select distinct region, neighbour from hit) w on w.neighbour = s.sequence and right(w.region, 1) = right(s.region::varchar, 1) where s.open_ends = 0""")
    con.execute(f"""create table n as select key, sum(reads)::bigint reads, count(*)::int samples, count(distinct study_group)::int studies
        from read_parquet('{a.counted}/found/*.parquet') f semi join k using (key) join '{a.counted}/samples.parquet' s on s.number = f.sample group by key""")
    con.execute(f"""copy (select h.*, n.reads, n.samples, n.studies from hit h left join k using (region, neighbour) left join n using (key)
        order by h.region, h.sequence, h.edits::double / h.scored, n.samples desc nulls last, h.neighbour) to '{a.out}' (format parquet)""")


if __name__ == "__main__":
    main()
