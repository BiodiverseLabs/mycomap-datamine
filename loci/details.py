"""What the archives say of the runs whose 18S or 28S was counted, in the same tables as the ITS catalog.

    python details.py --raw raw --runs runs.csv --loci run_loci.parquet --out out [--scope world]

`raw` is the folder that ../catalog/fetch.sh fills, `runs.csv` lists the runs (a column named run), and run_loci.parquet is from find.py. The places,
dates and fields are read by the rules of ../catalog/build.py, so that one sample is described the same way in both. OUT gets runs.parquet,
studies.parquet and sample_units.parquet, for ../terms/clean.py and for the website's site/edition/loci.py. In sample_units, `loci` names what each
run holds: 18S, 28S (an operon read holds both), or another locus as rules.py names it.
"""
import argparse
import sys
from pathlib import Path

import duckdb

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "catalog"))
import build  # noqa: E402
import rules  # noqa: E402  the ITS catalog's, not the ones beside this file

TSV = "delim='\t', header=true, quote='', escape='', all_varchar=true, null_padding=true, strict_mode=false"


def load(con, raw, runs):
    """The tables build.load makes, for the listed runs only and whatever they say of their marker."""
    con.execute(f"create or replace table wanted as select distinct run as acc from read_csv('{runs}', header=true, all_varchar=true)")
    for table, key, folder in (("ena_run", "run_accession", "amplicon"), ("ena_study", "study_accession", "studies")):
        only = "where run_accession in (select acc from wanted)" if table == "ena_run" else ""
        name = "acc" if table == "ena_run" else key
        con.execute(f"""create or replace table {table} as select {key} {name}, any_value(columns(* exclude {key}))
            from read_csv('{raw}/ena/{folder}/*.tsv.gz', {TSV}) {only} group by 1""")
    con.execute("create or replace table fungal_taxon as select acc from wanted where false")
    con.execute("create or replace table named_its as select acc from wanted where false")
    con.execute(f"""create or replace table ncbi_country as
        select geo_loc_name_country_calc country, mode(geo_loc_name_country_continent_calc) region from read_parquet('{raw}/ncbi/*') group by 1""")
    con.execute(f"""create or replace table base as
        select acc, assay_type, center_name, experiment, sample_name, instrument, librarylayout, librarysource,
          platform, biosample, organism, sra_study, bioproject, releasedate, mbytes, mbases, avgspotlen, library_name,
          collection_date_sam[1] collection_date, geo_loc_name_country_calc country_ncbi, false other_strategy,
          list_filter(attributes, lambda a: a.k not in ('primary_search', 'bases', 'bytes', 'run_file_create_date') and not a.k like '%email%') attrs
        from read_parquet('{raw}/ncbi/*') where acc in (select acc from wanted)""")


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    for name in ("raw", "runs", "loci", "out"):
        p.add_argument(f"--{name}", type=Path, required=True)
    p.add_argument("--memory", default="10GB")
    p.add_argument("--scope", choices=["north-america", "world"], default="north-america", help="which places to look in, as in ../catalog/build.py")
    a = p.parse_args()
    a.out.mkdir(parents=True, exist_ok=True)
    con = duckdb.connect()
    con.execute(f"set memory_limit='{a.memory}'; set temp_directory='{a.out}/tmp'; set preserve_insertion_order=false")
    rules.register(con)
    load(con, a.raw, a.runs)
    build.evidence(con)
    build.load_calls(con, None)
    con.execute("create or replace view ev_all as select * replace ('other locus' as evidence) from ev")
    build.place(con, a.raw, a.scope == "world")
    con.execute("alter table runs add column status varchar; update runs set status = 'ready'")
    con.execute(f"copy (select * from runs order by run) to '{a.out}/runs.parquet' (compression zstd)")
    con.execute(f"""copy (select study, any_value(r.bioproject) bioproject, any_value(study_title) title, any_value(study_abstract) abstract,
        any_value(center_name) center_name, min(released) first_released from runs r left join study_txt s on s.sra_study = r.study group by 1 order by 1)
        to '{a.out}/studies.parquet' (compression zstd)""")
    con.execute(f"""copy (select run, any_value(sample_unit) sample_unit, any_value(repeat_of) repeat_of, any_value(read_count) read_count,
          list_sort(list(distinct held)) loci
        from (select *, unnest(case locus when 'SSU' then ['18S'] when 'LSU' then ['28S'] when 'rDNA operon' then ['18S', '28S'] else [locus] end) held
              from '{a.loci}' where target in ('fungi', 'mixed')) where run in (select acc from wanted) group by run order by run)
        to '{a.out}/sample_units.parquet' (compression zstd)""")
    asked, found = con.execute("select (select count(*) from wanted), (select count(*) from runs)").fetchone()
    print(f"{found:,} of {asked:,} runs described")


if __name__ == "__main__":
    main()
