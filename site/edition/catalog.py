"""The catalog part of an edition: every study found so far, for the Studies page, the home page and the downloads.

    python catalog.py TABLES_DIR OUT_DIR

TABLES_DIR holds runs.parquet, studies.parquet, sample_units.parquet and sample_terms.parquet, as a weekly catalog release does
(https://github.com/BiodiverseLabs/mycomap-datamine/releases). The website's server runs this every week, so it needs only duckdb.

Samples are counted by sample_unit, not by BioSample: some submitters file every sample of a study under one BioSample.
Control samples count as samples, and are also counted by themselves, by the role that terms/ read from the submitters' labels.
Reads leave out runs that repeat_of marks as the same data deposited again.

Writes studies.json, groups.json, facts.json, map.json, datamine-studies.csv and datamine-runs.csv.gz.
"""
import json
import os
import sys

import duckdb

from geo import xy
from names import center

STATUS = """case when status = 'ready' then 0
    when status in ('check each run', 'ITS, organism unclear', 'labelled ITS, reads unclear') then 1
    when status = 'other organisms' then 2 else 3 end"""
# What a run's opened reads covered. "full" is ITS1, 5.8S and ITS2 from one molecule, in one read or as the two ends of a pair.
REGION = """case read_region when 'ITS1' then 'ITS1' when 'ITS2' then 'ITS2' when 'ITS1-5.8S-ITS2' then 'full' else 'unknown' end"""
REGIONS = ["ITS1", "ITS2", "full", "unknown"]
KEYS = ["ready", "check", "other", "not"]
LABELS = ["Ready for processing", "Still unclear", "Likely not fungal", "Likely another marker"]
PLATFORMS = {"ILLUMINA": "Illumina", "LS454": "454", "PACBIO_SMRT": "PacBio", "ION_TORRENT": "Ion Torrent", "ELEMENT": "Element",
             "OXFORD_NANOPORE": "Nanopore", "DNBSEQ": "DNBSEQ", "BGISEQ": "BGISEQ"}
# A cell that starts like a formula would run when the file is opened in a spreadsheet.
SAFE = "case when regexp_matches({0}, '^[=+@-]') then '''' || {0} else {0} end"


def dump(path, value):
    with open(path, "w") as f:
        json.dump(value, f, ensure_ascii=False, separators=(",", ":"), default=str)


# What the Studies page filters by, as (name, the value or values of one run). A sample with several runs has the values of all of them.
FILTERS = [("place", "[state, country]"), ("platform", "[platform]"), ("sampled", "[material_group]"), ("habitat", "[habitat_term]"), ("host", "[host_group]"), ("region", "[nullif(read_region, '')]")]


def groups(con, studies):
    """How many samples of each study share the same values, so that the Studies page can count those that fit its filters.

    {"values": {filter: [[value, ...], ...]}, "studies": [[[samples, position in values.place, in values.platform, ...], ...], ...]}, in the order of studies.json.
    """
    names = [n for n, _ in FILTERS]
    held = ", ".join(f"list_sort(list_distinct(list_filter(flatten(list({values})), lambda x: x is not null))) as {n}" for n, values in FILTERS)
    rows = con.execute(f"""with a as (select *, min(k) over (partition by study) as best from r),
        one as (select study, sample, {held} from a where k = best group by study, sample)
        select study, count(*)::int as n, {', '.join(names)} from one group by all order by study, n desc, {', '.join(names)}""").fetchall()
    known, out = {n: {} for n in names}, {s["id"]: [] for s in studies}
    for study, n, *values in rows:
        values[1] = [PLATFORMS.get(p, p) for p in values[1]]
        out[study].append([n, *(known[name].setdefault(tuple(v), len(known[name])) for name, v in zip(names, values))])
    return {"values": {n: [list(v) for v in known[n]] for n in names}, "studies": list(out.values())}


THREE = "('USA', 'Canada', 'Mexico')"  # shown by state and province


