"""Build the catalog of public fungal ITS runs from archive metadata.

Inputs (see fetch.sh):
  RAW/ncbi/*.parquet        NCBI's bulk SRA run metadata
  RAW/ena/amplicon/*.tsv.gz ENA run records (titles, protocols, FASTQ sizes)
  RAW/ena/studies/*.tsv.gz  ENA study records (titles, abstracts)
  RAW/ena/fungal_taxa.tsv   ENA amplicon runs whose organism is a fungus
  RAW/geo/admin{0,1}.geojson Natural Earth boundaries

Outputs in OUT: runs, samples, studies and unscreened (Parquet), summary.json, and
to_open.csv, the runs for screen.py to open first, and
to_sort.csv, the runs to open next in mixed studies. Pass the results back with --calls.
"""
import argparse
import json
from pathlib import Path

import duckdb

import geo_world
import rules

CORE = ("USA", "Canada", "Mexico")
NOT_FUNGAL = Path(__file__).with_name("not_fungal.csv")
WRONG_COORDINATES = Path(__file__).with_name("wrong_coordinates.csv")  # studies whose coordinates mean nothing
SARS2 = "Severe acute respiratory syndrome coronavirus 2"


def load(con, raw, world):
    con.execute(f"""create or replace table ena_run as
        select run_accession acc, any_value(columns(* exclude run_accession)) from read_csv('{raw}/ena/amplicon/*.tsv.gz',
        delim='\t', header=true, quote='', escape='', all_varchar=true, null_padding=true, strict_mode=false)
        group by 1""")
    con.execute(f"""create or replace table ena_study as
        select study_accession, any_value(columns(* exclude study_accession)) from read_csv('{raw}/ena/studies/*.tsv.gz',
        delim='\t', header=true, quote='', escape='', all_varchar=true, null_padding=true, strict_mode=false)
        group by 1""")
    con.execute(f"""create or replace table fungal_taxon as
        select run_accession acc from read_csv('{raw}/ena/fungal_taxa.tsv', delim='\t', header=true, quote='',
        all_varchar=true)""")
    # Runs whose submitted file is named for ITS and for no other marker, whatever the labels say.
    con.execute("create or replace table named_its (acc varchar)")
    if list((raw / "ena").glob("file_names_*.tsv")):
        con.execute(f"""insert into named_its select distinct run_accession from (
            select run_accession, concat_ws(' | ', run_alias, regexp_replace(submitted_ftp, '[^;]*/', '', 'g'), '') names
            from read_csv('{raw}/ena/file_names_*.tsv', delim='\t', header=true, quote='', escape='', all_varchar=true))
            where is_its(names) and not is_other_marker(names)""")
    con.execute(f"""create or replace table ncbi_country as
        select geo_loc_name_country_calc country, mode(geo_loc_name_country_continent_calc) region
        from read_parquet('{raw}/ncbi/*') group by 1""")
    # Studies whose title or abstract names ITS, or whose title names fungi.
    con.execute("""create or replace table its_study as
        select distinct unnest([study_accession, secondary_study_accession]) study from ena_study
        where is_its(concat_ws(' | ', study_title, study_description, '')) or is_fungal(study_title)""")
    # Runs in the scope, or with no country, that are public. Amplicon runs, plus runs filed under
    # another strategy whose own labels name ITS, and amplicon-sized runs of environmental samples
    # filed under another strategy in the studies above (other_strategy). Then those that say they hold
    # fungi, and those found by opening them (found_runs.csv).
    con.execute(f"""create or replace table base as
        select acc, assay_type, center_name, experiment, sample_name, instrument, librarylayout, librarysource,
          platform, biosample, organism, sra_study, bioproject, releasedate, mbytes, mbases, avgspotlen, library_name,
          collection_date_sam[1] collection_date, geo_loc_name_country_calc country_ncbi,
          assay_type <> 'AMPLICON' other_strategy,
          list_filter(attributes, lambda a: a.k not in ('primary_search', 'bases', 'bytes', 'run_file_create_date')
            and not a.k like '%email%') attrs
        from read_parquet('{raw}/ncbi/*')
        where organism is distinct from '{SARS2}' and consent = 'public'
          and (geo_loc_name_country_continent_calc {'<>' if world else '='} 'North America'
               or coalesce(geo_loc_name_country_calc, 'uncalculated') = 'uncalculated')
          and (assay_type = 'AMPLICON' or acc in (from named_its) or is_its(coalesce(library_name, '') || ' | ' || coalesce(sample_name, ''))
               or (assay_type in ('OTHER', 'POOLCLONE') and is_its(array_to_string([x.v for x in attributes
                   if x.k similar to '.*(primer|target_gene|target_sub|marker|amplicon|locus).*'], ' | ')))
               or {rules.SAYS_FUNGI} or acc in {rules.found_runs()}
               or (mbases <= 500 and regexp_matches(coalesce(organism, ''), '(?i)metagenom')
                   and (bioproject in (from its_study) or sra_study in (from its_study))))""")


