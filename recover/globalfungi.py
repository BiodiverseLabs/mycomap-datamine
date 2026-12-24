"""Take what GlobalFungi's staff read out of papers for samples whose archive record leaves it out.

    python globalfungi.py --catalog world [north-america ...] --terms sample_terms.parquet [...] --out out --cache cache

GlobalFungi (Release 6) gives a paper for every study, and a place, coordinates, habitat and often soil pH for its samples, but no archive
numbers. Its samples are tied to ours by the numbers printed in the papers and by sample names. Contact addresses in its study table are not kept.
"""
import argparse
import json
import math
import re
import sys
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pandas as pd

HERE = Path(__file__).resolve().parent
sys.path += [str(HERE.parent / "papers"), str(HERE.parent / "catalog")]
import fulltext  # noqa: E402
import geo_world  # noqa: E402
from tables import GF_CREDIT, km  # noqa: E402
from web import Web  # noqa: E402

API = "https://globalfungi.com/api/v1/"
EPMC = "https://www.ebi.ac.uk/europepmc/"
NUMBER = re.compile(r"\b(PRJ(?:NA|EB|DB)\d+|[SED]R[PRX]\d{5,}|SAM(?:N|EA|D)\d+)\b")
MARKER = re.compile(r"(its[12]?|fungal|fungi)$|^(its[12]?|fungal|fungi)")
COUNTRY = {"Azores": "Portugal", "Madeira Islands": "Portugal", "Trinidad": "Trinidad and Tobago"}
BLANK = {"", "NA", "NA_", "None", "nan"}
FAR = 50  # km. Where a study's coordinates usually differ from the archive's by more, GlobalFungi's are not used to fill its gaps
FIELDS = ["country", "latitude", "longitude", "location", "sample_type", "biome", "sampling_year_from", "sampling_year_to", "ph_study"]


def key(x):
    return re.sub(r"[^a-z0-9]", "", x.lower()) if isinstance(x, str) else ""


def table(web, name):
    rows, cursor = [], "0"
    while cursor:
        page = json.loads(web.get(API + name, {"limit": 1000, "cursor": cursor}, "globalfungi"))
        rows += [{k: v for k, v in r.items() if k != "contact"} for r in page["data"]]
        cursor = page["meta"].get("next_cursor")
    return pd.DataFrame(rows)


def printed_numbers(web, doi):
    """Archive numbers in a paper's open text or in Europe PMC's notes on it."""
    hits = json.loads(web.get(EPMC + "webservices/rest/search", {"query": f'DOI:"{doi}"', "format": "json", "resultType": "core"}, "epmc"))["resultList"]["result"]
    if not hits:
        return set()
    found, pmcid = set(NUMBER.findall(json.dumps(hits[0]))), hits[0].get("pmcid")
    if pmcid:
        for k in [k for k, _ in fulltext.files(web, pmcid) if re.search(r"/PMC\d+\.\d+\.xml$", k)][:1]:
            found |= set(NUMBER.findall((web.get(fulltext.BUCKET + k, None, "pmc-xml") or b"").decode("utf-8", "replace")))
    ids = ([f"MED:{hits[0]['pmid']}"] if hits[0].get("pmid") else []) + ([f"PMC:{pmcid[3:]}"] if pmcid else [])
    for q in ids:
        notes = web.get(EPMC + "annotations_api/annotationsByArticleIds", {"type": "Accession Numbers", "format": "JSON", "articleIds": q}, "epmc-notes")
        found |= {n for a in json.loads(notes or b"[]") for x in a.get("annotations", []) for n in NUMBER.findall(x.get("exact", ""))}
    return found


