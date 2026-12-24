"""Each study's own control samples, and which of the edition's sequences they also held. Writes pages/controls.json.

    python controls.py EDITION TABLES_DIR ROLES CONTROLS_DIR

EDITION       a folder that build.py or refresh.py is making. An edition in use never changes: make a new one.
TABLES_DIR    runs.parquet, sample_units.parquet and sample_terms.parquet, as for catalog.py
ROLES         run_roles.parquet (terms/)
CONTROLS_DIR  control_samples.parquet and control_sequences.parquet (controls/)

A run is a control if its own name says so, or else if its sample's record does. Where one record holds both controls and samples
("mixed"), only the runs' own names count. A control that nobody has read is listed without read counts: that is not a zero.

{study: {"samples": [...], "sequences": {sequence: [reads and runs in the negative controls, reads and runs in the positive ones]}}}
"""
import json
import os
import sqlite3
import sys

import duckdb

from catalog import STATUS, dump


def controls(edition, tables, roles, made):
    con = duckdb.connect()
    # Like the rest of a study's page, only the runs that made it a candidate: those of its best status.
    con.execute(f"""create table c as
        with r as (select run, study, biosample, {STATUS} as k, min({STATUS}) over (partition by study) as best
              from read_parquet('{tables}/runs.parquet') where (region_group like 'USA%' or region_group = 'Rest of North America') and study is not null),
          named as (select r.*, coalesce(u.sample_unit, r.run) as sample, t.sample_role_original as said,
              coalesce(o.control_role, case when t.sample_role in ('negative', 'mock') then t.sample_role end) as role
              from r left join '{tables}/sample_units.parquet' u using (run) left join '{roles}' o using (run)
              left join '{tables}/sample_terms.parquet' t on t.sample = coalesce(r.biosample, r.run) where k = best)
        select n.study, n.sample, n.biosample, n.run, case n.role when 'negative' then 'negative' else 'positive' end as kind,
               coalesce(s.words, n.said) as words, s.step, s.doubt, s.reads_opened, s.its1_reads, s.its2_reads
          from named n left join '{made}/control_samples.parquet' s on s.run = n.run where n.role is not null""")
    listed = con.execute("""select study, kind, any_value(words order by run) as words, any_value(step order by run) as step, any_value(doubt order by run) as doubt,
            any_value(biosample order by run) as biosample, min(run) as run, count(*)::int as runs, count(reads_opened)::int as runs_read,
            sum(reads_opened)::bigint as reads_opened, sum(its1_reads)::bigint as its1_reads, sum(its2_reads)::bigint as its2_reads
        from c group by study, sample, kind order by study, kind, words, run""")
    names = [d[0] for d in listed.description]
    out = {}
    for row in listed.fetchall():
        sample = {n: v for n, v in zip(names, row) if v is not None}
        out.setdefault(sample.pop("study"), {"samples": [], "sequences": {}})["samples"].append(sample)

    db = sqlite3.connect(f"file:{edition}/datamine.sqlite?mode=ro", uri=True)
    found = """select 1 from sequence q join found f on f.region = q.region and f.number = q.number join sample s on s.number = f.sample
        where q.id = ? and q.collection = 1 and s.study = ? limit 1"""
    for study, sequence, *counts in con.execute(f"""select study, lower(sequence_id), negative_reads, negative_runs, positive_reads, positive_runs
            from '{made}/control_sequences.parquet' order by all""").fetchall():
        if study in out and db.execute(found, (bytes.fromhex(sequence), study)).fetchone():
            out[study]["sequences"][sequence] = [n or 0 for n in counts]
    db.close()
    path = f"{edition}/pages/controls.json"
    if os.path.exists(path):
        os.remove(path)  # it may be a hard link to an older edition's file
    dump(path, out)
    return out


if __name__ == "__main__":
    if len(sys.argv) != 5:
        sys.exit(__doc__)
    if os.path.exists(f"{sys.argv[1]}/manifest.json"):
        sys.exit("this edition is finished, and an edition never changes")
    made = controls(*sys.argv[1:])
    print(json.dumps({"studies": len(made), "samples": sum(len(s["samples"]) for s in made.values()), "sequences": sum(len(s["sequences"]) for s in made.values())}))
