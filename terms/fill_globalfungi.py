"""Fill empty values in a finished sample_terms table from GlobalFungi, or take them out again.

    python fill_globalfungi.py sample_terms.parquet out.parquet --values globalfungi_samples.parquet --raw raw
    python fill_globalfungi.py sample_terms.parquet out.parquet --remove

globalfungi_samples.parquet comes from recover/globalfungi.py. raw holds Ecoregions2017.zip (fetch.py) and geo/admin0.geojson (catalog/).
A value already in the table is never changed. globalfungi_filled lists what was filled in each row, and --remove clears just that.
"""
import argparse
import sys
from pathlib import Path

import duckdb
import pandas as pd

HERE = Path(__file__).resolve().parent
sys.path += [str(HERE), str(HERE.parent / "catalog")]
import geo
import geo_world
from clean import GF_CREDIT, GF_HABITAT, GF_MATERIAL, TERMS_VERSION
from place import decimals, ecoregions, quality
from vocab import MATERIALS

FILLED = {  # what --remove clears for each kind of value
    "country": ["country"],
    "coordinates": ["lat", "lon", "coordinates_basis", "coordinate_decimals", "ecoregion", "biome"],
    "date": ["collected_from", "collected_to", "collected_precision"],
    "habitat": ["habitat", "habitat_basis", "habitat_from", "habitat_original"],
    "material": ["material", "material_group", "material_basis", "material_from", "material_original"],
}
NO_DATE = r"(?i)\s*(missing|not[ _](collected|applicable|available|provided|recorded)|n/?a|unknown|none)\b.*"   # a submitter's date we could not read is not an empty one
ADDED = ["country_basis", "collected_basis", "globalfungi_ph", "globalfungi_paper", "globalfungi_filled"]


def one_value(x):
    s = set(x.dropna())
    return s.pop() if len(s) == 1 else None


def misplaced(points, places):
    """True for each point (country, lat, lon, habitat) that lies in another country, or at sea when the sample is not from the sea."""
    names = geo_world.Names({}, [])
    inside = [names.canonical(p["ADMIN"]) for p in places.props] + [None]
    at = [inside[j] for j in places.find(points.lat.tolist(), points.lon.tolist(), 0.5)]
    return pd.Series([h != "marine or coastal" if a is None else isinstance(c, str) and a != c and frozenset((c, a)) not in geo_world.SAME
                      for a, c, h in zip(at, points.country, points.habitat)], index=points.index, dtype=bool)


def located(res):
    return [quality(*x) for x in zip(res.lat, res.coordinates_basis, res.location_flag, res.state, res.country, res.habitat)]


