"""The catalog part of an edition: every study found so far, for the Studies page, the home page and the downloads.

    python catalog.py TABLES_DIR OUT_DIR [LOCI_DIR]

TABLES_DIR holds runs.parquet, studies.parquet, sample_units.parquet and sample_terms.parquet, as a weekly catalog release does
(https://github.com/BiodiverseLabs/mycomap-datamine/releases). The website's server runs this every week, so it needs only duckdb.

LOCI_DIR holds the same tables for the runs of 18S, 28S and other genes (loci/ in an edition, see loci.py), whose sample_units.parquet also names each
run's `loci`. A run in both holds ITS and other genes together. A sample and a run count once however many loci they hold, except where a count is
given for each locus. Then studies.json, groups.json, facts.json and the downloads say which locus each study was read for.

Samples are counted by sample_unit, not by BioSample: some submitters file every sample of a study under one BioSample.
Control samples count as samples of their study, and are also counted by themselves, by the role that terms/ read from the submitters' labels. The totals
in facts.json and the map count ordinary samples alone, but the reads and sizes there hold those of the controls too.
Reads and sizes leave out runs that repeat_of marks as the same data deposited again.
The totals in facts.json and the map leave out every run whose data another ready run holds, so they can be lower than the studies of studies.json add up to.

Every study comes from one source. runs.parquet can name it in a column `source`, such as NEON; without the column, or where it is empty, that is SRA,
which stands for NCBI, ENA and DDBJ together. A run of another source has no sra_mb: its fastq_bytes is the size of its original files. What two sources
hold should be listed once, from the first of them. facts.json gives the totals of each source in `sources`.

Writes studies.json, groups.json, facts.json, map.json, datamine-studies.csv and datamine-runs.csv.gz.
"""
import json
import os
import sys

import duckdb

from geo import HUMAN_ELSEWHERE, covered, xy
from names import center

COPIES = os.path.join(os.path.dirname(os.path.abspath(__file__)), "copies.csv")  # confirmed by comparing all their reads (catalog/copied_studies.py)
STATUS = """case when status = 'ready' then 0
    when status in ('check each run', 'ITS, organism unclear', 'labelled ITS, reads unclear') then 1
    when status = 'other organisms' then 2 else 3 end"""
# What a run's opened reads covered. "full" is ITS1, 5.8S and ITS2 from one molecule, in one read or as the two ends of a pair.
REGION = """case read_region when 'ITS1' then 'ITS1' when 'ITS2' then 'ITS2' when 'ITS1-5.8S-ITS2' then 'full' else 'unknown' end"""
# Bytes of a run's original file. NCBI gives whole mebibytes, rounded down (397 of 400 files measured 2026-12-24), so half of one is added.
# A run without that, as one from another archive would be, has the size of its FASTQ files.
SIZE = "case when r.repeat_of is null then coalesce((r.sra_mb + .5) * 1048576, r.fastq_bytes) end"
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
RIBOSOMAL = ["ITS", "18S", "28S"]


def groups(con, studies, filters=FILTERS):
    """How many samples of each study share the same values, so that the Studies page can count those that fit its filters.

    {"values": {filter: [[value, ...], ...]}, "studies": [[[samples, position in values.place, in values.platform, ...], ...], ...]}, in the order of studies.json.
    """
    names = [n for n, _ in filters]
    held = ", ".join(f"list_sort(list_distinct(list_filter(flatten(list({values})), lambda x: x is not null))) as {n}" for n, values in filters)
    rows = con.execute(f"""with a as (select *, min(k) over (partition by study) as best from r),
        one as (select study, sample, {held} from a where k = best group by study, sample)
        select study, count(*)::int as n, {', '.join(names)} from one group by all order by study, n desc, {', '.join(names)}""").fetchall()
    known, out = {n: {} for n in names}, {s["id"]: [] for s in studies}
    for study, n, *values in rows:
        values[1] = [PLATFORMS.get(p, p) for p in values[1]]
        out[study].append([n, *(known[name].setdefault(tuple(v), len(known[name])) for name, v in zip(names, values))])
    return {"values": {n: [list(v) for v in known[n]] for n in names}, "studies": list(out.values())}


THREE = "('USA', 'Canada', 'Mexico')"  # shown by state and province


def source_of(con, runs):
    """What says where a run of a table comes from, for a query that calls the table r."""
    named = any(d[0] == "source" for d in con.execute(f"from '{runs}' limit 0").description)
    return "coalesce(nullif(r.source, ''), 'SRA')" if named else "'SRA'"


