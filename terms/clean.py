"""Put what was sampled, habitat, host and location of every catalog sample into consistent terms.

    python clean.py --catalog catalog_dir --raw raw --out out [--recovered recovered_values.parquet] [--globalfungi samples.txt.gz --links samples.csv.gz]

The submitter's words are never changed: every term sits beside the text and field it came from. See README.md.
"""
import argparse
import json
import re
from collections import defaultdict
from pathlib import Path

import duckdb
import pandas as pd

import classify
from classify import codes, tidy
from hosts import NOT_HOSTS, Taxa, Titles, candidates, describe
from place import add_places
from vocab import ANIMAL, HABITATS, HOST_NAMES, LABEL_HABITAT, LABEL_HOST, LABEL_MATERIAL, MATERIALS, NOT_FROM_ABSTRACT, PLACE_NAME, PLANT_ORGANS

MATERIAL_ORDER = ["isolation_source", "env_medium", "tissue_type", "host_body_site", "env_local", "sample_title", "sample_name", "library_name", "description", "env_broad", "host_text"]
HABITAT_ORDER = ["env_local", "env_broad", "isolation_source", "env_medium", "sample_title", "description"]
GF_MATERIAL = {"soil": "soil", "topsoil": "soil", "root": "root", "air": "air", "rhizosphere soil": "rhizosphere soil", "deadwood": "dead wood", "water": "water", "litter": "litter",
               "sediment": "sediment", "root + rhizosphere soil": "root and soil", "dust": "dust or surface", "mosses": "moss or lichen", "lichen": "moss or lichen", "coral": "coral or sponge",
               "fungal sporocarp": "fungus", "algae": "algae", "glacial ice debris": "snow or ice", "shoot": "plant, part unstated"}
GF_HABITAT = {"forest": "forest", "cropland": "farmland", "grassland": "grassland", "desert": "desert", "shrubland": "shrubland", "tundra": "tundra or alpine", "woodland": "woodland or savanna",
              "wetland": "wetland", "mangrove": "wetland"}                # 'aquatic' and 'anthropogenic' cover several of our terms
GF_CREDIT = "GlobalFungi Release 6"
TERMS_VERSION = "2026-12-24.1"                                             # change whenever a rule or term changes


def load(con, catalog, raw):
    con.execute(f"create view runs as select * from '{catalog}/runs.parquet'")
    con.execute(f"create view ena as select * from read_csv('{raw}/samples/*.tsv', delim='\t', header=true, all_varchar=true, quote='', union_by_name=true)")
    text = "env_medium env_local env_broad isolation_source host organism sample_name library_name geo_text country state lat lon location_flag region_group".split()
    first = ", ".join(f"arg_min({c}, run) filter (where {c} is not null) as {c}" for c in text)
    df = con.execute(f"""
        with r as (select coalesce(biosample, run) as sample, biosample is null as no_biosample, arg_min(study, run) as study, count(distinct study) as studies, count(*) as runs,
                          count(*) filter (where status = 'ready') as runs_ready, {first} from runs group by 1, 2),
        e as (select * from ena qualify row_number() over (partition by sample_accession) = 1)
        select r.sample, r.no_biosample, r.study, r.studies, r.runs, r.runs_ready, r.region_group, r.country, r.state, r.lat, r.lon, r.location_flag,
               coalesce(e.environmental_medium, r.env_medium) as env_medium, coalesce(e.local_environmental_context, r.env_local) as env_local,
               coalesce(e.broad_scale_environmental_context, r.env_broad) as env_broad, coalesce(e.isolation_source, r.isolation_source) as isolation_source,
               e.tissue_type, e.host_body_site, e.sample_title, e.description, e.collection_date as date_original, r.sample_name, r.library_name, coalesce(e.country, r.geo_text) as geo_text,
               coalesce(e.host, r.host) as host_text, e.host_tax_id, coalesce(e.scientific_name, r.organism) as organism
        from r left join e on e.sample_accession = r.sample order by r.sample""").df().astype(object)
    return df.where(df.notna(), None)


def drop_filled_down(df):
    """Spreadsheet fill-down turns one ontology code into a run of consecutive ones. Those codes mean nothing, so they are not read."""
    bad = set()
    for col in ("env_medium", "env_local", "env_broad"):
        by_study = defaultdict(set)
        for study, value in zip(df.study, df[col]):
            for c in codes(value):
                prefix, number = c.split(":")
                by_study[study, prefix].add(int(number))
        for (study, prefix), numbers in by_study.items():
            n = sorted(numbers)
            if len(n) >= 5 and sum(b - a == 1 for a, b in zip(n, n[1:])) >= 0.7 * (len(n) - 1):
                bad.add((study, col))
    return bad


