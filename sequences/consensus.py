"""Consensus sequences of a Nanopore run, kept beside the exact observations and never added to them.

  python consensus.py run RUN DIR --flanks flanks.tsv            # DIR holds the run's files from write_run.py and derive.py
  python consensus.py support OUT.parquet --consensus 'DIR/*.consensus.parquet' --observations 'DIR/*.observations.parquet' --runs runs.csv

run writes DIR/RUN.consensus.parquet, .consensus_reads.parquet and .consensus_run.parquet. The last one says for each region
whether a consensus was attempted, and is written last. The sequences come from consensus() in ../chimeras/nanopore.py.
support counts the samples and studies in which each sequence was found by consensus, as its own table.
"""
import argparse
import json
import random
import sys
from pathlib import Path

import duckdb
import edlib
import numpy as np

import boundaries
from common import reverse_complement, sequence_key, write_table
from derive import region_errors
from write_run import SCHEMA

sys.path.insert(0, str(Path(__file__).parent.parent / "chimeras"))
import nanopore  # noqa: E402

METHOD, VERSION = "datamine-nanopore-consensus", "1"
REGIONS = ("ITS1", "ITS2", "ITS")
READ_ERROR = 0.03         # pieces with a higher share of expected errors are left out
RUN_ERROR = 0.02          # a run whose median piece is worse is experimental
RUN_LIMIT = 0.04          # and above this nothing is attempted
MIN_LENGTH = 80
MOST_READS = 20000        # per region, drawn at random. Time grows faster than the number of reads
STRONG_ITS = 10           # reads that make a whole-ITS consensus strong when no read carries it exactly
ABSORBED = (2, 3)         # exact sequences within this many edits, with at least this many copies, may have been merged


def pieces_of(reads, quality, flanks):
    """{region: [(error, read_no, sequence, copies)]} for every complete piece. error is None without real qualities."""
    out = {r: [] for r in REGIONS}
    for no, s, copies, ee in reads:
        p = boundaries.place(s, flanks)
        oriented = reverse_complement(s) if p.reversed else s
        for region, i, j, left, right in boundaries.regions(oriented, p.cuts, flanks):
            piece = oriented[i:j]
            if left == right == "closed" and j - i >= MIN_LENGTH and set(piece) <= set("ACGT"):
                error = region_errors(quality[no], i, j, p.reversed) / (j - i) if no in quality else ee and ee / len(s)
                out[region].append((error, no, piece, copies))
    return out


def status_of(pieces):
    """(status, median error) of a region. Every copy of a read counts."""
    if any(p[0] is None for p in pieces):
        return "no quality scores", None
    if sum(p[3] for p in pieces) < nanopore.MIN_READS:
        return "too few reads", None
    error = float(np.median(np.repeat([p[0] for p in pieces], [p[3] for p in pieces])))
    return "built" if error <= RUN_ERROR else "experimental" if error <= RUN_LIMIT else "too many errors", error


def absorbed(sequence, exact, found):
    """Repeated exact sequences close to a consensus that are not in the consensus list themselves."""
    edits, copies = ABSORBED
    return [s for s, n in exact.items() if n >= copies and s not in found and abs(len(s) - len(sequence)) <= edits
            and edlib.align(s, sequence, k=edits)["editDistance"] >= 0]


def build(run, region, pieces, exact, workers=1, most=MOST_READS):
    """(consensus rows, consensus_reads rows, reads used). exact: {sequence: copies} in the whole run."""
    good = [p for p in pieces if p[0] <= READ_ERROR for _ in range(p[3])]
    if len(good) > most:
        good = random.Random(f"{run} {region}").sample(good, most)
    good.sort(key=lambda p: (p[0], p[1]))                         # best first: consensus() depends on the order
    found = nanopore.consensus([p[2] for p in good], workers=workers, members=True)
    names = {s for s, _ in found}
    rows, links = [], set()
    for s, members in found:
        edits = [edlib.align(good[i][2], s)["editDistance"] / len(s) for i in members]
        copies = exact.get(s, 0)
        strong = copies > 0 or (region == "ITS" and len(members) >= STRONG_ITS)
        key = sequence_key(s)
        rows.append((key, s, len(members), copies, "strong" if strong else "weak",
                     float(np.median([good[i][0] for i in members])), float(np.median(edits)), float(np.quantile(edits, 0.9)),
                     sorted(sequence_key(x) for x in absorbed(s, exact, names))))
        links.update((good[i][1], key) for i in members)
    return rows, sorted(links), len(good)