def runs_of(con, tables, columns):
    """The runs of a folder of catalog tables, with their samples and what is known of those."""
    source = source_of(con, f"{tables}/runs.parquet")
    return f"""select r.* exclude (reads{", source" if "r.source" in source else ""}) replace (case when r.state = 'Distrito Federal' then 'Ciudad de México' else r.state end as state), {source} as source, {columns}, r.study || ' ' || coalesce(u.sample_unit, r.run) as sample,
               u.sample_unit, u.repeat_of, u.read_count, case when u.repeat_of is null then u.read_count end as reads, t.material_group, t.material, t.habitat as habitat_term,
               t.host_group, t.host as host_term, t.sample_role, coalesce(t.sample_role, 'sample') = 'sample' as ordinary
          from '{tables}/runs.parquet' r left join '{tables}/sample_units.parquet' u on u.run = r.run left join '{tables}/sample_terms.parquet' t on t.sample = coalesce(r.biosample, r.run)
         where {covered("r")} and r.study is not null"""


SURFACES = {"EPILITHON": "rock", "EPIPSAMMON": "sand", "EPIPELON": "silt", "EPIXYLON": "wood", "EPIPHYTON": "plants"}  # what a stream bed sample was taken from


def neon(con, ready):
    """What the largest source holds, for the home page: the sites, dates and kinds of samples of each of NEON's studies, or None without them.

    Their place names the site, and the sample names say the rest: SITE_plot-M or -O (mineral or organic layer) for soil, and the surface for stream beds. Control samples are left out.
    """
    con.execute(f"""create temp table neon as select study, sample, nullif(any_value(regexp_extract(geo_text, '^NEON site ([A-Z]{{4}})$', 1)), '') as site,
            nullif(any_value(regexp_extract(sample_name, '^([A-Z]{{4}}_[0-9]+)-[MO]-', 1)), '') as plot, nullif(any_value(regexp_extract(sample_name, '^[A-Z]{{4}}_[0-9]+-([MO])-', 1)), '') as layer,
            nullif(any_value(regexp_extract(sample_name, '[.]({"|".join(SURFACES)})[.]', 1)), '') as surface, min(try_cast(collection_date as date)) as collected
        {ready} and source = 'NEON' and ordinary group by all""")
    rows = lambda q, *of: con.execute(q, of).fetchall()
    studies = []
    for study, sites, samples, first, last, winter in rows("select study, count(distinct site), count(*), year(min(collected)), year(max(collected)), count(*) filter (month(collected) in (12, 1, 2)) from neon group by 1 order by 3 desc, 1"):
        said = {"id": study, "sites": sites, "samples": samples, "from": first, "to": last, "winter": winter}
        if layers := dict(rows("select case layer when 'M' then 'mineral' else 'organic' end, count(*) from neon where study = ? and layer is not null group by 1 order by 2 desc", study)):
            each = [n for (n,) in rows("select count(distinct plot) from neon where study = ? and plot is not null group by site", study)]
            said |= {"layers": layers, "plots": sum(each), "plots_per_site": [min(each), max(each)]}
        if surfaces := rows("select surface, count(*) from neon where study = ? and surface is not null group by 1 order by 2 desc, 1", study):
            said["surfaces"] = {SURFACES[s]: n for s, n in surfaces}
        studies.append(said)
    return {"sites": rows("select count(distinct site) from neon")[0][0], "studies": studies} if studies else None


