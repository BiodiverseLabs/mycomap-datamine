"""Find public runs of fungal loci other than ITS, and count studies, samples and reads for each.

    python find.py --raw raw --out out [--calls calls.csv] [--its-catalog FOLDER ...]

RAW is the folder that catalog/fetch.sh or catalog/update.py fills. The labels of runs and studies suggest the loci
(rules.py). CALLS, from open_reads.py, says what the first reads of opened runs really are, and decides. Runs to open
next are listed in OUT/to_open.csv, so the two are run in turn until that list is empty.
"""
import argparse
import csv
import sys
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import duckdb
import pandas as pd

import rules

sys.path.append(str(Path(__file__).parents[1] / "catalog"))
import geo_world  # noqa: E402
import real_samples  # noqa: E402

SARS2 = "Severe acute respiratory syndrome coronavirus 2"
CORE = ("USA", "Canada", "Mexico")
SHOWN = 0.15      # share of a run's opened reads that must be a locus for the run to hold it
NAMED_GENE = 0.05  # the same for a gene the labels name
SLICES = 12       # parts that the runs' labels are read in
OPEN_MIXED = 40   # runs opened in a group whose first runs disagree
# Loci with references from other organisms too, so that reads alone can tell a fungus. The rest must also be named in the labels.
TESTED = ("SSU", "LSU", "COX1", "CYTB", "TEF1", "Beta-tubulin", "ITS", "16S")