def fill(res, values, places, zipped):
    res = res.copy()
    use = ["country", "sample_type", "biome", "sampling_year_from", "sampling_year_to", "ph_study", "doi"]
    # Several samples of ours can share one BioSample: only what they agree on. A point needs both its numbers.
    v = values.assign(point=[(a, b) if ok else None for a, b, ok in zip(values.latitude, values.longitude, values.fills_coordinates)],
                      years=[(int(a), int(a if pd.isna(b) else b)) if pd.notna(a) else None for a, b in zip(values.sampling_year_from, values.sampling_year_to)])
    v = v.dropna(subset=["sample"]).groupby("sample")[["point", "years", *use]].agg(one_value).reindex(res["sample"])
    v.index = res.index
    ok = ~res.sample_role.isin(["negative", "mock"])
    filled = {}

    f = filled["country"] = ok & res.country.isna() & res.lat.isna() & v.country.notna()
    res["country_basis"] = res.country.notna().map({True: "catalog", False: None})
    res.loc[f, "country"], res.loc[f, "country_basis"] = v.country[f], GF_CREDIT

    f = ok & res.lat.isna() & v.point.notna()
    points = pd.DataFrame({"country": res.country[f], "lat": [p[0] for p in v.point[f]], "lon": [p[1] for p in v.point[f]], "habitat": res.habitat[f]}, index=res.index[f])
    points = points[~misplaced(points, places)]
    f = filled["coordinates"] = pd.Series(res.index.isin(points.index), index=res.index)
    res.loc[f, ["lat", "lon"]], res.loc[f, "coordinates_basis"] = points[["lat", "lon"]], GF_CREDIT
    res.loc[f, "coordinate_decimals"] = [max(decimals(a), decimals(b)) for a, b in zip(points.lat, points.lon)]
    if len(points):
        spots = points[["lat", "lon"]].drop_duplicates()
        names = dict(zip(spots.itertuples(index=False, name=None), ecoregions(zipped, spots.lat.to_numpy(), spots.lon.to_numpy())))
        for i, c in enumerate(("ecoregion", "biome")):
            res.loc[f, c] = [names[p][i] for p in zip(points.lat, points.lon)]

    f = filled["date"] = ok & res.collected_from.isna() & (res.collected_original.isna() | res.collected_original.str.fullmatch(NO_DATE).fillna(False).astype(bool)) & v.years.notna()
    res["collected_basis"] = res.collected_from.notna().map({True: "sample record", False: None})
    res.loc[f, "collected_from"], res.loc[f, "collected_to"] = [str(y[0]) for y in v.years[f]], [str(y[1]) for y in v.years[f]]
    res.loc[f, "collected_precision"] = ["year" if y[0] == y[1] else "range" for y in v.years[f]]
    res.loc[f, "collected_basis"] = GF_CREDIT

    for ours, theirs, terms in (("habitat", "biome", GF_HABITAT), ("material", "sample_type", GF_MATERIAL)):
        term = v[theirs].map(terms)
        if ours == "habitat":
            term[(term == "desert") & (res.region_group == "Antarctica")] = "tundra or alpine"   # as in clean.py
        f = filled[ours] = ok & res[ours].isna() & term.notna()
        res.loc[f, ours], res.loc[f, f"{ours}_original"] = term[f], v[theirs][f]
        res.loc[f, f"{ours}_basis"], res.loc[f, f"{ours}_from"] = GF_CREDIT, f"GlobalFungi {theirs}"
    f = filled["material"]
    res.loc[f, "material_group"] = [MATERIALS[m][0] for m in res.material[f]]

    res["globalfungi_ph"] = v.ph_study.where(ok)
    marks = pd.DataFrame(filled)
    res["globalfungi_filled"] = [", ".join(c for c, x in zip(marks.columns, row) if x) or None for row in marks.itertuples(index=False)]
    res["globalfungi_paper"] = v.doi.where(res.globalfungi_filled.notna() | res.globalfungi_ph.notna())
    res["location_quality"], res["terms_version"] = located(res), TERMS_VERSION
    return res


def remove(res):
    res = res.copy()
    lists = res.globalfungi_filled.fillna("").str.split(", ")
    for kind, columns in FILLED.items():
        res.loc[[kind in x for x in lists], columns] = None
    res = res.drop(columns=ADDED)
    res["location_quality"], res["terms_version"] = located(res), TERMS_VERSION
    return res


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("table")
    ap.add_argument("out")
    ap.add_argument("--values")
    ap.add_argument("--raw")
    ap.add_argument("--remove", action="store_true")
    a = ap.parse_args()
    if not a.remove and not (a.values and a.raw):
        ap.error("give --values and --raw, or --remove")
    con = duckdb.connect()
    types = {n: t for n, t, *_ in con.execute(f"describe select * from '{a.table}'").fetchall()}
    res = pd.read_parquet(a.table)
    if "globalfungi_filled" in res:
        res = remove(res)   # so that a newer GlobalFungi release replaces the old values
    if not a.remove:
        raw = Path(a.raw)
        res = fill(res, pd.read_parquet(a.values), geo.Places(raw / "geo" / "admin0.geojson"), raw / "Ecoregions2017.zip")
        for kind in FILLED:
            f = res.globalfungi_filled.str.contains(kind, na=False)
            print(f"{kind}: {int(f.sum())} samples, {res[f].study.nunique()} studies")
        print(f"any: {int(res.globalfungi_filled.notna().sum())} samples; measured pH: {int(res.globalfungi_ph.notna().sum())}")
    types |= {c: "DOUBLE" if c == "globalfungi_ph" else "VARCHAR" for c in ADDED}
    con.register("res", res)
    con.execute(f"copy (select {', '.join(f'{c}::{types[c]} as {c}' for c in res)} from res order by sample) to '{a.out}' (format parquet, compression zstd)")


if __name__ == "__main__":
    main()