def study_terms(con):
    """What a study's title says about all its samples, or its abstract when that names exactly one thing."""
    out = {}
    for study, title, abstract in con.execute("select study, any_value(title), any_value(abstract) from studies group by 1").fetchall():
        t, a = tidy(title), tidy(abstract)
        for kind, rules, one in (("material", classify.MATERIAL_RULES, classify.one_material), ("habitat", classify.HABITAT_RULES, classify.one_habitat)):
            found = classify.hits(PLACE_NAME.sub(" ~ ", t), rules)
            if found:
                term = one(found)[0]
                if kind == "material" and term == "soil" and re.search(r"\baquatic\b", t, re.I):
                    continue                                                # "soil and aquatic ecosystems": either could be sampled
                if term and not (kind == "material" and term.endswith("part unstated")):
                    out[study, kind] = (term, "study title", title)
                continue
            found = classify.hits(PLACE_NAME.sub(" ~ ", a), rules)
            if len(found) == 1 and not found[0].endswith("part unstated") and found[0] not in NOT_FROM_ABSTRACT:
                out[study, kind] = (found[0], "study abstract", None)
    return out


def label_terms(organism):
    label = (organism or "").lower()
    if "metagenome" not in label:
        return None, None
    words = tidy(label.replace(" metagenome", " "))
    m = LABEL_MATERIAL[label] if label in LABEL_MATERIAL else classify.material(words)[0]
    h = LABEL_HABITAT[label] if label in LABEL_HABITAT else classify.habitat(words)[0]
    return m, h


def pick_material(r, texts, label, study):
    """First field that names one material; a later field may only make it more exact."""
    term = field = note = None
    other = set()
    for col in MATERIAL_ORDER:
        text = texts.get(col)
        if not text or (col == "description" and len(text) > 200):
            continue
        found, why = classify.material(text)
        if not found:
            note = note or (f"{col}: {why}" if why else None)
        elif term is None or classify.refines(term, found):
            term, field = found, col
            note = f"{col}: {why}" if why else note
        elif found != term and not classify.refines(found, term) and col not in ("host_text", "env_broad"):
            other.add(found)
    if label and (term is None or classify.refines(term, label)):
        term, field = label, "organism"
    elif label and label != term and not classify.refines(label, term):
        other.add(label)
    basis = "sample type label" if field == "organism" else "sample record" if term else None
    if (term is None or term.endswith("part unstated")) and study:
        if term is None or classify.refines(term, study[0]):
            term, field, basis = study[0], study[1], "study"
    if other and term:
        note = "; ".join(filter(None, [note, "other fields suggest: " + ", ".join(sorted(other))]))
    return term, field, basis, note


def pick_habitat(texts, label, study):
    note = None
    for col in HABITAT_ORDER:
        text = texts.get(col)
        if not text or (col == "description" and len(text) > 200):
            continue
        found, why = classify.habitat(text)
        if found == "urban or garden" and col == "env_broad" and re.search(r"urban|city", text, re.I):
            later = [classify.habitat(texts[c])[0] for c in HABITAT_ORDER[2:] if texts.get(c)]
            found = next((x for x in later if x), found)
        if found == "woodland or savanna" and col == "env_local" and not re.search("savann?a", text, re.I) and classify.habitat(texts.get("env_broad", ""))[0] == "forest":
            found, col = "forest", "env_broad"                               # local "woodland" in a "forest biome" is a wood, not open savanna
        if found:
            return found, col, "sample record", note
        note = note or (f"{col}: {why}" if why else None)
    if label:
        return label, "organism", "sample type label", note
    if study:
        return study[0], study[1], "study", note
    return None, None, None, note