def main(tables, out, loci=None):
    os.makedirs(out, exist_ok=True)
    con = duckdb.connect()
    con.execute("create table r as " + runs_of(con, tables, f"{STATUS} as k, case when k = 3 then [] else ['ITS'] end as loci"))
    con.execute(f"create table about as select study, bioproject, title, center_name from '{tables}/studies.parquet'")
    if loci:
        con.execute("create table other as " + runs_of(con, loci, "0 as k, u.loci as loci"))
        # A run of the ITS list that is not ready there holds the other locus only.
        con.execute("update r set loci = ['ITS'] || other.loci from other where other.run = r.run and r.k = 0")
        con.execute("delete from r where k > 0 and run in (select run from other)")
        con.execute("insert into r by name select * from other where run not in (select run from r)")
        con.execute(f"insert into about select study, bioproject, title, center_name from '{loci}/studies.parquet' where study not in (select study from about)")
    if not con.execute("select count(*) from r where k = 0").fetchone()[0]:
        sys.exit("the catalog has no run ready for processing: these are not catalog tables")

    # Data deposited twice: a run that repeats a ready one, directly or by way of another, in its own study or, as copies.csv says, under another.
    # Its study lists it, and the totals leave it out. sequences/run_list.py leaves out the same ones.
    con.execute(f"""create table again as with recursive first as (select run, repeat_of::varchar as original from r where k = 0 and repeat_of is not null union select run, copy_of from read_csv('{COPIES}', header = true, all_varchar = true)),
        far as (from first union select far.run, first.original from far join first on first.run = far.original)
        select distinct run from far where original in (select run from r where k = 0)""")

    con.execute("""create table s as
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
          from a join about s on s.study = a.study where a.k = best group by a.study""")
    rows = con.execute("select * from s order by samples desc, id")
    names = [d[0] for d in rows.description]
    studies = []
    for row in rows.fetchall():
        s = dict(zip(names, row))
        s["status"] = KEYS[s.pop("k")]
        s["center"] = center(s["center"])
        s["platforms"] = [PLATFORMS.get(p, p) for p in s["platforms"] or []]
        studies.append(s)
    if loci:
        held = {}
        for study, locus, n in con.execute("""with a as (select *, min(k) over (partition by study) as best from r)
                select study, locus, count(distinct sample)::int as n from (select study, sample, unnest(loci) as locus from a where k = best) group by all order by study, n desc, locus""").fetchall():
            held.setdefault(study, {})[locus] = n
        for s in studies:
            s["loci"] = held.get(s["id"], {})  # none where the reads were of something else
    dump(f"{out}/studies.json", studies)
    dump(f"{out}/groups.json", groups(con, studies, FILTERS + [("locus", "loci")] if loci else FILTERS))

    once = "run not in (from again)"
    ready = f"from r where k = 0 and {once}"
    # Each dot: x, y, samples, place, and its studies as [position in studies.json, samples there], the largest first.
    at = {s["id"]: i for i, s in enumerate(studies)}
    HERE = f"region_group is distinct from '{HUMAN_ELSEWHERE}'"
    points = con.execute(f"""select x, y, sum(n)::int, arg_max(place, n), list([study, n::varchar] order by n desc, study) from (
        select round(lat * 3) / 3 as y, round(lon * 3) / 3 as x, study, count(distinct sample) filter (ordinary) as n, mode(coalesce(state, country)) as place
          {ready} and location_flag is null and lat is not null and {HERE} group by all having n > 0) group by x, y order by 3 desc, y, x""").fetchall()
    dump(f"{out}/map.json", [[*xy(lon, lat), n, place, [[at[s], int(m)] for s, m in found]] for lon, lat, n, place, found in points])
    one = lambda q: con.execute(q).fetchone()

    # A sample's region is unknown only if none of its runs shows one. Its year is that of its first run.
    of_its = f"{ready} and list_contains(loci, 'ITS')"
    con.execute(f"""create view shown as select *, min(year(released)) over (partition by sample) as year,
        {REGION} as shows, bool_or({REGION} <> 'unknown') over (partition by sample) as clear {of_its}""")

    def usage(runs):
        """Some of the ready runs: totals, samples per year of their first run's release, and the studies with the most samples."""
        n = one(f"select count(distinct study), count(distinct sample) filter (ordinary), coalesce(sum(reads), 0)::bigint {runs}")
        years = con.execute(f"select year, count(distinct sample) filter (ordinary) {runs} and year is not null group by 1 order by 1").fetchall()
        largest = con.execute(f"""select s.id, s.title, s.places, s.region, s.released, a.samples
            from (select study, count(distinct sample)::int as samples {runs} group by 1) a join s on s.id = a.study order by a.samples desc, s.id limit 5""")
        names = [d[0] for d in largest.description]
        return {"studies": n[0], "samples": n[1], "reads": n[2], "years": years, "largest": [dict(zip(names, row)) for row in largest.fetchall()]}

    def of_region(region):
        return usage("from shown where " + (f"shows = '{region}' and (shows <> 'unknown' or not clear)" if region else "true"))

    def by_locus():
        """The same for all loci together, for the ribosomal ones and the others, and for each. The reads of a run count for the ribosomal ones if it holds any."""
        con.execute(f"create view any_locus as select *, min(year(released)) over (partition by sample) as year, list_has_any(loci, {RIBOSOMAL}) as ribosomal {ready}")
        others = [n for (n,) in con.execute(f"select locus from (select unnest(loci) as locus, sample from any_locus) where locus not in {tuple(RIBOSOMAL)} group by 1 order by count(distinct sample) desc, 1").fetchall()]
        said = {"all": usage("from any_locus where true"), "ribosomal": usage("from any_locus where ribosomal"),
                "other": usage(f"from any_locus where len(list_filter(loci, lambda l: l not in {tuple(RIBOSOMAL)})) > 0")}
        said["other"]["reads"] = one("select coalesce(sum(reads), 0)::bigint from any_locus where not ribosomal")[0]
        return said | {"each": {n: usage(f"from any_locus where list_contains(loci, '{n}')") for n in RIBOSOMAL + others}}

    # Of the ready samples, not of their runs: a sample counts if any of its runs has the value.
    con.execute(f"""create view held as select bool_or(lat is not null) as coordinates, bool_or(has_date) as dated, bool_or(state is not null) as state,
        bool_or(material_group is not null) as sampled, bool_or(habitat_term is not null) as habitat, bool_or(host_group is not null) as host {ready} and ordinary group by sample""")
    shares = lambda *of: one("select " + ", ".join(f"round(100 * avg(coalesce({x}, false)::int))::int" for x in of) + " from held")
    dump(f"{out}/facts.json", {
        "date": one("select max(released) from r")[0],
        "status": [[KEYS[k], *v] for k, *v in con.execute(
            f"select k, count(distinct study), count(distinct sample) filter (ordinary), round(coalesce(sum({SIZE}), 0) / 1e12, 2) from r where {once} group by 1 order by 1").fetchall()],
        # Pairs count once. About 1 run in 100 comes without a count, so this is a little low.
        "reads": one(f"select sum(reads)::bigint {ready}")[0],
        "raw_bytes": one(f"select sum({SIZE})::bigint {ready}")[0],
        "sources": [dict(zip(("source", "studies", "samples", "reads", "raw_bytes"), row)) for row in con.execute(f"""select source, count(distinct study), count(distinct sample) filter (ordinary),
            coalesce(sum(reads), 0)::bigint, coalesce(sum({SIZE}), 0)::bigint {ready} group by 1 order by 3 desc, 1""").fetchall()],
        **({"neon": held} if (held := neon(con, ready)) else {}),
        "coordinates_dates_states": shares("coordinates", "dated", "state"),
        "terms": shares("sampled", "habitat", "host"),
        "states": con.execute(f"select country, state, count(distinct sample) filter (ordinary) as n {ready} and state is not null and country in {THREE} group by all having n > 0 order by n desc, state").fetchall(),
        # The other countries and territories are listed whole: few of their samples name a part.
        "countries": con.execute(f"select country, count(distinct sample) filter (ordinary) as n {ready} and country not in {THREE} and {HERE} group by all having n > 0 order by n desc, country").fetchall(),
        # Samples from people in the rest of the world, which are on no map. The totals hold them too.
        **({"human_elsewhere": dict(zip(("studies", "samples", "countries", "no_place"), people))} if (people := one(f"""select count(distinct study), count(distinct sample) filter (ordinary),
            count(distinct country), count(distinct sample) filter (ordinary and country is null) {ready} and not {HERE}"""))[1] else {}),
        # A study can use several regions, so studies do not add up to the total. Nor quite do samples: a few were read in two regions.
        "regions": {"all": of_region(None), **{g: of_region(g) for g in REGIONS}},
        # The other loci come from a search of their own, which can be older than that of ITS.
        **({"loci": by_locus(), "loci_date": one("select max(released) from r where len(list_filter(loci, lambda l: l <> 'ITS')) > 0")[0]} if loci else {}),
    })

    said_loci = ""
    if loci:
        con.execute("create table read_for as select study, string_agg(distinct locus, '; ' order by locus) as loci from (select study, unnest(loci) as locus from (select *, min(k) over (partition by study) as best from r) where k = best) group by 1")
        said_loci = " (select loci from read_for where read_for.study = s.id) as loci,"
    con.execute("alter table s add column submitter varchar")
    con.executemany("update s set submitter = ? where id = ?", [(s["center"], s["id"]) for s in studies])
    con.execute(f"""copy (select {SAFE.format("coalesce(title, '')")} as title, id as study, bioproject, {SAFE.format("coalesce(submitter, '')")} as submitter, (select any_value(source) from r where r.study = s.id) as source, array_to_string(places, '; ') as places, region as its_region,{said_loci}
        array_to_string(platforms, '; ') as platforms, array_to_string(sampled, '; ') as sampled_from, array_to_string(habitats, '; ') as habitats,
        array_to_string(hosts, '; ') as hosts, samples, negative_controls, mock_communities, reads, reads_partial as reads_incomplete, coordinates as percent_with_coordinates, dated as percent_with_date,
        {LABELS}[k + 1] as status, released as first_released from s order by samples desc, id) to '{out}/datamine-studies.csv' (header)""")
    con.execute(f"""copy (select run, source, study, bioproject, biosample, sample_unit, repeat_of as same_data_as, read_count, {LABELS}[k + 1] as status, read_region as its_region,{" array_to_string(loci, '; ') as loci," if loci else ""} platform, country, state,
        round(lat, 4) as latitude, round(lon, 4) as longitude, {SAFE.format("collection_date")} as collection_date, released, sra_mb, material_group as sampled_from,
        material, habitat_term as habitat, {SAFE.format("host_term")} as host, sample_role from r order by study, run)
        to '{out}/datamine-runs.csv.gz' (header, compression gzip)""")
    return len(studies)


if __name__ == "__main__":
    if len(sys.argv) not in (3, 4):
        sys.exit(__doc__)
    print(f"{main(*sys.argv[1:]):,} studies")
