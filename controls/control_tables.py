"""List each study's labelled controls, and the sequences found in them. Facts only: nothing is judged, flagged or removed.

    python control_tables.py --runs runs.parquet --roles run_roles.parquet --terms sample_terms.parquet --out DIR
        [--observations 'OBS/*.parquet' --reads-opened opened.csv] [--doubts doubts.csv]

runs.parquet: the catalog. run_roles.parquet and sample_terms.parquet: from ../terms. The
first marks runs by their own name or title, the second marks samples by their record, and a control may be in only one. observations: as in ../sequences/schema.sql, for the control runs.
opened.csv: run, reads_opened, one row per control run that was read, so that a run with no ITS is not mistaken for one never read.
"""
import argparse
import os
from pathlib import Path

import duckdb

# What the submitter's words say about the step a control checks. First match wins.
STEPS = [("extraction", r"extract|(^|[^a-z])(kit|ext)([^a-z]|$)"), ("PCR", r"pcr|ntc|no.?template|template.?control"),
         ("field or sampling", r"field|sampling|swab"), ("sequencing", r"sequencing (blank|negative)")]
BASIS = {"library_name": "library name", "experiment_title": "experiment title", "sample_name": "sample name", "sample_title": "sample title", "isolation_source": "isolation source",
         "host_text": "host field", "env_medium": "environmental medium", "description": "sample description", "organism": "organism name"}


def words(original):
    """The submitter's words, without the "Illumina MiSeq sequencing: " that the archive puts in front of a title."""
    return f"regexp_replace({original}, '^[A-Za-z0-9 .+]+ sequencing: ', '')"


def build(con, runs, roles, terms, observations=None, opened=None, doubts=None):
    con.execute("create or replace temp table seen (run varchar, region varchar, sequence varchar, reads bigint)")
    if observations:
        con.execute("""insert into seen select run, region::varchar, sequence, sum(copies - copies_mate) from read_parquet(?)
            where left_edge::varchar = 'closed' and right_edge::varchar = 'closed' and region::varchar in ('ITS1', 'ITS2') group by all""", [str(observations)])
    con.execute("create or replace temp table opened (run varchar, reads_opened bigint)")
    if opened:
        con.execute("insert into opened select run, reads_opened from read_csv(?, types = {'run': 'varchar'})", [str(opened)])
    con.execute("create or replace temp table doubts (study varchar, control_role varchar, doubt varchar)")
    if doubts:
        con.execute("insert into doubts select study, control_role, doubt from read_csv(?, all_varchar = true)", [str(doubts)])
    step = " ".join(f"when regexp_matches(lower(words), '{pattern}') then '{name}'" for name, pattern in STEPS)
    basis = " ".join(f"when '{k}' then '{v}'" for k, v in BASIS.items())
    # A sample marked "mixed" holds real runs and controls; run_roles says which are which, so its other runs are left out
    con.execute(f"""create or replace table control_samples as with ready as (
            select study, coalesce(biosample, run) sample, run from read_parquet(?) where status = 'ready' and study is not null),
        by_run as (select ready.*, control_role, control_role_original, control_role_from from ready join read_parquet(?) using (run)),
        marked as (from by_run union all by name select ready.*, sample_role control_role, sample_role_original control_role_original,
                sample_role_from control_role_from from ready join (select sample, sample_role, sample_role_original, sample_role_from from read_parquet(?)
                where sample_role in ('negative', 'mock')) using (sample) where run not in (select run from by_run)),
        c as (
            select study, sample, run, control_role, {words('control_role_original')} words,
                case control_role_from {basis} else control_role_from end known_from
            from marked),
        n as (select run, sum(reads) filter (region = 'ITS1') its1, sum(reads) filter (region = 'ITS2') its2 from seen group by run)
        select c.study, c.sample, c.run, case c.control_role when 'negative' then 'negative' else 'positive' end kind, words,
            case when c.control_role = 'negative' then case {step} end end step, known_from, d.doubt, reads_opened,
            case when reads_opened is not null then coalesce(its1, 0) end::bigint its1_reads,
            case when reads_opened is not null then coalesce(its2, 0) end::bigint its2_reads
        from c left join n using (run) left join opened using (run) left join doubts d on d.study = c.study and d.control_role = c.control_role
        order by study, kind, run""", [str(runs), str(roles), str(terms)])
    con.execute("""create or replace table control_sequences as select study, sha256(sequence) sequence_id, region,
            coalesce(sum(reads) filter (kind = 'negative'), 0)::bigint negative_reads, count(*) filter (kind = 'negative') negative_runs,
            coalesce(sum(reads) filter (kind = 'positive'), 0)::bigint positive_reads, count(*) filter (kind = 'positive') positive_runs
        from seen join control_samples using (run) where reads_opened is not null group by all order by study, region, sequence_id""")


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    for name in ("runs", "roles", "terms", "out"):
        p.add_argument(f"--{name}", required=True)
    for name in ("observations", "reads-opened", "doubts"):
        p.add_argument(f"--{name}")
    a = p.parse_args()
    if bool(a.observations) != bool(a.reads_opened):
        p.error("--observations and --reads-opened go together")
    con = duckdb.connect()
    build(con, a.runs, a.roles, a.terms, a.observations, a.reads_opened, a.doubts)
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    for name in ("control_samples", "control_sequences"):
        con.execute(f"copy {name} to '{out / name}.parquet.tmp' (format parquet)")
        os.replace(out / f"{name}.parquet.tmp", out / f"{name}.parquet")


if __name__ == "__main__":
    main()
