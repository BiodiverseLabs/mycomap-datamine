"""Find stored reads that could not be cut, but hold a known sequence whole.

  python wake.py OUT.parquet --targets targets.parquet --reads 'DIR/reads*.parquet' --placements 'DIR/placements*.parquet'

targets has columns region and sequence: complete sequences that newly count as repeated, or that match a specimen. One pass over
the reads, on both strands. Matching is exact over the whole target. A read holding two ITS1 or two ITS2 at different places is
left out, as it may be joined. Of targets that overlap, the longest wins: one may lie inside another.
"""
import argparse
from concurrent.futures import ProcessPoolExecutor

import duckdb

from common import reverse_complement, write_table
from write_run import load

BLOCK = 32          # targets shorter than this are not looked for
_index = {}


def make_index(targets):
    index = {}
    for region, sequence in targets:
        if len(sequence) >= BLOCK:
            index.setdefault(sequence[:BLOCK], []).append((region, sequence))
    for hits in index.values():
        hits.sort(key=lambda x: -len(x[1]))
    return index


def find(read, index):
    """[(region, reversed, start, end)], at most one per region; empty if nothing fits or the read looks joined."""
    best = {}
    for rev, s in ((False, read), (True, reverse_complement(read))):
        for i in range(len(s) - BLOCK + 1):
            for region, target in index.get(s[i:i + BLOCK], ()):
                if s.startswith(target, i):
                    old = best.get(region)
                    new = (region, rev, i, i + len(target))
                    if old and (old[1] != rev or new[2] >= old[3] or old[2] >= new[3]):
                        return []
                    if not old or new[3] - new[2] > old[3] - old[2]:
                        best[region] = new
    if len({hit[1] for hit in best.values()}) > 1:
        return []
    return sorted(best.values())


def _start(targets):
    _index.update(make_index(targets))


def _work(rows):
    return [(run, no, *hit) for run, no, s in rows for hit in find(s, _index)]


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("out")
    p.add_argument("--targets", required=True)
    p.add_argument("--reads", required=True)
    p.add_argument("--placements", required=True)
    a = p.parse_args()
    con = duckdb.connect()
    targets = con.execute("select region::varchar, sequence from read_parquet(?) where region::varchar <> 'ITS'", [a.targets]).fetchall()
    con.execute("create table woken (run varchar, read_no integer, region varchar, reversed boolean, start_at integer, end_at integer)")
    reads = con.cursor().execute("""select run, read_no, sequence from read_parquet(?) r join read_parquet(?) p using (run, read_no)
        where status in ('deferred', 'unplaced', 'incomplete')""", [a.reads, a.placements])
    with ProcessPoolExecutor(initializer=_start, initargs=(targets,)) as pool:
        seen, woken = 0, []
        while batch := reads.fetchmany(400_000):
            seen += len(batch)
            for rows in pool.map(_work, [batch[i:i + 10_000] for i in range(0, len(batch), 10_000)]):
                woken += rows
    load(con, "woken", "run, read_no, region, reversed, start_at, end_at", woken)
    write_table(con, "woken", a.out)
    print(f"{seen} reads checked against {len(targets)} sequences:",
          con.execute("select count(distinct (run, read_no)) from woken").fetchall()[0][0], "woken")


if __name__ == "__main__":
    main()