def make(run, directory, flanks_path, workers=1, most=MOST_READS):
    d = Path(directory)
    flanks = boundaries.load(flanks_path)
    rules = f"{Path(flanks_path).stem}+{boundaries.RULES}"
    con = duckdb.connect()
    con.execute(SCHEMA)
    cut_with = {r[0] for r in con.execute(f"select distinct rules from '{d / run}.observations.parquet'").fetchall()}
    if cut_with - {rules}:
        raise ValueError(f"{run} was cut with {', '.join(sorted(cut_with))}, not {rules}: run derive.py with this flank list first")
    reads = con.execute(f"""select read_no, sequence, copies, ee_mean from '{d / run}.reads.parquet'
        where kind::varchar in ('joined', 'single')""").fetchall()
    path = d / f"{run}.read_quality.parquet"
    quality = dict(con.execute(f"select read_no, quality7 from '{path}'").fetchall()) if path.exists() else {}
    report = {}
    for region, pieces in pieces_of(reads, quality, flanks).items():
        exact = dict(con.execute(f"""select sequence, sum(copies)::int from '{d / run}.observations.parquet'
            where region::varchar = ? and left_edge::varchar = 'closed' and right_edge::varchar = 'closed' group by 1""", [region]).fetchall())
        status, error = status_of(pieces)
        rows, links, used = build(run, region, pieces, exact, workers, most) if status in ("built", "experimental") else ([], [], 0)
        if rows:
            con.executemany(f"insert into consensus values (?, ?, {', '.join('?' * 9)}, ?, ?, ?)",
                            [(run, region, *r, METHOD, VERSION, rules) for r in rows])
            con.execute("create or replace temp table link (read_no integer, sequence_key uuid)")
            nos, keys = zip(*links)
            con.execute("insert into link select unnest(?::integer[]), unnest(?::uuid[])", [list(nos), [str(k) for k in keys]])
            con.execute("insert into consensus_reads select ?, ?, read_no, sequence_key, ?, ? from link order by read_no",
                        [run, region, METHOD, VERSION])
        good = sum(p[3] for p in pieces if p[0] is not None and p[0] <= READ_ERROR)
        con.execute("insert into consensus_runs values (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    [run, region, status, error, sum(p[3] for p in pieces), good, used, METHOD, VERSION, rules])
        report[region] = {"status": status, "error": error, "used": used, "consensus": len(rows),
                          "strong": sum(r[4] == "strong" for r in rows)}
    for table, name in (("consensus", "consensus"), ("consensus_reads", "consensus_reads"), ("consensus_runs", "consensus_run")):
        write_table(con, table, str(d / f"{run}.{name}.parquet"))
    return report


def support(con, out, consensus, observations, runs):
    """One row per consensus sequence and region. Experimental runs are left out, and so are mocks and negatives."""
    con.execute("create or replace table run_info as select * from read_csv(?, all_varchar = true)", [str(runs)])
    con.execute(f"""create or replace table consensus_support as
        with c as (select c.*, i.sample, i.study from read_parquet('{consensus}') c join run_info i using (run)
                   join read_parquet('{str(consensus).replace('.consensus.parquet', '.consensus_run.parquet')}') r using (run, region)
                   where r.status = 'built' and coalesce(i.control_role, 'sample') = 'sample'),
        e as (select distinct o.region::varchar region, substr(sha256(o.sequence), 1, 32)::uuid sequence_key, i.study
              from read_parquet('{observations}') o join run_info i using (run)
              where o.left_edge::varchar = 'closed' and o.right_edge::varchar = 'closed' and coalesce(i.control_role, 'sample') = 'sample')
        select c.sequence_key, c.region::varchar region, any_value(c.sequence) sequence, count(distinct c.sample)::int samples,
            count(distinct c.study)::int studies, (count(distinct c.sample) filter (c.strength = 'strong'))::int strong_samples,
            (count(distinct c.study) filter (c.strength = 'strong'))::int strong_studies,
            (count(distinct c.study) filter (e.study is null))::int studies_without_exact,
            any_value(c.method) as method, any_value(c.method_version) as method_version
        from c left join e on e.sequence_key = c.sequence_key and e.region = c.region::varchar and e.study = c.study
        group by 1, 2 order by 1, 2""")
    write_table(con, "consensus_support", str(out))


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="action", required=True)
    a = sub.add_parser("run")
    a.add_argument("run")
    a.add_argument("directory")
    a.add_argument("--flanks", required=True)
    a.add_argument("--workers", type=int, default=1)
    a.add_argument("--most-reads", type=int, default=MOST_READS)
    a = sub.add_parser("support")
    a.add_argument("out")
    for x in ("consensus", "observations", "runs"):
        a.add_argument("--" + x, required=True)
    a = p.parse_args()
    if a.action == "run":
        print(json.dumps(make(a.run, a.directory, a.flanks, a.workers, a.most_reads)))
    else:
        support(duckdb.connect(), a.out, a.consensus, a.observations, a.runs)


if __name__ == "__main__":
    main()