def main():
    ap = argparse.ArgumentParser()
    for name in ("--catalog", "--raw", "--out"):
        ap.add_argument(name, required=True)
    for name in ("--recovered", "--globalfungi", "--links"):
        ap.add_argument(name)
    a = ap.parse_args()
    out, raw = Path(a.out), Path(a.raw)
    out.mkdir(parents=True, exist_ok=True)
    con = duckdb.connect()
    df = load(con, a.catalog, raw)
    con.execute(f"create view studies as select * from '{a.catalog}/studies.parquet'")
    print(f"{len(df):,} samples")

    names = json.loads((raw / "labels.json").read_text())
    bad = drop_filled_down(df)
    by_study = study_terms(con)
    titles = dict(con.execute("select study, any_value(title) from studies group by 1").fetchall())
    organism = {o: label_terms(o) for o in df.organism.unique()}
    clean = {}

    def words(value, strip=False):
        key = (value, strip)
        if key not in clean:
            clean[key] = tidy(classify.CODE.sub(" ", value) if strip else value, names)
        return clean[key]

    # Hosts: look every name up first, then assign.
    taxa = Taxa(raw / "taxa_cache.json")
    host_texts = {t: candidates(t) for t in df.host_text.dropna().unique()}
    plain = {o for o in df.organism.dropna().unique() if "metagenome" not in o.lower()}
    taxa.fetch([f"tax-id/{i}" for i in df.host_tax_id.dropna().unique()])
    print('looking up host names', flush=True)
    taxa.fetch([f"any-name/{n}" for ns in host_texts.values() for n in ns] + [f"any-name/{o}" for o in plain] + [f"any-name/{n}" for n in [*LABEL_HOST.values(), *HOST_NAMES.values()]])
    described = {}

    def taxon(t):
        if t and t["taxId"] not in described:
            described[t["taxId"]] = describe(t)
        return described[t["taxId"]] if t else None

    named = {text: next((t for t in map(taxa.by_name, ns) if t), None) for text, ns in host_texts.items()}
    label_host = {}
    for o in df.organism.dropna().unique():
        first = o.lower().split()[0]
        label_host[o] = taxa.by_name(LABEL_HOST[first]) if "metagenome" in o.lower() and first in LABEL_HOST and "nest" not in o.lower() and "garden" not in o.lower() else None
    organism_host = {o: t for o in plain if (t := taxa.by_name(o)) and re.search("Embryophyta|Metazoa", t["lineage"])}

    resolved = [t for t in [*named.values(), *organism_host.values(), *(taxa.by_id(i) for i in df.host_tax_id.dropna().unique())] if t]
    in_title = Titles(taxa, {t["taxId"]: t for t in resolved if re.search("Embryophyta|Metazoa", t["lineage"])}.values())
    title_host = {s: in_title.host(t) for s, t in titles.items()}
    roles = run_roles(con, out, words)
    rows = []
    for r in df.itertuples(index=False):
        texts = {}
        for col in dict.fromkeys(MATERIAL_ORDER + HABITAT_ORDER):
            value = getattr(r, col)
            if isinstance(value, str) and value:
                texts[col] = words(value, (r.study, col) in bad)
        if texts.get("description") == texts.get("sample_title"):
            texts.pop("description", None)
        for name in ("sample_name", "library_name"):                       # accession numbers and barcodes carry no words
            if texts.get(name) and not re.search(r"[A-Za-z]{4}", texts[name]):
                texts.pop(name)

        role, role_from, role_text = roles.get(r.sample, (None, None, None))
        if not role and (r.organism or "").lower() == "blank sample":
            role, role_from, role_text = "negative", "organism", r.organism
        if not role:
            for col in ("isolation_source", "env_medium", "host_text", "sample_title", "description", "tissue_type"):
                role = classify.role(texts.get(col))
                if role:
                    role_from, role_text = col, getattr(r, col)
                    break
        kept = next((c for c in ("env_local", "env_medium", "env_broad", "isolation_source", "sample_title", "description") if texts.get(c) and classify.controlled(texts[c])), None)
        date_from, date_to, date_precision = classify.when(r.date_original)

        # Host
        t, basis, host_from = None, None, None
        if r.host_tax_id and (r.host_text or "").lower() not in NOT_HOSTS:
            t, basis, host_from = taxa.by_id(r.host_tax_id), "sample record", "host"
        if not t and r.host_text:
            t, basis, host_from = named.get(r.host_text), "sample record", "host"
        if not t and r.organism in organism_host:
            t, basis, host_from = organism_host[r.organism], "sample record", "organism"
        if not t and label_host.get(r.organism):
            t, basis, host_from = label_host[r.organism], "sample type label", "organism"
        host = taxon(t)
        if not host:
            basis = host_from = None
        if host and host_from == "host":
            texts.pop("host_text", None)                                    # "Musa acuminata" is a name, not a material

        from_study = lambda kind: by_study.get((r.study, kind)) if r.studies == 1 else None   # a sample shared by studies takes nothing from one of them
        label_m, label_h = organism[r.organism]
        material, material_from, material_basis, material_note = pick_material(r, texts, label_m, from_study("material"))
        habitat, habitat_from, habitat_basis, habitat_note = pick_habitat(texts, label_h, from_study("habitat"))
        if not host and r.studies == 1 and title_host.get(r.study) and material and (material in PLANT_ORGANS | ANIMAL or material in ("plant, part unstated", "rhizosphere soil", "root and soil", "wood")):
            candidate = taxon(title_host[r.study])
            if candidate["host_kingdom"] == ("animal" if material in ANIMAL else "plant"):
                host, basis, host_from = candidate, "study", "study title"
        if host and host["host_group"] == "fungus" and material in ANIMAL:      # the pathogen being studied, not the animal swabbed
            host = basis = host_from = None
        if not material and host and host["host_kingdom"] in ("plant", "animal", "human") and (r.organism in organism_host or r.organism == "whole organism metagenome"):
            material, material_from, material_basis = ("plant, part unstated" if host["host_kingdom"] == "plant" else "animal, part unstated"), "organism", "sample type label"
        if material in ANIMAL and host and (host["host_group"] == "human" or not habitat) and habitat_basis != "sample record" \
                or material in ANIMAL and host and host["host_group"] == "human" and habitat not in ("indoor",):
            habitat, habitat_from, habitat_basis = "human or animal body", None, "from material and host"
        elif material in ANIMAL and not habitat and material not in ("nest or hive", "coral or sponge"):
            habitat, habitat_from, habitat_basis = "human or animal body", None, "from material and host"
        if habitat == "desert" and r.region_group == "Antarctica":
            habitat = "tundra or alpine"                                   # as for "polar desert"
        relation = None
        if host:
            living = material in PLANT_ORGANS or material in ANIMAL or material in ("plant, part unstated", "wood", "moss or lichen", "algae", "fungus")
            relation = "sampled" if living else "associated" if material else "unstated"
        # Setting: a potting-soil sample is not a natural occurrence, even when its soil came from a forest.
        if kept or habitat == "greenhouse or laboratory":
            setting, setting_from = "greenhouse or laboratory", kept or habitat_from
        elif habitat == "indoor":
            setting, setting_from = "indoor", habitat_from
        elif habitat and habitat != "human or animal body" and habitat_basis == "sample record":
            setting, setting_from = "outdoor", habitat_from
        else:
            setting, setting_from = None, None

        if role in ("negative", "mock"):                                     # a blank is not a sample of anything
            material = material_basis = material_from = habitat = habitat_basis = habitat_from = host = basis = host_from = relation = setting = setting_from = None

        original = lambda col: None if col is None else titles.get(r.study) if col == "study title" else None if col == "study abstract" else getattr(r, col)
        rows.append(dict(
            sample=r.sample, study=r.study, runs=r.runs, runs_ready=r.runs_ready, region_group=r.region_group,
            sample_role=role or "sample", sample_role_basis="stated" if role else "assumed", sample_role_from=role_from, sample_role_original=role_text,
            material=material, material_group=MATERIALS[material][0] if material else None, material_basis=material_basis, material_from=material_from,
            material_original=original(material_from), material_note=material_note,
            habitat=habitat, habitat_basis=habitat_basis, habitat_from=habitat_from, habitat_original=original(habitat_from), habitat_note=habitat_note,
            setting=setting, setting_from=setting_from,
            **(host or dict.fromkeys(["host", "host_taxid", "host_rank", "host_species", "host_family", "host_group", "host_kingdom", "host_common_name"])),
            host_relation=relation, host_basis=basis, host_from=host_from, host_original=original(host_from) if host_from and host_from != "host" else r.host_text, host_submitted=r.host_text,
            country=r.country, state=r.state, place_original=r.geo_text, lat_archive=r.lat, lon_archive=r.lon, location_flag=r.location_flag,
            collected_from=date_from, collected_to=date_to, collected_precision=date_precision, collected_original=r.date_original))
    res = pd.DataFrame(rows)

    if a.globalfungi:
        add_globalfungi(res, a.globalfungi, a.links, con)
    res["terms_version"] = TERMS_VERSION
    res = add_places(res, raw / "Ecoregions2017.zip", a.recovered)
    con.register("res", res)
    con.execute(f"copy (select * replace (host_taxid::integer as host_taxid) from res order by sample) to '{out}/sample_terms.parquet' (format parquet, compression zstd)")
    write_vocabulary(out)
    summary(con, out)