def name_matches(runs, samples, numbered):
    """One row per GlobalFungi sample and run that share a name. Names such as "S1", used by many studies, count only where a number ties the two studies."""
    title = runs.experiment_title.fillna("").str.replace(r"^.*?(?:sequencing|of)[: ]+", "", regex=True).str.replace(r"\s*\((?:CRX|SAMC)\d+\)", "", regex=True)
    parts = []
    for values in (runs.run, runs.biosample, runs.experiment, runs.sample_name, runs.library_name, title):
        k = values.map(key)
        short = k.str.replace(MARKER, "", regex=True)
        part = runs[["study", "run", "country"]]
        parts += [part.assign(k=k)[k != ""], part.assign(k=short)[(short != k) & (short.str.len() >= 2)]]
    names = pd.concat(parts).drop_duplicates(["study", "run", "k"])
    used = names.groupby("k").study.nunique().rename("used")
    g = samples.assign(k=samples.sample_name_in_study.map(key))[["study_id", "sample_id", "k", "country"]].join(used, on="k", how="inner")
    rare = g[g.used <= 40].merge(names, on="k", suffixes=("", "_ours"))
    pairs = pd.DataFrame(sorted(numbered), columns=["study_id", "study"])
    common = g[g.used > 40].merge(pairs, on="study_id").merge(names, on=["study", "k"], suffixes=("", "_ours"))
    return pd.concat([rare, common], ignore_index=True)


def alike(titles):
    """A function giving the share of a paper title's telling words that a study's record repeats."""
    words = lambda t: set(re.findall(r"[a-z]{4,}", str(t).lower()))
    df = Counter(w for t in titles for w in words(t))
    weight = lambda w: math.log(1 + len(titles) / (1 + df[w]))

    def share(title, record):
        a, b = words(title), words(record)
        return sum(map(weight, a & b)) / max(1e-9, sum(map(weight, a)))
    return share


def link(p, numbered):
    """How each pair of studies is tied, or None. p: study_id, study, n (samples matched), total, rare, same_country, alike."""
    share, agree = p.n / p.total, p.same_country.isna() | (p.same_country >= 0.8)
    number = pd.Series([(a, b) in numbered for a, b in zip(p.study_id, p.study)], index=p.index)
    rare = (p.rare >= 0.5) & (p.n >= 5) & agree & ((share >= 0.8) | ((share >= 0.3) & (p.alike >= 0.25)))
    text = (p.n >= 3) & (share >= 0.6) & (p.alike >= 0.45) & agree
    how = pd.Series(None, index=p.index, dtype=object)
    how[text], how[rare] = "sample names and wording", "rare sample names"
    how[number] = "number in the paper and sample names"
    return how


