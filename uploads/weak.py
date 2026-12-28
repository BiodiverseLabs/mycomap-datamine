"""Puts weak finds in a category of their own, in finished reports of pools whose DNA moved between samples in the lab. They no longer count as samples.

  python weak.py REPORTS OUT [--counts COUNTS] [--by-reads] [--by-hand LIST]

REPORTS  a folder with ID/report.json for each pool. All of them together are the pools whose samples were handled in one place: a strong sample of one
         can be the source of weak finds in another
OUT      gets ID/ with every file of the report but dropped.tsv.gz
COUNTS   a folder with ID/report/counts.parquet of every pool there is (pools.py). With it, these pools no longer support each other, and OUT/ID/counts.parquet has no weak finds

LIST     a private table, tab-separated, of finds that a person judged: sample, DM number, and "weak" or "counts", which goes before the rule. It starts with a line of titles. A sample's
         name can say who collected it, so the list never belongs in this repository

A find is one DM number in one sample. Its share is its reads out of all counted reads of the sample in that pool. It is weak when that is under BELOW percent of the largest share
that the same DM number has in any one sample of these pools with at least ENOUGH counted reads. So the limit is for each DM number, not for each species, and over all the pools. PCR copies of
a sample are one sample. With --by-reads, a find with under BELOW percent of the largest number of reads is weak too: a sample that gave few reads has a large share of little DNA. Blanks and mocks are left as they are. Nothing says that a weak find is wrong, only that it can't be told from DNA of the strongest sample.

In report.json a DM number has `samples`, `wells` and `in_wells` without the weak finds, which are in `weak_samples`, `weak_reads` and `weak_wells` ([[run, reads, why]]). So the mark is on the find and not on the DM number.
`why` is one of WHY. Its `reads` are
all of them, as before, and names don't change. `weak` of the report has the limit and the totals. A sequence read once that counted only because another of these
pools has it is a weak find too. A pool that is checked again loses all this.
"""
import argparse
import json
import sys
from collections import Counter
from pathlib import Path

import duckdb

import report

BELOW = 2
ENOUGH = 200
WHY = {"share": "under the limit, by its share of the sample's reads", "reads": "under the limit, by its reads", "pools": "read once, and otherwise only in a pool handled with this one",
       "person": "judged by a person"}
SAYS = "Weak finds are left out of the counts of samples: "


class Pool:
    def __init__(self, data):
        self.data, self.well = data, {w["run"]: w for w in data["wells"]}
        self.counted = Counter()
        for w in data["wells"]:
            if w["role"] == "sample":
                self.counted[w["sample"]] += w["counted"]

    def finds(self, d):
        """{sample: reads} of a DM number. Wells of a report that was split already are put together again."""
        out = Counter()
        for run, n, *_ in [*d["in_wells"], *d.get("weak_wells", [])]:
            if self.well[run]["role"] == "sample":
                out[self.well[run]["sample"]] += n
        return out

    def share(self, sample, reads):
        return reads / self.counted[sample] if self.counted[sample] else 0


def strongest(pools):
    """{(region, sequence): (the largest share in one sample, the most reads in one)}"""
    out = {}
    for p in pools:
        for d in p.data["dm_numbers"]:
            key, there = (d["region"], d["sequence"]), p.finds(d)
            share, reads = out.get(key, (0, 0))
            out[key] = max([share, *(p.share(s, n) for s, n in there.items() if p.counted[s] >= ENOUGH)]), max([reads, *there.values()])
    return out


def support(counts, linked):
    """{pool: {(region, sequence): (reads, samples)}} of what the pools outside of `linked` have, as pools.py gathers it."""
    con, out = duckdb.connect(), {}
    con.execute(f"create view c as select * from read_parquet({[str(f) for f in sorted(Path(counts).glob('*/report/counts.parquet'))]})")
    con.execute("create table pools as select distinct pool, replaces from c")
    for name, pool in linked.items():
        con.execute("create or replace table own (sample varchar)")
        con.executemany("insert into own values (?)", [[s] for s in {w["sample"].strip().lower() for w in pool.data["wells"]}])
        out[name] = {(region, s): (reads, samples) for region, s, reads, samples in con.execute("""select region, sequence, sum(reads)::bigint, count(distinct lower(trim(sample)))::int from c
            where not list_contains(?, pool) and pool not in (select replaces from pools where replaces <> '') and lower(trim(sample)) not in (select sample from own)
            group by 1, 2""", [list(linked)]).fetchall()}
    return out