def run_roles(con, out, words):
    """Controls marked on single runs, written to run_roles.parquet. Returns {sample: (role, field, words)}, 'mixed' where runs differ."""
    rows, by_sample = [], defaultdict(list)
    for run, sample, *names in con.execute("select run, coalesce(biosample, run), library_name, sample_name, experiment_title from runs").fetchall():
        role = field = text = None
        for field, text in zip(("library_name", "sample_name", "experiment_title"), names):
            role = (classify.role(words(text), title=True) if field == "experiment_title" else classify.role_in_name(text)) if text else None
            if role:
                break
        by_sample[sample].append((role, field, text))
        if role:
            rows.append((run, sample, role, "stated", field, text, TERMS_VERSION))
    table = pd.DataFrame(rows, columns=["run", "sample", "control_role", "control_role_basis", "control_role_from", "control_role_original", "terms_version"])
    table.to_parquet(out / "run_roles.parquet", index=False)
    result = {}
    for sample, found in by_sample.items():
        marked = [f for f in found if f[0]]
        if marked:
            same = len(marked) == len(found) and len({f[0] for f in marked}) == 1
            result[sample] = marked[0] if same else ("mixed", marked[0][1], marked[0][2])
    return result


def add_globalfungi(res, table, links, con):
    """GlobalFungi's own reading of the same samples: kept in its own columns, and used where the archive says nothing."""
    g = pd.read_csv(table, sep="\t", dtype=str, low_memory=False, usecols=["sample_ID", "sample_type", "environment_type"])
    g = g.merge(pd.read_csv(links, dtype=str)[["gf_sample", "catalog_runs"]].dropna(), left_on="sample_ID", right_on="gf_sample")
    of_run = dict(con.execute("select run, coalesce(biosample, run) from runs").fetchall())
    seen = defaultdict(set)
    for r in g.itertuples(index=False):
        for run in re.findall(r"[SED]RR\d+", r.catalog_runs):
            if run in of_run:
                seen[of_run[run]].add((r.sample_type, r.environment_type))
    one = {s: next(iter(v)) for s, v in seen.items() if len(v) == 1}
    res["globalfungi_sample_type"] = [one.get(s, (None, None))[0] for s in res["sample"]]
    res["globalfungi_environment"] = [one.get(s, (None, None))[1] for s in res["sample"]]
    for ours, theirs, terms in (("material", "globalfungi_sample_type", GF_MATERIAL), ("habitat", "globalfungi_environment", GF_HABITAT)):
        mapped = res[theirs].map(terms)
        fill = mapped.notna() & ~res.sample_role.isin(["negative", "mock"]) & (res[ours].isna() | (res[f"{ours}_basis"] == "study"))
        res[f"{ours}_before_globalfungi"] = res[ours]
        res.loc[fill, ours] = mapped[fill]
        res.loc[fill, f"{ours}_basis"] = GF_CREDIT
        res.loc[fill, f"{ours}_from"] = theirs
        res.loc[fill, f"{ours}_original"] = res.loc[fill, theirs]
        res.loc[fill, f"{ours}_note"] = None
    res["material_group"] = [MATERIALS[m][0] if isinstance(m, str) else None for m in res.material]