def its_rules():
    """catalog/rules.py, which has the same name as ours."""
    import importlib.util
    spec = importlib.util.spec_from_file_location("its_rules", Path(__file__).parents[1] / "catalog" / "rules.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def load(con, raw):
    tsv = "delim='\t', header=true, quote='', escape='', all_varchar=true, null_padding=true, strict_mode=false"
    con.execute(f"""create or replace table ena_run as select run_accession acc, any_value(columns(* exclude run_accession))
        from read_csv('{raw}/ena/amplicon/*.tsv.gz', {tsv}) group by 1""")
    con.execute(f"""create or replace table ena_study as select study_accession, any_value(columns(* exclude study_accession))
        from read_csv('{raw}/ena/studies/*.tsv.gz', {tsv}) group by 1""")
    con.execute(f"create or replace table fungal_taxon as select run_accession acc from read_csv('{raw}/ena/fungal_taxa.tsv', {tsv})")
    con.execute(f"""create or replace table ncbi_country as
        select geo_loc_name_country_calc country, mode(geo_loc_name_country_continent_calc) region from read_parquet('{raw}/ncbi/*') group by 1""")
    # Amplicons, and environmental samples filed under another strategy. Isolates and lab strains filed as OTHER are
    # expression and editing work, not markers.
    con.execute(f"""create or replace table base as
        select b.acc, assay_type, platform, organism, biosample, library_name, b.sample_name, mbases, releasedate, librarylayout,
          geo_loc_name_country_calc country, e.country country_ena,
          coalesce(b.sra_study, e.secondary_study_accession, e.study_accession) study, coalesce(b.bioproject, e.study_accession) bioproject,
          e.study_title ena_title, e.experiment_title, try_cast(e.read_count as bigint) reads,
          list_filter(attributes, lambda x: not x.k in ('primary_search', 'bases', 'bytes', 'run_file_create_date') and not x.k like '%email%') attrs,
          e.target_gene, e.sample_title, e.sample_description, e.library_construction_protocol protocol
        from read_parquet('{raw}/ncbi/*') b left join ena_run e on e.acc = b.acc
        where consent = 'public' and organism is distinct from '{SARS2}'
          and (assay_type in ('AMPLICON', 'POOLCLONE') or (assay_type = 'OTHER' or mbases <= 500) and organism ilike '%metagenom%')""")


def evidence(con):
    """The loci each run names, from its most specific label down to its study's abstract, as in catalog/build.py."""
    def join(where):
        return f"array_to_string([x.v for x in attrs if {where}], ' | ')"
    con.execute("""create or replace table study_ev as
        with s as (select study, any_value(bioproject) bioproject, any_value(ena_title) t from base group by 1),
        q as (select secondary_study_accession a, any_value(study_title) study_title, any_value(study_description) study_description
              from ena_study group by 1),
        t as (select s.study, coalesce(p.study_title, q.study_title, s.t) title, coalesce(p.study_description, q.study_description) abstract
              from s left join ena_study p on p.study_accession = s.bioproject left join q on q.a = s.study)
        select *, concat_ws(' | ', title, abstract, '') txt, loci(txt) st_loci, is_its(txt) st_its, is_bacterial(txt) st_bact,
          is_fungal(txt) or names_fungus(txt) st_fungal, is_not_marker_study(title) or is_lab_work(title) st_not from t""")
    marker = "x.k similar to '.*(primer|target_gene|target_sub|marker|amplicon|locus).*' and x.k like '%_sam%'"
    texts = f"""select * exclude (attrs),
          concat_ws(' | ', library_name, experiment_title, {join("x.k similar to '.*(_exp|_run)' and not x.k similar to '.*(center|date|lot|robot|barcode|tool|project).*'")}, '') t0,
          concat_ws(' | ', '', target_gene, {join(marker)}, sample_name, sample_title, '') t1, concat_ws(' | ', '', protocol, '') t2,
          concat_ws(' | ', '', sample_description, {join("x.k like '%_sam%' and x.k not like '%project%' and x.k not like 'ww_%'")}, '') t3,
          {join("regexp_matches(x.k, '^(geo_loc_name|geographic_location|country)')")} geo_text
        from base where hash(acc) % {SLICES} = SLICE"""
    query = f"""with t as ({texts}),
        f as (select t.*, s.* exclude (study, txt), t.acc in (select acc from fungal_taxon) or coalesce(organism, '') ilike '%fung%' org_fungus,
            is_fungal(concat(t0, t1, t2, t3)) or names_fungus(concat(t0, t1, t2, t3)) run_fungal,
            any_locus(t0) a0, any_locus(t1) a1, any_locus(t2) a2, any_locus(t3) a3,
            is_its(t0) or is_bacterial(t0) o0, is_its(t1) or is_bacterial(t1) o1, is_its(t2) or is_bacterial(t2) o2
          from t left join study_ev s using (study) where not coalesce(s.st_not, false)),
        g as (select *, case when a0 or o0 then 0 when a1 or o1 then 1 when a2 or o2 then 2 when a3 then 3 end lvl from f)
        select acc run, study, title, assay_type, platform, organism, biosample, library_name, experiment_title, mbases, reads, librarylayout,
          releasedate, country, country_ena, geo_text, lvl,
          coalesce(org_fungus or run_fungal or st_fungal, false) fungal_context, coalesce(org_fungus, false) org_fungus,
          case when lvl is null then st_loci else loci([t0, t1, t2, t3][lvl + 1]) end named,
          case when lvl is null then coalesce(st_its or st_bact, false) else is_its([t0, t1, t2, t3][lvl + 1]) or is_bacterial([t0, t1, t2, t3][lvl + 1]) end names_other
        from g"""
    for i in range(SLICES):  # the whole at once needs more memory than a GitHub machine has
        con.execute(("create or replace table ev as " if i == 0 else "insert into ev ") + query.replace("SLICE", str(i)))
    # A group is the runs of a study whose labels say the same. Its opened runs speak for it.
    con.execute("""create or replace table cand as select *, array_to_string(named, '+') || '@' || coalesce(lvl::varchar, 'study') || if(names_other, '*', '') grp
        from ev where len(named) > 0 or (fungal_context and lvl is null)""")


def shows(hits, named=()):
    """{locus: 'fungi' | 'mixed' | 'other'} for the loci that make up enough of an opened run's reads. Runs that pool many
    genes hold a little of each, so a gene the labels name needs fewer reads."""
    total, fungi, other = defaultdict(float), defaultdict(float), defaultdict(float)
    for k, share in hits.items():
        locus, kind = k.rsplit(":", 1)
        total[locus] += share
        if kind != "?":
            (fungi if kind == "fungi" else other)[locus] += share
    out = {}
    for locus, share in total.items():
        if share >= (NAMED_GENE if locus in named and locus not in rules.RIBOSOMAL else SHOWN):
            f, o = fungi[locus], other[locus]
            if locus in ("COX1", "CYTB") and (f < share / 2 or f < 3 * o):  # animal primers catch some fungi, and look-alikes
                out[locus] = "mixed" if f >= .08 else "other"
                continue
            # 2 of 24 reads: one could be a chance match
            out[locus] = "fungi" if f > 0 and f >= o else "mixed" if f >= .08 else "other"
    return out


def loci_of(call, named):
    """What an opened run shows. ITS amplicons run into the ends of 18S and 28S, which does not make them SSU or LSU data."""
    return {x: k for x, k in shows(call["hits"], named).items() if x not in rules.RIBOSOMAL or x in named or call["fungal_its"] < .2}


def decide(groups, calls):
    """What each run holds. groups: {group: [(run, named loci, fungal context)]}; calls: {run: opened reads}.

    Returns rows (run, locus, target, basis) and the runs to open next. A run's own reads decide. The rest of its group follow
    the opened ones: a locus counts for them when at least half of those show it. Basis says which it was: the run's own `reads`,
    its `group`, or only its `labels`, when the reads could not be opened or match no reference.
    """
    rows, todo = [], []
    for key, runs in groups.items():
        opened = {r: loci_of(calls[r], named) for r, named, _ in runs if r in calls and calls[r]["ok"]}
        seen = {r: s for r, s in opened.items() if s}
        kinds = {tuple(sorted(s.items())) for s in seen.values()}
        first = 3 if any(named and f for _, named, f in runs) else 1
        if any(k != "other" for s in seen.values() for k in s.values()):  # fungi seen: a large group needs more than one witness
            first = max(first, *(n if len(runs) > size else 0 for size, n in ((20, 3), (200, 6), (1000, 15), (5000, 30))))
        want = OPEN_MIXED if len(kinds) > 1 and any(k == "fungi" for s in seen.values() for k in s.values()) else first
        tried = sum(r in calls for r, _, _ in runs)
        todo += [r for r, _, _ in sorted(runs, key=lambda x: hash_run(x[0])) if r not in calls][:max(0, want - tried)]
        share = Votes((x, k) for s in seen.values() for x, k in s.items())
        for run, named, fungal in runs:
            start = len(rows)
            if run in seen:
                rows += [(run, x, k, "reads", named) for x, k in seen[run].items()]
            elif seen and run not in opened:
                rows += [(run, x, share.kind(x), "group", named) for x in share.loci() if share.of(x) >= .5 * len(seen)]
            elif not seen and fungal and not any(calls[r]["fungal_its"] >= .2 for r in opened):  # nothing recognised
                # a gene in a sample's description is as often a strain's genotype as a marker, and SSU beside 16S is often 16S
                rows += [(run, x, "fungi", "labels", named) for x in named if not key[1].endswith("@3") and (x not in rules.RIBOSOMAL or not key[1].endswith("*"))]
            # Runs that pool many genes are often sorted by gene, so the first reads show only one of them.
            if fungal and seen and len(named) >= 3:
                have = {r[1] for r in rows[start:]}
                rows += [(run, x, "fungi", "labels", named) for x in named if x not in rules.RIBOSOMAL and x not in have]
    return [r[:4] for r in rows if r[1] not in ("16S", "ITS") and (r[1] in TESTED or r[1] in r[4])], todo


class Votes:
    """How many opened runs show each locus, and which kind most of them show."""
    def __init__(self, pairs):
        self.n = defaultdict(lambda: defaultdict(int))
        for locus, kind in pairs:
            self.n[locus][kind] += 1

    def loci(self):
        return list(self.n)

    def of(self, locus):
        return sum(self.n[locus].values())

    def kind(self, locus):
        """A tie is mixed. Left to the order of the runs, it would change from one count to the next."""
        n = self.n[locus]
        most = [k for k in n if n[k] == max(n.values())]
        return most[0] if len(most) == 1 else "mixed"


def hash_run(run):
    """An order that is random but the same every time."""
    import zlib
    return zlib.crc32(run.encode())


def read_calls(path):
    """{run: opened reads}, from open_reads.py."""
    import json
    if not path or not path.exists():
        return {}
    with path.open() as f:
        return {r["run"]: dict(ok=r["status"] == "ok", fungal_its=float(r["fungal_its"] or 0), hits=json.loads(r["hits"] or "{}"))
                for r in csv.DictReader(f)}


def groups(con, its_catalogs):
    """Candidate runs by group. Each ITS catalog is a folder from catalog/build.py. The runs it holds as ITS, and that name no
    other locus, are left out. The studies it could not place, whose labels name neither a marker nor fungi, are added."""
    con.execute("create or replace table known_its (run varchar)")
    con.execute("create or replace table unplaced (study varchar)")
    for d in its_catalogs:
        con.execute(f"insert into known_its select run from read_parquet('{d}/runs.parquet') where status in ('ready', 'ITS, organism unclear', 'other organisms')")
        con.execute(f"insert into unplaced select study from read_parquet('{d}/unscreened.parquet') where read_call = 'unclear'")
    out = defaultdict(list)
    for study, grp, run, named, fungal in con.execute("""
            select study, grp, run, coalesce(named, []), fungal_context from cand
            where study is not null and organism is distinct from 'Saccharomyces cerevisiae' and (len(named) > 0 or run not in (select run from known_its))
            union all select study, '@none', run, [], false from ev
            where study in (select study from unplaced) and lvl is null and not names_other and not fungal_context and len(coalesce(named, [])) = 0""").fetchall():
        out[study, grp].append((run, named, fungal))
    return out


def reviewed():
    """Studies looked at by hand whose labels name a locus for another reason: {(study, locus)}. A locus of * means all."""
    with (Path(__file__).parent / "not_these.csv").open() as f:
        return {(r["study"], r["locus"]) for r in csv.DictReader(f)}


def finish(con, rows, raw, out, ask=True):
    """Add places, real samples and read counts to the rows, and write the tables."""
    import json
    con.register("found_df", pd.DataFrame(rows, columns=["run", "locus", "target", "basis"]))
    con.execute("create or replace table found as select * from found_df")
    held = con.execute("""select run, study, biosample, library_name, experiment_title, librarylayout, reads, mbases, country, country_ena, geo_text
        from ev where run in (select run from found)""").fetchall()
    regions = dict(con.execute("select country, region from ncbi_country where country is not null").fetchall())
    regions.pop("uncalculated", None)
    names = geo_world.Names(regions, [f["properties"] for f in json.loads((raw / "geo/admin1.geojson").read_text())["features"]])
    unit = real_samples.units([(r[0], r[1], r[2], r[3], r[4]) for r in held])
    again = real_samples.repeats([(r[0], r[2], r[6], r[7], False) for r in held])
    counts = {}
    if ask:
        missing = sorted({r[1] for r in held if r[1] and not r[6]})
        with ThreadPoolExecutor(4) as pool:
            for x in pool.map(real_samples.ask_ena, missing):
                counts.update(x or {})
    reads = real_samples.read_counts([(r[0], r[1], r[5], r[6]) for r in held], counts)
    place = {}
    for r in held:
        country, region = (r[8], regions.get(r[8])) if r[8] and r[8] != "uncalculated" else names.from_text((r[9] or "").split(":")[0])
        if not country:
            country, region = next((x for x in map(names.from_text, (r[10] or "").split(" | ")) if x[0]), (None, None))
        place[r[0]] = (country, region or "Location unknown")
    con.register("facts_df", pd.DataFrame([(r[0], unit[r[0]][0], again.get(r[0]), reads[r[0]], *place[r[0]]) for r in held],
                                          columns=["run", "sample_unit", "repeat_of", "read_count", "place", "region"]))
    con.register("groups_df", pd.DataFrame([(k, g) for k, (g, _) in rules.LOCI.items()], columns=["locus", "locus_group"]))
    con.execute(f"""create or replace table run_loci as
        select f.run, e.study, e.biosample, d.sample_unit, d.repeat_of, f.locus, g.locus_group, f.target, f.basis,
          case when e.organism ilike '%metagenom%' or e.organism ilike 'uncultured%' or not e.fungal_context or not e.org_fungus
            then 'environment or host' else 'isolate or culture' end material,
          d.place country, d.region, coalesce(d.place in {CORE}, false) north_america, d.read_count::bigint read_count, e.organism, e.platform,
          e.releasedate released, e.title study_title
        from found f join facts_df d using (run) join ev e using (run) left join groups_df g using (locus)""")
    drop = pd.DataFrame(sorted(reviewed()), columns=["study", "locus"])
    con.register("drop_df", drop)
    con.execute("delete from run_loci r where exists (select 1 from drop_df d where d.study = r.study and d.locus in (r.locus, '*'))")
    con.execute(f"copy (select * from run_loci order by locus, study, run) to '{out}/run_loci.parquet' (format parquet, compression zstd)")
    con.execute(f"""copy (select scope, locus_group, locus, target, count(distinct study) studies, count(distinct sample_unit) samples,
          count(distinct run) runs, sum(read_count)::bigint reads, count(distinct study) filter (basis <> 'labels') studies_checked_by_reads
        from (select *, 'World' scope from run_loci union all select *, 'North America' from run_loci where north_america)
        where repeat_of is null group by all order by scope desc, target, samples desc) to '{out}/summary.csv' (header)""")
    con.execute(f"""copy (select study, any_value(study_title) title, locus, target, mode(basis) basis, mode(material) material,
          string_agg(distinct country, '; ') countries, bool_or(north_america) north_america, count(distinct sample_unit) samples,
          sum(read_count)::bigint reads, max(released) released
        from run_loci where repeat_of is null group by study, locus, target order by locus, target, samples desc) to '{out}/study_loci.csv' (header)""")


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--raw", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--calls", type=Path, help="opened reads, from open_reads.py")
    p.add_argument("--its-catalog", type=Path, nargs="*", default=[], help="folders written by catalog/build.py")
    p.add_argument("--db", default="loci.duckdb")
    p.add_argument("--memory", default="10GB")
    p.add_argument("--from-step", choices=["load", "evidence", "decide"], default="load")
    p.add_argument("--no-ask", action="store_true", help="do not ask ENA for missing read counts")
    a = p.parse_args()
    a.out.mkdir(parents=True, exist_ok=True)
    con = duckdb.connect(a.db)
    con.execute(f"set memory_limit='{a.memory}'; set preserve_insertion_order=false")
    its_rules().register(con)
    rules.register(con)
    if a.from_step == "load":
        load(con, a.raw)
    if a.from_step != "decide":
        evidence(con)
    rows, todo = decide(groups(con, a.its_catalog), read_calls(a.calls))
    (a.out / "to_open.csv").write_text("run\n" + "".join(f"{r}\n" for r in todo))
    finish(con, rows, a.raw, a.out, ask=not a.no_ask)
    print(f"{len(rows):,} rows; {len(todo):,} runs to open next")


if __name__ == "__main__":
    main()