def split(pool, most, others=None, by_reads=False, by_hand={}):  # noqa: B006
    """Changes the report. others: what other pools have of its sequences. by_hand: {(sample in small letters, DM number): "weak" or "counts"}. Returns {(region, sequence, sample)} of the weak finds."""
    weak, finds, reads, emptied, whys = set(), 0, 0, 0, Counter()
    for d in pool.data["dm_numbers"]:
        key, there = (d["region"], d["sequence"]), pool.finds(d)
        if others is not None:
            d["private"] = dict(reads=others[key][0], samples=others[key][1]) if key in others else None
        alone = others is not None and d["status"] == "elsewhere" and not d["private"]
        share, top = most[key]
        out = {}
        for s, n in there.items():
            why = "pools" if alone else "share" if pool.share(s, n) < BELOW / 100 * share else "reads" if by_reads and n < BELOW / 100 * top \
                else ""
            judged = by_hand.get((s.strip().lower(), d["dm"]))
            why = "person" if judged == "weak" else "" if judged == "counts" else why
            if why:
                out[s] = why
        whys.update(out.values())
        every = sorted([w[:2] for w in (*d["in_wells"], *d.get("weak_wells", []))], key=lambda x: (-x[1], x[0]))
        of = {run: out.get(pool.well[run]["sample"], "") if pool.well[run]["role"] == "sample" else "" for run, _ in every}
        d.update(in_wells=[w for w in every if not of[w[0]]], weak_wells=[[*w, of[w[0]]] for w in every if of[w[0]]], samples=len(there) - len(out), weak_samples=len(out))
        d["weak_reads"] = sum(n for _, n, _ in d["weak_wells"])
        d["wells"] = len(d["in_wells"])
        weak |= {(*key, s) for s in out}
        finds, reads, emptied = finds + len(there), reads + d["weak_reads"], emptied + (bool(out) and len(out) == len(there))
    pool.data["weak"] = dict(below_percent=BELOW, of="the largest share of the same DM number in one sample of the pools compared", by_reads=by_reads, finds=len(weak), of_finds=finds, reads=reads, only_weak=emptied, why={k: dict(finds=whys[k], meaning=v) for k, v in WHY.items() if whys[k]})
    pool.data["notes"] = [n for n in pool.data["notes"] if not n.startswith(SAYS)] + [f"{SAYS}{len(weak):,} of {finds:,} finds are under {BELOW}% of the DM number's share{' or reads' if by_reads else ''} in its strongest sample, "
        f"here or in a pool handled with this one{', or were judged so by a person' if whys['person'] else ''}. They are likely contamination in the lab. Their reads still count, and they can be shown."]
    return weak


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("reports")
    p.add_argument("out")
    p.add_argument("--counts")
    p.add_argument("--by-reads", action="store_true")
    p.add_argument("--by-hand", metavar="LIST")
    a = p.parse_args()
    pools = {f.parent.name: Pool(json.loads(f.read_text())) for f in sorted(Path(a.reports).glob("*/report.json"))}
    most = strongest(pools.values())
    by_hand = {(sample.strip().lower(), dm.strip()): judged.strip() for sample, dm, judged, *_ in (line.split("\t") for line in Path(a.by_hand).read_text(encoding="utf-8").splitlines()[1:] if line.strip())} if a.by_hand else {}
    if set(by_hand.values()) - {"weak", "counts"}:
        sys.exit('the third column of the list is "weak" or "counts"')
    others = support(a.counts, pools) if a.counts else {}
    for name, pool in pools.items():
        weak, folder = split(pool, most, others.get(name), a.by_reads, by_hand), Path(a.out) / name
        folder.mkdir(parents=True)
        report.write(pool.data, folder)
        own = Path(a.counts or "") / name / "report" / "counts.parquet"
        if a.counts and own.exists():
            con = duckdb.connect()
            con.execute("create table weak (region varchar, sequence varchar, sample varchar)")
            if weak:
                import pandas as pd
                con.register("w", pd.DataFrame(sorted(weak), columns=["region", "sequence", "sample"]))
                con.execute("insert into weak from w")
            con.execute(f"copy (select * from '{own}' anti join weak using (region, sequence, sample) order by region, sequence, sample) to '{folder}/counts.parquet' (format parquet, compression zstd)")
        print(name, json.dumps(pool.data["weak"]), flush=True)


if __name__ == "__main__":
    main()
