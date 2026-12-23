"""Fit partial ITS sequences to complete ones.

  python match_partials.py OUT.parquet --observations 'DIR/*.observations.parquet' --runs runs.csv --release NAME

runs.csv comes from run_list.py. It has columns run, sample, study, control_role. A partial has one boundary, so it fits a complete sequence that
starts (or ends) with exactly the same bases. Candidates are judged on complete observations only, without control runs:
a partial never helps to make its own candidate. Support is credited at 2 or more samples, and only to a single fit.
Each partial is matched once per open side. Writes partial_links and prints a summary, also by partial length.
"""
import argparse
import json
from bisect import bisect_left
from collections import Counter

import duckdb

from common import sequence_key, write_table
from write_run import SCHEMA, load

LEVEL = "2 samples"
END = "~"              # sorts after every base


def fits(partial, candidates):
    """Range of a sorted list whose members start with partial."""
    return bisect_left(candidates, partial), bisect_left(candidates, partial + END)


def match(partials, complete):
    """partials: [(region, sequence, open_side)]; complete: {region: [(sequence, samples, studies)]}.

    Yields (region, sequence, open_side, fits_all, fits_2_samples, fits_2_studies, the one fit or None).
    """
    lists = {}
    for region, rows in complete.items():
        for side in ("right", "left"):
            turn = (lambda s: s) if side == "right" else (lambda s: s[::-1])
            lists[region, side] = [sorted(turn(s) for s, samples, studies in rows if keep(samples, studies))
                                   for keep in (lambda a, b: True, lambda a, b: a >= 2, lambda a, b: b >= 2)]
    for region, sequence, side in partials:
        key = sequence if side == "right" else sequence[::-1]
        counts, one = [], None
        for level, candidates in enumerate(lists.get((region, side), ([], [], []))):
            i, j = fits(key, candidates)
            counts.append(j - i)
            if level == 1 and j - i == 1:
                one = candidates[i] if side == "right" else candidates[i][::-1]
        yield region, sequence, side, *counts, one


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("out")
    p.add_argument("--observations", required=True)
    p.add_argument("--runs", required=True)
    p.add_argument("--release", required=True)
    a = p.parse_args()
    con = duckdb.connect()
    con.execute(SCHEMA)
    con.execute("create table run_info as select run, sample, study, control_role from read_csv(?, all_varchar = true)", [a.runs])
    con.execute("create table seen as select * from read_parquet(?)", [a.observations])
    unknown = con.execute("select count(distinct run) from seen where run not in (select run from run_info)").fetchall()[0][0]
    if unknown:
        raise SystemExit(f"{unknown} runs are missing from {a.runs}")
    con.execute("""create table o as select region::varchar region, sequence, left_edge::varchar l, right_edge::varchar r,
        copies - copies_mate n, sample, study from seen join run_info using (run)
        where control_role is null or control_role not in ('mock', 'negative')""")
    complete = {}
    for region, *row in con.execute("""select region, sequence, count(distinct sample), count(distinct study) from o
            where l = 'closed' and r = 'closed' group by all""").fetchall():
        complete.setdefault(region, []).append(row)
    copies = {(g, s, side): n for g, s, side, n in con.execute("""select region, sequence, if(l = 'open', 'left', 'right') side,
        sum(n) from o where (l = 'open') <> (r = 'open') group by all""").fetchall()}
    rows, summary = [], Counter()
    for region, s, side, every, samples, studies, one in match(copies, complete):
        rows.append((sequence_key(s), region, a.release, side, every, samples, studies, LEVEL,
                     sequence_key(one) if one else "", len(one) - len(s) if one else ""))
        for name, k in (("all", every), ("2 samples", samples), ("2 studies", studies)):
            result = "none" if k == 0 else "one" if k == 1 else "several"
            for group in (region, f"{region} {min(len(s) // 50 * 50, 300)}+ bases"):
                summary[group, name, result, "sequences"] += 1
                summary[group, name, result, "copies"] += int(copies[region, s, side])
    load(con, "partial_links", "partial_key, region, release, open_side, fits_all, fits_2_samples, fits_2_studies, candidate_level, "
         "sequence_key, overhang", rows)
    write_table(con, "partial_links", a.out)
    out = {}
    for (group, name, result, unit), n in sorted(summary.items()):
        out.setdefault(group, {}).setdefault(name, {}).setdefault(result, {})[unit] = n
    print(json.dumps(out, indent=1))


if __name__ == "__main__":
    main()
