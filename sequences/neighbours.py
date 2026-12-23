"""Sequences that sit one base from a commoner one, and a flag for likely repeated Nanopore errors. Counts never change.

  python neighbours.py run OBSERVATIONS.parquet OUT.parquet            # one run: the neighbours table
  python neighbours.py flag FLAGS.parquet --observations 'DIR/*.observations.parquet' --neighbours 'DIR/*.neighbours.parquet' \\
      --runs runs.csv --release NAME [--vouchers voucher_matches.parquet]

A machine that misreads the same bases the same way in many runs makes one error look replicated. The flag marks a complete
sequence when, in every Nanopore run that holds it, a sequence one base away is at least 3 times commoner. It is not
given if another platform or a specimen has the sequence, or if any run holds it without such a neighbour.
"""
import argparse
from collections import defaultdict

import duckdb

from common import sequence_key, write_table
from write_run import SCHEMA

TIMES = 3
FLAG, TOOL, VERSION = "possible repeated Nanopore error", "datamine-neighbours", "1"


def one_apart(a, b):
    """True if b is a with one base changed, missing or extra."""
    if len(a) > len(b):
        a, b = b, a
    if len(b) - len(a) > 1 or a == b:
        return False
    low, high = 0, len(a)                             # length of the shared start, by halving
    while low < high:
        middle = (low + high + 1) // 2
        if a[:middle] == b[:middle]:
            low = middle
        else:
            high = middle - 1
    return a[low + (len(a) == len(b)):] == b[low + 1:]


def halves(s, n):
    """One change leaves either the first half or the rest of the shorter sequence (length n) as it was."""
    return ("start", n, s[:n // 2]), ("end", n, s[len(s) - (n - n // 2):])


def neighbours(counts):
    """{sequence: commonest commoner sequence one base away}, for one run and region. counts: {sequence: copies}."""
    index = defaultdict(list)
    for s in sorted((s for s, n in counts.items() if n > 1), key=lambda s: (-counts[s], s)):
        for n in (len(s), len(s) - 1):
            for half in halves(s, n):
                index[half].append(s)
    out = {}
    for s, copies in counts.items():
        best = None
        for n in (len(s), len(s) - 1):
            for half in halves(s, n):
                for other in index.get(half, ()):     # commonest first
                    if counts[other] <= copies or (best and counts[other] <= counts[best]):
                        break
                    if one_apart(s, other):
                        best = other
                        break
        if best:
            out[s] = best
    return out


def make(observations, out):
    con = duckdb.connect()
    con.execute(SCHEMA)
    counts = defaultdict(dict)
    for run, region, s, n in con.execute("""select run, region::varchar, sequence, sum(copies)::int from read_parquet(?)
            where left_edge::varchar = 'closed' and right_edge::varchar = 'closed' group by all""", [str(observations)]).fetchall():
        counts[run, region][s] = n
    rows = [(run, region, str(sequence_key(s)), c[s], str(sequence_key(o)), c[o])
            for (run, region), c in sorted(counts.items()) for s, o in sorted(neighbours(c).items())]
    if rows:
        con.execute("insert into neighbours select " + ", ".join(f"unnest(?::{t}[])" for t in
                    ("varchar", "region", "uuid", "integer", "uuid", "integer")), [list(x) for x in zip(*rows)])
    write_table(con, "neighbours", str(out))
    return len(rows)


def flag(con, out, observations, near, runs, release, vouchers=None):
    con.execute(SCHEMA)
    con.execute("create table run_info as select * from read_csv(?, all_varchar = true)", [str(runs)])
    known = f"select sequence_key from read_parquet('{vouchers}')" if vouchers else "select null::uuid where false"
    con.execute(f"""insert into flags
        with seen as (select substr(sha256(sequence), 1, 32)::uuid sequence_key, region::varchar region, run, i.study,
                i.platform = 'OXFORD_NANOPORE' nanopore
            from read_parquet('{observations}') o join run_info i using (run)
            where left_edge::varchar = 'closed' and right_edge::varchar = 'closed' and coalesce(i.control_role, 'sample') = 'sample'
            group by all),
        suspect as (select distinct run, region::varchar region, sequence_key from read_parquet('{near}')
            where neighbour_copies >= {TIMES} * copies)
        select 'sequence', sequence_key::varchar, '{FLAG}', '{TOOL}', '{VERSION}', count(distinct study), ?,
            region || ', Nanopore studies: ' || count(distinct study)
        from seen left join (select *, true bad from suspect) using (run, region, sequence_key)
        where sequence_key not in ({known})
        group by sequence_key, region having bool_and(coalesce(nanopore, false) and coalesce(bad, false))
        order by sequence_key""", [release])
    write_table(con, "flags", str(out))
    return con.execute("select count(*), count(*) filter (score > 1) from flags").fetchone()


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="action", required=True)
    a = sub.add_parser("run")
    a.add_argument("observations")
    a.add_argument("out")
    a = sub.add_parser("flag")
    a.add_argument("out")
    for x in ("observations", "neighbours", "runs", "release"):
        a.add_argument("--" + x, required=True)
    a.add_argument("--vouchers")
    a = p.parse_args()
    if a.action == "run":
        print(make(a.observations, a.out), "sequences have a commoner neighbour")
    else:
        print("%d flagged, %d of them in two or more studies" %
              flag(duckdb.connect(), a.out, a.observations, a.neighbours, a.runs, a.release, a.vouchers))


if __name__ == "__main__":
    main()
