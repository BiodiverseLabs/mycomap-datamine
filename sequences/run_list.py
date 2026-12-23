"""List the runs to count, with the real sample and control role of each, for totals.py and match_partials.py.

  python run_list.py CATALOG_DIR TERMS_DIR runs.csv [--groups study_groups.parquet] [--copies copies.parquet]

CATALOG_DIR holds runs.parquet and sample_units.parquet (../catalog), TERMS_DIR sample_terms.parquet and run_roles.parquet
(../terms). Only ready runs are listed.

sample is the catalog's sample_unit, not the BioSample: some studies filed all their samples under one BioSample. sample_from
says how it was found: 'record' is the BioSample as registered, 'registered again' joins BioSamples made for repeat sequencing
of one sample, and the rest are best estimates from names. biosample is kept to look up place and habitat. A run that repeats
the data of another listed run is left out, so its reads count once.

--groups and --copies come from ../catalog/copied_studies.py. study_group joins studies that hold the same data, and it is what the
counting code counts as a study. --copies names runs deposited again under another study (columns run, copy_of), which are left out
like other repeats. Give it only confirmed copies.
"""
import argparse

import duckdb

QUERY = """with recursive ready as (select r.*, u.sample_unit, u.unit_from, u.repeat_of
      from read_parquet($catalog || '/runs.parquet') r left join read_parquet($catalog || '/sample_units.parquet') u using (run)
      where r.status = 'ready'),
    terms as (select sample, any_value(sample_role) sample_role from read_parquet($terms || '/sample_terms.parquet') group by sample
      having count(distinct sample_role) = 1),
    direct as (select run, repeat_of original from ready where repeat_of is not null union select run, copy_of from copies),
    repeats as (select * from direct union select r.run, d.original from repeats r join direct d on d.run = r.original)
    select run, coalesce(sample_unit, biosample) as sample, biosample, ready.study,
      case when o.control_role is not null then o.control_role
           when t.sample_role in ('sample', 'mock', 'negative') then t.sample_role else 'unknown' end control_role,
      platform, center_name center, coalesce(unit_from, 'record') sample_from,
      coalesce(g.study_group, ready.study) study_group
    from ready left join read_parquet($terms || '/run_roles.parquet') o using (run) left join terms t on t.sample = ready.biosample
      left join groups g on g.study = ready.study
    where run not in (select run from repeats where original in (select run from ready))
    order by ready.study, run"""


def run_list(con, catalog, terms, groups=None, copies=None):
    for name, path, columns in (("groups", groups, "study, study_group"), ("copies", copies, "run, copy_of")):
        empty = "select " + ", ".join(f"null::varchar {c}" for c in columns.split(", ")) + " where false"
        con.execute(f"create or replace temp table {name} as " + (f"select {columns} from read_parquet('{path}')" if path else empty))
    loops = con.execute("""with recursive w as (select run, copy_of from copies union select w.run, c.copy_of from w join copies c on c.run = w.copy_of)
        select count(*) from w where run = copy_of""").fetchone()[0]
    if loops:
        raise SystemExit(f"{loops} runs are listed as copies of themselves, so none of them would be counted")
    con.execute("create or replace table run_list as " + QUERY, {"catalog": str(catalog), "terms": str(terms)})
    return con.table("run_list")


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("catalog")
    p.add_argument("terms")
    p.add_argument("out")
    p.add_argument("--groups")
    p.add_argument("--copies")
    a = p.parse_args()
    con = duckdb.connect()
    run_list(con, a.catalog, a.terms, a.groups, a.copies)
    con.execute(f"copy run_list to '{a.out}' (header)")
    print("%d runs, %d samples in %d BioSamples, %d studies in %d groups" % con.execute(
        "select count(*), count(distinct sample), count(distinct biosample), count(distinct study), count(distinct study_group) from run_list").fetchone())
    print(dict(con.execute("select control_role, count(*) from run_list group by 1").fetchall()))


if __name__ == "__main__":
    main()