def evidence(con):
    """What each run says about its marker, from its most specific label to its study's abstract."""
    con.execute("""create or replace table txt as
        with a as (
          -- NCBI's files leave the study and size empty for some weeks after a release; ENA has them
          select b.* replace (coalesce(b.sra_study, e.secondary_study_accession, e.study_accession) as sra_study,
              coalesce(b.bioproject, e.study_accession) as bioproject,
              coalesce(b.mbytes, list_sum([try_cast(x as bigint) for x in string_split(e.fastq_bytes, ';')]) // 1000000) as mbytes),
            e.experiment_title, e.library_construction_protocol protocol, e.sample_title,
            e.sample_description, e.target_gene, e.country country_ena, e.lat lat_ena, e.lon lon_ena,
            e.read_count, e.fastq_bytes, e.fastq_ftp, e.study_accession ena_study, e.study_title ena_title,
            array_to_string([x.v for x in attrs if x.k similar to '.*(_exp|_run)'
                and not x.k similar to '.*(center|date|lot|robot|barcode|tool|project).*'], ' | ') exp_attrs,
            array_to_string([x.v for x in attrs if x.k similar to '.*(primer|target_gene|target_sub|marker|amplicon|locus).*'
                and x.k like '%_sam%'], ' | ') marker_attrs,
            array_to_string([x.v for x in attrs if x.k like '%_sam%' and x.k not like '%project%'
                and x.k not like 'ww_%'], ' | ') sam_attrs
          from base b left join ena_run e using (acc))
        select * exclude (exp_attrs, marker_attrs, sam_attrs),
          -- ENA prefixes titles with the instrument; that prefix carries no marker names
          concat_ws(' | ', library_name, experiment_title, exp_attrs, '') t_library,
          concat_ws(' | ', '', target_gene, marker_attrs, sample_name, sample_title, '') t_sample_marker,
          concat_ws(' | ', '', protocol, '') t_protocol,
          concat_ws(' | ', '', sample_description, sam_attrs, '') t_sample_other
        from a""")
    con.execute("""create or replace table study_txt as
        select s.sra_study, any_value(coalesce(p.study_title, q.study_title, s.ena_title)) study_title,
          any_value(coalesce(p.study_description, q.study_description)) study_abstract
        from (select sra_study, any_value(bioproject) bioproject, any_value(ena_title) ena_title
              from txt group by 1) s
        left join ena_study p on p.study_accession = s.bioproject
        left join (select secondary_study_accession, any_value(study_title) study_title,
                     any_value(study_description) study_description from ena_study group by 1) q
          on q.secondary_study_accession = s.sra_study
        group by 1""")
    con.execute("""create or replace table study_ev as
        select *, is_its(t) st_its, is_fungal(t) st_fungal, is_other_marker(t) or regexp_matches(t, '(?i)bacteri|prokaryot|archaea') st_other,
          is_non_fungal_its(t) st_nonfungal,
          is_not_marker_study(study_title) st_not_marker, its_region(t) st_region
        from (select *, concat_ws(' | ', study_title, study_abstract, '') t from study_txt)""")
    levels = ["t_library", "t_sample_marker", "t_protocol", "t_sample_other"]
    flags = ",\n".join(f"is_its({t}) i{n}, is_other_marker({t}) o{n}, is_fungal({t}) f{n}"
                       for n, t in enumerate(levels))
    # The first level that names any marker decides; later levels are often shared between
    # the 16S run and the ITS run of the same sample.
    con.execute(f"""create or replace table ev as
        with f as (select *, {flags} from txt),
        g as (select *, case when i0 or o0 then 0 when i1 or o1 then 1 when i2 or o2 then 2 when i3 or o3 then 3 end lvl,
                f0 or f1 or f2 or f3 or acc in (select acc from fungal_taxon) or is_fungal(organism) run_fungal from f),
        h as (select *, [i0, i1, i2, i3][lvl + 1] r_its, [o0, o1, o2, o3][lvl + 1] r_other,
                [t_library, t_sample_marker, t_protocol, t_sample_other][lvl + 1] t_hit from g)
        select h.* exclude (i0, i1, i2, i3, o0, o1, o2, o3, f0, f1, f2, f3),
          s.study_title, s.study_abstract, s.st_its, s.st_fungal, s.st_other, s.st_nonfungal, s.st_not_marker, s.st_region,
          acc in (select acc from fungal_taxon) organism_is_fungus,
          case when r_its and not r_other then '1_run_names_its'
               when r_its then '2_run_names_its_and_other_marker'
               -- a sample named for ITS under a title that names another marker, often a copied title
               when r_other and lvl = 0 and is_its(concat(sample_name, ' |')) and not is_other_marker(sample_name)
                 then '2_run_names_its_and_other_marker'
               when r_other and acc in (from named_its) then '2_run_names_its_and_other_marker'
               when r_other then 'x_run_names_other_marker'
               when st_not_marker then 'x_not_a_marker_study'
               when other_strategy then '7_filed_as_another_strategy'
               when run_fungal then '3_run_names_fungi'
               when st_its and not st_other then '4_study_names_its'
               when acc in (from named_its) then '1_run_names_its'
               when st_its or st_fungal then '5_study_names_its_or_fungi_among_others'
               else 'u_unscreened' end evidence,
          ['library name or title', 'sample marker field or name', 'library protocol', 'other sample field'][lvl + 1] evidence_field,
          case when r_its then its_region(t_hit) when r_other is null then st_region end its_region,
          case when is_non_fungal_its(concat_ws(' | ', t_library, t_sample_marker, t_protocol, t_sample_other, organism)) or st_nonfungal
               then case when run_fungal or st_fungal then 'both' else 'non-fungal' end
               when run_fungal or st_fungal then 'fungal' else 'not stated' end its_target
        from h left join study_ev s using (sra_study)""")
    # A study that names ITS or fungi, but whose every run is labelled with another marker, may
    # carry copied labels. Its runs are treated as unlabelled, so that some are opened.
    con.execute("""update ev set evidence = 'u_unscreened' where evidence = 'x_run_names_other_marker'
        and (st_its or st_fungal) and not coalesce(st_nonfungal, false)
        and not exists (select 1 from ev o where o.sra_study = ev.sra_study and o.evidence[1] in ('1', '2', '3', '4', '5', '7'))""")
    # Unlabelled runs worth opening: environmental samples, or a host's name on a study of its microbes.
    con.execute("""alter table ev add column may_hold_its boolean""")
    con.execute("""update ev set may_hold_its = regexp_matches(coalesce(organism, ''), '(?i)metagenom') or coalesce(st_its or st_fungal, false)
        or is_environmental(concat_ws(' | ', study_title, study_abstract)) where evidence = 'u_unscreened'""")