def main(tables, out):
    os.makedirs(out, exist_ok=True)
    con = duckdb.connect()
    con.execute(f"""create table r as
        select r.* exclude (reads) replace (case when r.state = 'Distrito Federal' then 'Ciudad de México' else r.state end as state), {STATUS} as k, r.study || ' ' || coalesce(u.sample_unit, r.run) as sample,
               u.sample_unit, u.repeat_of, u.read_count, case when u.repeat_of is null then u.read_count end as reads, t.material_group, t.material, t.habitat as habitat_term,
               t.host_group, t.host as host_term, t.sample_role
          from '{tables}/runs.parquet' r left join '{tables}/sample_units.parquet' u on u.run = r.run left join '{tables}/sample_terms.parquet' t on t.sample = coalesce(r.biosample, r.run)
         where (r.region_group like 'USA%' or r.region_group = 'Rest of North America') and r.study is not null""")
    if not con.execute("select count(*) from r where k = 0").fetchone()[0]:
        sys.exit("the catalog has no run ready for processing: these are not catalog tables")

    con.execute(f"""create table s as
        with a as (select *, min(k) over (partition by study) as best from r)
        select a.study as id, any_value(s.bioproject) as bioproject, any_value(s.title) as title, any_value(s.center_name) as center,
               any_value(best) as k, list_sort(list(distinct coalesce(a.state, a.country))) as places, list_sort(list(distinct a.country)) as countries,
               coalesce(string_agg(distinct nullif(a.read_region, ''), ', ' order by nullif(a.read_region, '')), '') as region, list_sort(list(distinct platform)) as platforms,
               coalesce(list_sort(list(distinct material_group) filter (material_group is not null)), []) as sampled,
               coalesce(list_sort(list(distinct habitat_term) filter (habitat_term is not null)), []) as habitats,
               coalesce(list_sort(list(distinct host_group) filter (host_group is not null)), []) as hosts,
               count(distinct a.sample)::int as samples, count(distinct a.sample) filter (sample_role = 'negative')::int as negative_controls,
               count(distinct a.sample) filter (sample_role = 'mock')::int as mock_communities, sum(a.reads)::bigint as reads,
               count(a.read_count) < .95 * count(*) as reads_partial, round(100 * avg((lat is not null)::int))::int as coordinates,
               round(100 * avg(has_date::int))::int as dated, year(min(a.released))::int as released
          from a join '{tables}/studies.parquet' s on s.study = a.study where a.k = best group by a.study""")
    rows = con.execute("select * from s order by samples desc, id")
    names = [d[0] for d in rows.description]
    studies = []
    for row in rows.fetchall():
        s = dict(zip(names, row))
        s["status"] = KEYS[s.pop("k")]
        s["center"] = center(s["center"])
        s["platforms"] = [PLATFORMS.get(p, p) for p in s["platforms"] or []]
        studies.append(s)
    dump(f"{out}/studies.json", studies)
    dump(f"{out}/groups.json", groups(con, studies))

    ready = "from r where k = 0"
    # Each dot: x, y, samples, place, and its studies as [position in studies.json, samples there], the largest first.
    at = {s["id"]: i for i, s in enumerate(studies)}
    points = con.execute(f"""select x, y, sum(n)::int, arg_max(place, n), list([study, n::varchar] order by n desc, study) from (
        select round(lat * 3) / 3 as y, round(lon * 3) / 3 as x, study, count(distinct sample) as n, mode(coalesce(state, country)) as place
          {ready} and location_flag is null and lat is not null group by all) group by x, y order by 3 desc, y, x""").fetchall()
    dump(f"{out}/map.json", [[*xy(lon, lat), n, place, [[at[s], int(m)] for s, m in found]] for lon, lat, n, place, found in points])
    one = lambda q: con.execute(q).fetchone()

    # A sample's region is unknown only if none of its runs shows one. Its year is that of its first run.
    con.execute(f"""create view shown as select *, min(year(released)) over (partition by sample) as year,
        {REGION} as shows, bool_or({REGION} <> 'unknown') over (partition by sample) as clear {ready}""")

    def usage(region):
        """The ready samples of one region, or of all: totals, samples per year of release, and the studies with the most samples."""
        runs = "from shown where " + (f"shows = '{region}' and (shows <> 'unknown' or not clear)" if region else "true")
        n = one(f"select count(distinct study), count(distinct sample), coalesce(sum(reads), 0)::bigint {runs}")
        years = con.execute(f"select year, count(distinct sample) {runs} and year is not null group by 1 order by 1").fetchall()
        largest = con.execute(f"""select s.id, s.title, s.places, s.region, s.released, a.samples
            from (select study, count(distinct sample)::int as samples {runs} group by 1) a join s on s.id = a.study order by a.samples desc, s.id limit 5""")
        names = [d[0] for d in largest.description]
        return {"studies": n[0], "samples": n[1], "reads": n[2], "years": years, "largest": [dict(zip(names, row)) for row in largest.fetchall()]}

    # Of the ready samples, not of their runs: a sample counts if any of its runs has the value.
    con.execute(f"""create view held as select bool_or(lat is not null) as coordinates, bool_or(has_date) as dated, bool_or(state is not null) as state,
        bool_or(material_group is not null) as sampled, bool_or(habitat_term is not null) as habitat, bool_or(host_group is not null) as host {ready} group by sample""")
    shares = lambda *of: one("select " + ", ".join(f"round(100 * avg(coalesce({x}, false)::int))::int" for x in of) + " from held")
    dump(f"{out}/facts.json", {
        "date": one("select max(released) from r")[0],
        "status": [[KEYS[k], *v] for k, *v in con.execute(
            "select k, count(distinct study), count(distinct sample), round(sum(sra_mb) / 1e6, 2) from r group by 1 order by 1").fetchall()],
        # Pairs count once. About 1 run in 100 comes without a count, so this is a little low.
        "reads": one(f"select sum(reads)::bigint {ready}")[0],
        "coordinates_dates_states": shares("coordinates", "dated", "state"),
        "terms": shares("sampled", "habitat", "host"),
        "states": con.execute(f"select country, state, count(distinct sample) as n {ready} and state is not null and country in {THREE} group by all order by n desc, state").fetchall(),
        # The other countries and territories are listed whole: few of their samples name a part.
        "countries": con.execute(f"select country, count(distinct sample) as n {ready} and country not in {THREE} group by all order by n desc, country").fetchall(),
        # A study can use several regions, so studies do not add up to the total. Nor quite do samples: a few were read in two regions.
        "regions": {"all": usage(None), **{g: usage(g) for g in REGIONS}},
    })

    con.execute("alter table s add column submitter varchar")
    con.executemany("update s set submitter = ? where id = ?", [(s["center"], s["id"]) for s in studies])
    con.execute(f"""copy (select {SAFE.format("coalesce(title, '')")} as title, id as study, bioproject, {SAFE.format("coalesce(submitter, '')")} as submitter, array_to_string(places, '; ') as places, region as its_region,
        array_to_string(platforms, '; ') as platforms, array_to_string(sampled, '; ') as sampled_from, array_to_string(habitats, '; ') as habitats,
        array_to_string(hosts, '; ') as hosts, samples, negative_controls, mock_communities, reads, reads_partial as reads_incomplete, coordinates as percent_with_coordinates, dated as percent_with_date,
        {LABELS}[k + 1] as status, released as first_released from s order by samples desc, id) to '{out}/datamine-studies.csv' (header)""")
    con.execute(f"""copy (select run, study, bioproject, biosample, sample_unit, repeat_of as same_data_as, read_count, {LABELS}[k + 1] as status, read_region as its_region, platform, country, state,
        round(lat, 4) as latitude, round(lon, 4) as longitude, {SAFE.format("collection_date")} as collection_date, released, sra_mb, material_group as sampled_from,
        material, habitat_term as habitat, {SAFE.format("host_term")} as host, sample_role from r order by study, run)
        to '{out}/datamine-runs.csv.gz' (header, compression gzip)""")
    return len(studies)


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    print(f"{main(*sys.argv[1:]):,} studies")