def one_value(x):
    s = set(x.dropna())
    return s.pop() if len(s) == 1 else None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--catalog", nargs="+", required=True)
    ap.add_argument("--terms", nargs="+", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--cache", default="cache")
    a = ap.parse_args()
    web, out = Web(a.cache), Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    papers, samples = table(web, "studies"), table(web, "samples")
    papers["doi"] = papers.doi.fillna("").str.strip().str.lower()
    names = {geo_world.plain(k): v for k, v in geo_world.RENAME.items()}
    samples["country"] = [None if str(c) in BLANK else COUNTRY.get(c) or names.get(geo_world.plain(c), c) for c in samples.country]
    columns = ["run", "study", "bioproject", "biosample", "experiment", "sample_name", "library_name", "experiment_title", "country", "status"]
    runs = pd.concat([pd.read_parquet(Path(c) / "runs.parquet", columns=columns) for c in a.catalog], ignore_index=True)
    units = pd.concat([pd.read_parquet(Path(c) / "sample_units.parquet") for c in a.catalog])
    studies = pd.concat([pd.read_parquet(Path(c) / "studies.parquet", columns=["study", "title", "abstract"]) for c in a.catalog]).drop_duplicates("study").set_index("study")
    record = {s: f"{x.title}. {x.abstract}" for s, x in studies.iterrows()}

    dois = sorted(set(papers.doi) - {""})
    with ThreadPoolExecutor(8) as pool:
        printed = dict(zip(dois, pool.map(lambda d: printed_numbers(web, d), dois)))
    owner = {}
    for c in ("run", "bioproject", "study", "biosample", "experiment"):
        for n, s in zip(runs[c], runs.study):
            if isinstance(n, str):
                owner.setdefault(n, set()).add(s)
    numbered = {(p.study_id, s) for p in papers.itertuples() for n in printed.get(p.doi, ()) for s in owner.get(n, ())}

    m = name_matches(runs, samples, numbered)
    m["same"] = (m.country == m.country_ours).where(m.country_ours.notna()).astype(float)
    p = m.groupby(["study_id", "study"]).agg(n=("sample_id", "nunique"), rare=("used", lambda u: (u <= 3).mean()), same_country=("same", "mean")).reset_index()
    share, title = alike(list(papers.title)), papers.set_index("study_id").title
    p["total"] = p.study_id.map(samples.groupby("study_id").size())
    p["alike"] = [share(title[i], record.get(s, "")) for i, s in zip(p.study_id, p.study)]
    p["how"] = link(p, numbered)
    p = p.dropna(subset=["how"]).merge(papers[["study_id", "doi", "title"]], on="study_id")
    p.to_csv(out / "globalfungi_links.csv", index=False)

    # one row per sample of ours; where several GlobalFungi samples share its name, only what they agree on
    m = m[["study_id", "study", "sample_id", "run"]].drop_duplicates(["sample_id", "run"]).merge(p[["study_id", "study", "how", "doi"]], on=["study_id", "study"])
    r = runs[runs.status == "ready"].merge(units[["run", "sample_unit", "repeat_of"]], on="run")
    r = r[r.repeat_of.isna()].assign(sample=lambda d: d.biosample.fillna(d.run))
    m = m.merge(r[["run", "sample", "sample_unit"]], on="run").merge(samples[["sample_id", *FIELDS]], on="sample_id")
    for c in ("latitude", "longitude", "ph_study", "sampling_year_from", "sampling_year_to"):
        m[c] = pd.to_numeric(m[c], errors="coerce")
    v = m.groupby("sample_unit").agg(**{c: (c, one_value) for c in ("study", "sample", "sample_id", "how", "doi", *FIELDS)}).reset_index()
    v.loc[v.latitude.isna() | v.longitude.isna(), ["latitude", "longitude"]] = None
    t = pd.concat([pd.read_parquet(x, columns=["sample", "sample_role", "country", "lat", "lon", "habitat", "material", "collected_from"]) for x in a.terms])
    v = v.merge(t.drop_duplicates("sample").rename(columns={"country": "archive_country"}), on="sample", how="left")
    v = v[~v.sample_role.isin(["negative", "mock"]) & v.study.notna()]
    both = v.dropna(subset=["lat", "lon", "latitude", "longitude"])
    apart = pd.Series([km((x.lat, x.lon), (x.latitude, x.longitude)) for x in both.itertuples()], index=both.index)
    far = apart.groupby(both.study).median()
    v["km_apart"], v["study_differs"] = apart, v.study.isin(far[far > FAR].index)
    v["fills_country"] = v.archive_country.isna() & v.lat.isna() & v.country.notna()
    v["fills_coordinates"] = v.lat.isna() & v.latitude.notna() & ~v.study_differs
    v["fills_date"] = v.collected_from.isna() & v.sampling_year_from.notna()
    v["fills_habitat"] = v.habitat.isna() & v.biome.notna()
    v["credit"] = GF_CREDIT
    v.drop(columns=["sample_role", "habitat", "material", "collected_from"]).to_parquet(out / "globalfungi_samples.parquet", index=False)
    print(len(p), "pairs of studies;", len(v), "samples in", v.study.nunique(), "studies;", f"{(apart <= 5).mean():.1%} within 5 km and {(apart <= FAR).mean():.1%} within {FAR} km of the archive's point")
    for c in ("fills_country", "fills_coordinates", "fills_date", "fills_habitat"):
        print(f"  {c}: {int(v[c].sum())} samples, {v[v[c]].study.nunique()} studies")
    gain = v[[c for c in v if c.startswith("fills_")]].any(axis=1)
    print(f"  any of these: {int(gain.sum())} samples; with measured pH: {int(v.ph_study.notna().sum())} samples; studies whose coordinates differ: {int((far > FAR).sum())}")


if __name__ == "__main__":
    main()