def attr(*keys):
    """First usable value among sample attributes whose key starts with one of `keys`."""
    alts = "|".join(keys)
    bad = "'^(?i:|n/?a|nan|none|not .*|missing.*|unknown|restricted.*|-+|null)$'"
    return (f"[x.v for x in attrs if regexp_matches(x.k, '^({alts})(_sam|_run|_exp)')"
            f" and not regexp_matches(trim(x.v), {bad})][1]")


def load_calls(con, path):
    """Calls from screen.py: what the reads of the opened runs show."""
    con.execute("""create or replace table calls (run varchar, status varchar, call varchar, region varchar,
        fungal double, any_its double, bacterial double)""")
    if path and path.exists():
        con.execute(f"""insert into calls select run, status, call, region, fungal, any_its, bacterial
            from read_csv('{path}', header=true, all_varchar=true)""")
    con.execute("""create or replace table group_calls as
        select e.sra_study, e.evidence, min(c.run) opened_run, mode(c.call) read_call,
          mode(c.region) read_region, count(*) opened_runs, bool_or(c.call in ('fungal ITS', 'some fungal ITS')) any_fungal_its,
          avg((c.call in ('fungal ITS', 'some fungal ITS', 'ITS, not clearly fungal'))::int) its_share
        from calls c join ev e on e.acc = c.run where c.status = 'ok' group by all""")


