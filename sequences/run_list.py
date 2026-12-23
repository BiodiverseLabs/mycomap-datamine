"""List the runs to count, with the real sample and control role of each, for totals.py and match_partials.py.

  python run_list.py CATALOG_DIR TERMS_DIR runs.csv

CATALOG_DIR holds runs.parquet and sample_units.parquet (../catalog), TERMS_DIR sample_terms.parquet and run_roles.parquet
(../terms). Only ready runs are listed.

sample is the catalog's sample_unit, not the BioSample: some studies filed all their samples under one BioSample. sample_from
says how it was found: 'record' is the BioSample as registered, 'registered again' joins BioSamples made for repeat sequencing
of one sample, and the rest are best estimates from names. biosample is kept to look up place and habitat. A run that repeats
the data of another listed run is left out, so its reads count once: the catalog finds those inside a study, and copied_runs.csv
lists runs filed again under another study, found by comparing the sequences and counts of every run searched so far.
"""
import argparse
from pathlib import Path

import duckdb

COPIED = Path(__file__).with_name("copied_runs.csv")
QUERY = """with ready as (select r.*, u.sample_unit, u.unit_from, coalesce(c.copy_of, u.repeat_of) as repeat_of
      from read_parquet($catalog || '/runs.parquet') r left join read_parquet($catalog || '/sample_units.parquet') u using (run)
        left join read_csv($copied, header = true, all_varchar = true) c using (run)
      where r.status = 'ready'),
    terms as (select sample, any_value(sample_role) sample_role from read_parquet($terms || '/sample_terms.parquet') group by sample
      having count(distinct sample_role) = 1)
    select run, coalesce(sample_unit, biosample) as sample, biosample, study,
      case when o.control_role is not null then o.control_role
           when t.sample_role in ('sample', 'mock', 'negative') then t.sample_role else 'unknown' end control_role,
      platform, center_name center, coalesce(unit_from, 'record') sample_from
    from ready left join read_parquet($terms || '/run_roles.parquet') o using (run) left join terms t on t.sample = ready.biosample
    where repeat_of is null or repeat_of not in (select run from ready)
    order by study, run"""


def run_list(con, catalog, terms, copied=COPIED):
    con.execute("create or replace table run_list as " + QUERY, {"catalog": str(catalog), "terms": str(terms), "copied": str(copied)})
    return con.table("run_list")


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("catalog")
    p.add_argument("terms")
    p.add_argument("out")
    a = p.parse_args()
    con = duckdb.connect()
    run_list(con, a.catalog, a.terms)
    con.execute(f"copy run_list to '{a.out}' (header)")
    print("%d runs, %d samples in %d BioSamples, %d studies" % con.execute(
        "select count(*), count(distinct sample), count(distinct biosample), count(distinct study) from run_list").fetchone())
    print(dict(con.execute("select control_role, count(*) from run_list group by 1").fetchall()))


if __name__ == "__main__":
    main()