def write_vocabulary(out):
    rows = [dict(field="material", term=t, group=g, ontology=o, covers=c) for t, (g, o, c) in MATERIALS.items()]
    rows += [dict(field="habitat", term=t, group=None, ontology=o, covers=c) for t, (o, c) in HABITATS.items()]
    pd.DataFrame(rows).to_csv(out / "vocabulary.csv", index=False)


def summary(con, out):
    q = lambda s: con.execute(s).fetchall()
    where, scope = "region_group = 'USA, Canada, Mexico' and runs_ready > 0", "samples with a ready run in USA, Canada or Mexico"
    if not q(f"select count(*) from res where {where}")[0][0]:
        where, scope = "runs_ready > 0", "samples with a ready run"            # the world catalog holds no samples from there
    n = q(f"select count(*) from res where {where}")[0][0]
    s = {"scope": scope, "samples": n}
    for col in ("material", "habitat", "host", "country", "state", "lat", "ecoregion", "setting", "collected_from"):
        s[f"with_{col}"] = q(f"select count({col}) from res where {where}")[0][0]
    for col in ("sample_role", "material", "material_basis", "habitat", "habitat_basis", "host_group", "biome", "setting", "location_quality", "collected_precision"):
        s[col] = {str(k): v for k, v in q(f"select {col}, count(*) from res where {where} group by 1 order by 2 desc")}
    s["by_region"] = {r: dict(zip(("samples", "with_material", "with_habitat", "with_host", "with_lat"), v)) for r, *v in
                      q(f"select region_group, count(*), count(material), count(habitat), count(host), count(lat) from res where {where} group by 1 order by 2 desc")}
    (out / "summary.json").write_text(json.dumps(s, indent=1))
    print(json.dumps(s, indent=1))


if __name__ == "__main__":
    main()