def forget_wrong_coordinates(con, path=WRONG_COORDINATES):
    """Empty the coordinates of the listed studies, so that they place no run."""
    con.execute(f"""update located set latlon_text = null, lat_text = null, lon_text = null
        where sra_study in (select study from read_csv('{path}', header=true))""")


def place(con, raw, world):
    """Table runs: where each run of ev_all is from, and what its record says of the sample."""
    con.execute(f"""create or replace table located as
        select *, {attr('geo_loc_name', 'geographic_location__country_and_or_sea_', 'geographic_location', 'country')} geo_text,
          {attr('lat_lon', 'latitude_and_longitude')} latlon_text,
          coalesce({attr('latitude', 'lat', 'geographic_location__latitude_')}, lat_ena) lat_text,
          coalesce({attr('longitude', 'lon', 'geographic_location__longitude_')}, lon_ena) lon_text
        from ev_all""")
    forget_wrong_coordinates(con)
    geo_world.resolve(con, raw, world)
    if world:
        region = "g.region_group"
    else:
        region = f"case when g.country in {CORE} then 'USA, Canada, Mexico' else 'Rest of North America' end"
    con.execute(f"""create or replace table runs as
        select acc run, l.sra_study study, bioproject, biosample, experiment, l.evidence, evidence_field, its_region, its_target,
          organism, organism_is_fungus, g.country, g.country_source, g.state, g.lat, g.lon, g.location_flag,
          {region} region_group,
          geo_text, try_strptime(left(collection_date, 4), '%Y') is not null has_date, collection_date,
          {attr('isolation_source')} isolation_source, {attr('host')} host,
          {attr('env_broad_scale', 'env_biome', 'environment__biome_', 'broad_scale_environmental_context')} env_broad,
          {attr('env_local_scale', 'env_feature', 'environment__feature_', 'local_environmental_context')} env_local,
          {attr('env_medium', 'env_material', 'environment__material_', 'environmental_medium')} env_medium,
          o.call own_read_call, coalesce(nullif(o.region, ''), if(o.call is null, c.read_region, null)) read_region,
          c.read_call group_read_call, c.opened_runs group_opened_runs, c.its_share group_its_share,
          assay_type, platform, instrument, librarylayout layout, try_cast(read_count as bigint) reads,
          mbases, mbytes sra_mb, list_sum([try_cast(x as bigint) for x in string_split(fastq_bytes, ';')]) fastq_bytes, fastq_ftp,
          releasedate released, not_email(center_name) center_name, library_name, sample_name, experiment_title, protocol, target_gene
        from located l join run_geo g using (acc) left join group_calls c on c.sra_study = l.sra_study
          and c.evidence = case l.evidence[1] when '6' then 'u_unscreened' when '8' then 'x_run_names_other_marker' else l.evidence end
          left join (select * from calls where status = 'ok') o on o.run = l.acc
        where {'true' if world else 'g.country is not null'} and l.evidence <> 'u_unscreened'""")


