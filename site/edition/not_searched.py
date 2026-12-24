"""Why some samples that the catalog counts can't be searched, for each study's page.

    python not_searched.py CATALOG RUNS SAMPLES COPIES OUT.json

CATALOG  runs.parquet and sample_units.parquet (catalog/)
RUNS     the runs that were counted, with control_role (sequences/run_list.py)
SAMPLES  runs.parquet that public.py wrote, the runs whose reads were in the edition
COPIES   copies.parquet: runs that hold the same reads as another one (run, copy_of)

OUT gets, for each study with a sample left out: {study: {"copies": 1500, "copied_from": [["SRP463592", 1400], ...], "repeats": 9, "negative": 10, "mock": 0,
"unclear": 85}}. A sample is counted once, under the first of these that is true: it was deposited again under another study or in this one, it is a control, or
its label doesn't say whether it is one. The rest were not collected yet; the site works that number out, because the weekly catalog goes on growing.
"""
import json
import sys

import duckdb

QUERY = """with recursive ready as (select run, study, study || ' ' || coalesce(sample_unit, run) as sample, repeat_of
      from '{catalog}/runs.parquet' left join '{catalog}/sample_units.parquet' using (run) where status = 'ready' and (region_group like 'USA%' or region_group = 'Rest of North America') and study is not null),
    direct as (select run, any_value(original) as original from (select run, repeat_of as original from ready where repeat_of is not null union all select run, copy_of from '{copies}') group by run),
    -- A copy of a copy leads to the run that was kept.
    chain as (select run, original, 1 as step from direct union all select c.run, d.original, step + 1 from chain c join direct d on d.run = c.original where step < 20),
    kept as (select run, arg_max(original, step) as original from chain group by run),
    listed as (select run, control_role from read_csv('{runs}', all_varchar = true)),
    read as (select run from '{samples}' where role = 'sample'),
    known as (select r.sample, r.study, o.study as original_study, l.control_role as role, k.run is not null as copied, read.run is not null as searched
      from ready r left join kept k on k.run = r.run left join listed l on l.run = coalesce(k.original, r.run) left join read on read.run = coalesce(k.original, r.run)
        left join (select run, study from '{catalog}/runs.parquet') o on o.run = k.original),
    one as (select sample, any_value(study) as study, bool_or(searched and not copied) as searched,
        -- The study that holds most of its reads, if the sample is only searched there.
        mode(original_study) filter (copied and searched) as original, bool_or(role = 'negative') as negative, bool_or(role = 'mock') as mock, bool_or(role = 'unknown') as unclear
      from known group by sample)
    select study, case when original <> study then 'copies' when original = study then 'repeats' when negative then 'negative' when mock then 'mock' when unclear then 'unclear' end as why,
        case when original <> study then original end as original, count(*)::int as n
      from one where not coalesce(searched, false) group by all having why is not null order by study, why, n desc, original"""


def main(catalog, runs, samples, copies, out):
    found = {}
    for study, why, original, n in duckdb.sql(QUERY.format(catalog=catalog, runs=runs, samples=samples, copies=copies)).fetchall():
        s = found.setdefault(study, {})
        s[why] = s.get(why, 0) + n
        if original:
            s.setdefault("copied_from", []).append([original, n])
    with open(out, "w") as f:
        json.dump(found, f, separators=(",", ":"))


if __name__ == "__main__":
    if len(sys.argv) != 6:
        sys.exit(__doc__)
    main(*sys.argv[1:])
