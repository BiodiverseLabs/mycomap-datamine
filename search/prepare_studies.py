"""Collect the sequences of public studies that were found in two or more samples, for the search page.

    python prepare_studies.py OBSERVATIONS RUNS CATALOG_RUNS SAMPLE_TERMS STUDIES OUT_DIR

OBSERVATIONS  observations.parquet, one row per run, region and sequence (see sequences/)
RUNS          CSV with run, study and role. Negative controls and mock communities are not used.
CATALOG_RUNS  runs.parquet from catalog/, which says which BioSample a run belongs to
SAMPLE_TERMS  sample_terms.parquet from terms/
STUDIES       studies.parquet from catalog/, for the titles

Writes ITS1.pieces.tsv and ITS2.pieces.tsv (ID, open ends, bases) for `its-search build`, found.parquet (region, sequence,
sample, copies) and samples.parquet. A sequence cut at both boundaries anywhere counts as whole.
"""
import os
import sys

import duckdb

LEAST_SAMPLES = 2


def connect(path, memory=None):
    """A new DuckDB database in a file, so that tables larger than memory wait on the disk."""
    con = duckdb.connect(path)
    con.execute(f"set temp_directory = '{path}.tmp'; set preserve_insertion_order = false")
    if memory:
        con.execute(f"set memory_limit = '{memory}'")
    return con


def main(observations, runs, catalog, terms, studies, out, memory=None):
    os.makedirs(out, exist_ok=True)
    kept = os.path.join(out, "studies.duckdb")
    con = connect(kept, memory)
    con.execute(f"""create table used as
        select r.run, r.study, coalesce(nullif(k.biosample, ''), r.run) as sample
          from read_csv('{runs}') r left join '{catalog}' k using (run) where r.role = 'sample'""")
    con.execute(f"""create table counts as
        select region, sequence, sample, sum(copies)::int as copies, bool_or(left_edge = 'closed') as starts, bool_or(right_edge = 'closed') as stops,
               bool_or(left_edge = 'closed' and right_edge = 'closed') as whole
          from '{observations}' join used using (run) where region in ('ITS1', 'ITS2') group by all""")
    con.execute(f"""create table sequences as
        select region, sequence, case when bool_or(whole) then 0 else (not bool_or(starts))::int + 2 * (not bool_or(stops))::int end as open_ends
          from counts group by all having count(*) >= {LEAST_SAMPLES}""")
    con.execute(f"""copy (select region, sequence, sample, copies from counts semi join sequences using (region, sequence) order by all)
                    to '{out}/found.parquet' (format parquet, compression zstd)""")
    con.execute(f"""copy (
        select sample, any_value(u.study) as study, any_value(s.title) as title, any_value(t.state) as state, any_value(t.country) as country,
               any_value(t.material) as material, any_value(t.habitat) as habitat, any_value(t.host) as host, any_value(t.collected_from) as collected
          from used u left join '{terms}' t using (sample) left join '{studies}' s on s.study = u.study group by sample order by sample)
        to '{out}/samples.parquet' (format parquet)""")
    for region in ("ITS1", "ITS2"):
        con.execute(f"""copy (select sha256(sequence), open_ends, sequence from sequences where region = '{region}' order by 1)
                        to '{out}/{region}.pieces.tsv' (header false, delimiter '\t', quote '')""")
    print(con.sql("select region, open_ends, count(*) as sequences from sequences group by all order by all"))
    print(con.sql("select count(*) as samples, count(distinct study) as studies from (select distinct sample, study from used)"))
    con.close()
    os.remove(kept)


if __name__ == "__main__":
    if len(sys.argv) != 7:
        sys.exit(__doc__)
    main(*sys.argv[1:])