def catalog(con, raw, out, calls, world):
    out.mkdir(parents=True, exist_ok=True)
    load_calls(con, calls)
    # Runs labelled as another marker whose reads are fungal ITS, and the rest of their study when a tenth or more of
    # its opened runs are. Below that, it is mostly a stray negative control among true 16S runs.
    con.execute("""create or replace table mislabelled as
        select acc from ev where evidence = 'x_run_names_other_marker' and (
          acc in (select run from calls where call in ('fungal ITS', 'some fungal ITS'))
          or sra_study in (select sra_study from group_calls where evidence = 'x_run_names_other_marker'
            and any_fungal_its and its_share >= 0.1))""")
    # Runs nobody labelled, in a study where the opened run turned out to be fungal ITS.
    con.execute("""create or replace view ev_all as
        select e.* replace (case when evidence = 'u_unscreened' and sra_study in
            (select sra_study from group_calls where evidence = 'u_unscreened' and any_fungal_its)
          then '6_only_the_reads_show_its' when acc in (from mislabelled) then '8_reads_show_its_labels_another_marker'
          else evidence end as evidence)
        from ev e where evidence[1] in ('1', '2', '3', '4', '5', '7') or (evidence = 'u_unscreened' and sra_study in
          (select sra_study from group_calls where evidence = 'u_unscreened' and any_fungal_its))
          or acc in (from mislabelled)
          -- unlabelled runs with no country are placed too, so that they can be opened
          or (evidence = 'u_unscreened' and coalesce(country_ncbi, 'uncalculated') = 'uncalculated'
            and may_hold_its)""")
    place(con, raw, world)
    in_scope = f"coalesce(g.country, country_ncbi) in {CORE}"
    if world:  # a run with no usable country is in run_geo unless North America has it
        in_scope = "(g.acc is not null or coalesce(country_ncbi, 'uncalculated') <> 'uncalculated')"
    near = f"coalesce(country_ncbi, 'uncalculated') in {CORE + ('uncalculated',)}" if not world else "true"
    con.execute(f"""create or replace view u as
        select e.*, coalesce(g.country, country_ncbi) country from ev e left join run_geo g using (acc)
        where evidence = 'u_unscreened' and {in_scope}
          and may_hold_its""")
    # What to do with each run next. A run's own reads decide. Without them, the opened runs of its
    # group speak for it only when the labels say the group's runs are alike, or when 15 or more
    # were opened and they agree.
    con.execute("""alter table runs add column status varchar""")
    con.execute("""update runs set status = case
        when its_target = 'non-fungal' and coalesce(own_read_call, group_read_call, '') <> 'fungal ITS' then 'other organisms'
        when own_read_call in ('fungal ITS', 'some fungal ITS') then 'ready'
        when own_read_call = 'ITS, not clearly fungal' then if(its_target in ('fungal', 'both'), 'ready', 'ITS, organism unclear')
        when own_read_call = 'unclear' and evidence[1] in ('1', '2', '4') then 'labelled ITS, reads unclear'
        when own_read_call is not null then 'not ITS by its reads'
        when evidence[1] in ('1', '3', '4') and (group_read_call in ('fungal ITS', 'some fungal ITS')
          or (group_read_call = 'ITS, not clearly fungal' and its_target in ('fungal', 'both'))) then 'ready'
        when group_opened_runs >= 15 and group_its_share >= 0.95
          and (group_read_call in ('fungal ITS', 'some fungal ITS') or its_target in ('fungal', 'both')) then 'ready'
        when group_opened_runs >= 15 and group_its_share = 0 then
          if(evidence[1] in ('1', '2', '4') and group_read_call = 'unclear', 'labelled ITS, reads unclear', 'probably not ITS')
        when evidence[1] in ('3', '5') and group_read_call = 'unclear' then 'probably not ITS'
        else 'check each run' end""")
    # Studies of other life whose names mention ITS, checked by hand. The motifs of fungal ITS also occur in some animals, and by
    # chance in long reads of a genome, so one opened run can mislead.
    con.execute(f"""update runs set status = n.status from read_csv('{NOT_FUNGAL}', header = true, all_varchar = true) n
        where n.study = runs.study and runs.status = 'ready'""")
    # Runs to open next in mixed studies: up to 20 per group, then every run where those 20 disagree.
    # Runs already tried are left out, so that ones with too few reads don't use up a group's 20.
    con.execute(f"""copy (select run from (select run, group_opened_runs opened,
          row_number() over (partition by study, evidence order by hash(run)) n from runs
          where status = 'check each run' and run not in (select run from calls))
        where opened >= 15 or n <= 20 - coalesce(opened, 0) order by hash(run)) to '{out}/to_sort.csv' (header)""")
    con.execute("""create or replace table samples as
        select coalesce(biosample, study || ':' || sample_name) sample, any_value(study) study, any_value(country) country,
          any_value(state) state, any_value(lat) lat, any_value(lon) lon, any_value(collection_date) collection_date,
          any_value(organism) organism, any_value(isolation_source) isolation_source, any_value(host) host,
          any_value(env_broad) env_broad, any_value(env_local) env_local, any_value(env_medium) env_medium,
          count(*) runs, sum(reads) reads, min(evidence) best_evidence from runs group by 1""")
    con.execute("""create or replace table studies as
        select r.study, any_value(bioproject) bioproject, hide_emails(any_value(s.study_title)) title, hide_emails(any_value(s.study_abstract)) abstract,
          min(evidence) best_evidence, count(*) runs, count(distinct biosample) samples,
          count(*) filter (evidence[1] = '1') runs_labelled_its, count(*) filter (status = 'ready') runs_ready,
          list_sort(list(distinct country)) countries, list_sort(list(distinct state) filter (state is not null)) states,
          list_sort(list(distinct its_region) filter (its_region is not null)) its_regions, mode(its_target) its_target,
          arg_min(group_read_call, evidence) filter (group_read_call is not null) read_call,
          list_sort(list(distinct read_region) filter (read_region is not null)) read_regions,
          list_sort(list(distinct platform)) platforms, sum(reads) reads, sum(sra_mb) sra_mb, sum(fastq_bytes) fastq_bytes,
          round(avg((lat is not null)::int), 3) share_with_coordinates, round(avg(has_date::int), 3) share_with_date,
          min(released) first_released, any_value(center_name) center_name
        from runs r left join study_txt s on s.sra_study = r.study group by 1""")
    con.execute("""create or replace table unscreened as
        select sra_study study, hide_emails(any_value(study_title)) title, any_value(country) country, count(*) runs,
          sum(mbytes) sra_mb, any_value(c.opened_runs) opened_runs, any_value(c.opened_run) opened_run, any_value(c.read_call) read_call
        from u left join group_calls c using (sra_study, evidence) group by 1""")
    # Runs to open first, middling files where there are any: one per study and evidence group, and
    # five where nothing is labelled, because such a study may still mix 16S and ITS runs. Also five where
    # every label names another marker but the study names ITS or fungi: about 1 such study in 25 holds fungal ITS.
    con.execute(f"""create or replace table to_open as
        with r as (select run, study, evidence, sra_mb from runs where evidence[1] not in ('6', '8')
                   union all select acc, sra_study, evidence, mbytes from u
                   union all select acc, sra_study, evidence, mbytes from ev where evidence = 'x_run_names_other_marker'
                     and (st_its or st_fungal) and {near}),
        k as (select *, sra_mb between 1 and 40 good from r where sra_mb between 1 and 300)
        select run, study, evidence, sra_mb from k
        qualify row_number() over (partition by study, evidence order by good desc, if(good, hash(run), sra_mb))
          <= if(evidence[1] in ('u', 'x'), 5, 1)""")
    # Every study's first run comes before any second one, so a part-finished screen still covers them all.
    con.execute(f"""copy (select * from to_open order by row_number() over (partition by study, evidence order by hash(run)),
        evidence = 'u_unscreened', hash(run)) to '{out}/to_open.csv' (header)""")
    for t in ("runs", "samples", "studies", "unscreened"):
        con.execute(f"copy (select * from {t} order by 1) to '{out}/{t}.parquet' (compression zstd)")


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--raw", type=Path, default=Path("raw"))
    p.add_argument("--out", type=Path, default=Path("out"))
    p.add_argument("--db", default="catalog.duckdb")
    p.add_argument("--memory", default="11GB")
    p.add_argument("--scope", choices=["north-america", "world"], default="north-america",
                   help="world is everything outside North America, with a --db and --out of its own")
    p.add_argument("--calls", type=Path, help="calls.csv from screen.py, once some runs have been opened")
    p.add_argument("--from-step", choices=["load", "evidence", "catalog"], default="load")
    a = p.parse_args()
    con = duckdb.connect(a.db)
    con.execute(f"set memory_limit='{a.memory}'; set preserve_insertion_order=false")
    rules.register(con)
    world = a.scope == "world"
    steps = ["load", "evidence", "catalog"]
    for s in steps[steps.index(a.from_step):]:
        {"load": lambda: load(con, a.raw, world), "evidence": lambda: evidence(con),
         "catalog": lambda: catalog(con, a.raw, a.out, a.calls, world)}[s]()
        print("done", s, flush=True)
    rows = con.execute("""select region_group, status, evidence, count(distinct study) studies, count(distinct biosample) samples,
        count(*) runs, round(sum(sra_mb) / 1e6, 2) sra_tb from runs group by all order by all""").fetchall()
    (a.out / "summary.json").write_text(json.dumps(rows, indent=1))
    for r in rows:
        print(*r)


if __name__ == "__main__":
    main()
