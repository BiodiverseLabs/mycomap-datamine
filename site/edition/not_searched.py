"""Why some samples that the catalog counts can't be searched, for each study's page.

    python not_searched.py CATALOG RUNS SAMPLES COPIES OUT.json [LOCI LOCI_RUNS LOCI_COUNTED]

CATALOG  runs.parquet and sample_units.parquet (catalog/)
RUNS     the runs that were counted, with control_role (sequences/run_list.py)
SAMPLES  runs.parquet that public.py wrote, the runs whose reads were in the edition
COPIES   copies.parquet: runs that hold the same reads as another one (run, copy_of)
LOCI, LOCI_RUNS and LOCI_COUNTED are for an edition that loci.py added 18S and 28S to: its --catalog, --runs and --counted. A sample that is searched for
         one gene is searched, even if its ITS is a copy.

OUT gets, for each study with a sample left out: {study: {"copies": 1500, "copied_from": [["SRP463592", 1400], ...], "repeats": 9, "negative": 10, "mock": 0,
"unclear": 85, "broken": 1, "unread": 2}}. A sample is counted once, under the first of these that is true: it was deposited again under another study or in
this one, it is a control, its label doesn't say whether it is one, its files in the archive are missing or incomplete ("broken"), or its reads are of genes or
regions that DataMine doesn't compare ("unread"). The rest were not collected yet; the site works that number out, because the weekly catalog goes on growing.
"""
import json
import sys

import duckdb

NORTH_AMERICA = "(region_group like 'USA%' or region_group = 'Rest of North America') and study is not null"
# A run without a size has no complete file in its archive: ENA lists it without one, or NEON stores an empty file for one read direction.
BROKEN = "(fastq_bytes is null and sra_mb is null or coalesce(reads = 0, false))"
READY = "select run, study, study || ' ' || coalesce(sample_unit, run) as sample, repeat_of, {its} as its, " + BROKEN + " as broken from '{catalog}/runs.parquet' left join '{catalog}/sample_units.parquet' using (run) where " + NORTH_AMERICA
LISTED = "select run, control_role from read_csv('{runs}', all_varchar = true)"
READ = "select run from '{samples}' where role = 'sample'"
QUERY = """with recursive ready as ({ready}),
    direct as (select run, any_value(original) as original from (select run, repeat_of as original from ready where repeat_of is not null union all select run, copy_of from '{copies}') group by run),
    -- A copy of a copy leads to the run that was kept.
    chain as (select run, original, 1 as step from direct union all select c.run, d.original, step + 1 from chain c join direct d on d.run = c.original where step < 20),
    kept as (select run, arg_max(original, step) as original from chain group by run),
    listed as ({listed}),
    read as ({read}),
    known as (select r.sample, r.study, r.its, r.broken, o.study as original_study, l.control_role as role, r.run in (from read) as searched, k.original in (from read) as searched_there
      from ready r left join kept k on k.run = r.run left join listed l on l.run = coalesce(k.original, r.run) left join (select run, study from '{catalog}/runs.parquet') o on o.run = k.original),
    one as (select sample, any_value(study) as study, bool_or(searched) as searched, bool_or(its) as its, bool_and(broken) as broken,
        -- The study that holds most of its reads, if the sample is only searched there.
        mode(original_study) filter (searched_there) as original, bool_or(role = 'negative') as negative, bool_or(role = 'mock') as mock, bool_or(role = 'unknown') as unclear
      from known group by sample)
    select study, case when original <> study then 'copies' when original = study then 'repeats' when negative then 'negative' when mock then 'mock' when unclear then 'unclear' when broken then 'broken' when not its then 'unread' end as why,
        case when original <> study then original end as original, count(*)::int as n
      from one where not coalesce(searched, false) group by all having why is not null order by study, why, n desc, original"""


def main(catalog, runs, samples, copies, out, loci=None, loci_runs=None, loci_counted=None):
    ready, listed, read = READY.format(catalog=catalog, its="true") + " and status = 'ready'", LISTED.format(runs=runs), READ.format(samples=samples)
    if loci:
        # A run in both goes by what the ITS catalog calls its sample, as in catalog.py.
        ready = f"with i as ({ready}) from i union all select * from ({READY.format(catalog=loci, its='false')}) where run not in (select run from i)"
        listed = f"with i as ({listed}) from i union all select * from ({LISTED.format(runs=loci_runs)}) where run not in (select run from i)"
        read += f" union select run from '{loci_counted}/runs.parquet' semi join '{loci_counted}/totals.parquet' using (run) where role = 'sample'"
    found = {}
    for study, why, original, n in duckdb.sql(QUERY.format(catalog=catalog, copies=copies, ready=ready, listed=listed, read=read)).fetchall():
        s = found.setdefault(study, {})
        s[why] = s.get(why, 0) + n
        if original:
            s.setdefault("copied_from", []).append([original, n])
    with open(out, "w") as f:
        json.dump(found, f, separators=(",", ":"))


if __name__ == "__main__":
    if len(sys.argv) not in (6, 9):
        sys.exit(__doc__)
    main(*sys.argv[1:])
