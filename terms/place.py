"""Location: fill missing coordinates from papers and GlobalFungi, and name the ecoregion each point falls in."""
import pandas as pd
import pyogrio
import shapely


def recovered_points(path):
    """Coordinates found for one sample in a paper's table or in GlobalFungi. Study-wide and untied values are not used."""
    r = pd.read_parquet(path)
    r = r[(r.field == "coordinates") & (r.level == "sample") & r.lat.notna() & r.biosample.notna()]
    r = r.assign(rank=r.source.str.startswith("GlobalFungi").astype(int)).sort_values(["biosample", "rank"])
    spread = r.groupby("biosample")[["lat", "lon"]].agg(lambda x: x.max() - x.min()).max(axis=1)
    r = r[r.biosample.isin(spread[spread < 0.05].index)]                    # sources that disagree by more than about 5 km settle nothing
    return r.drop_duplicates("biosample").set_index("biosample")[["lat", "lon", "source", "paper_key", "credit"]]


def decimals(x):
    text = repr(float(x))
    return 0 if text.endswith(".0") or "e" in text else len(text.split(".")[1])


def ecoregions(zipped, lats, lons):
    """(ecoregion, biome) for each point, from RESOLVE Ecoregions 2017 (CC BY 4.0). Land only."""
    box = (min(lons) - 1, min(lats) - 1, max(lons) + 1, max(lats) + 1)
    _, _, wkb, (eco, biome) = pyogrio.raw.read(f"/vsizip/{zipped}/Ecoregions2017.shp", columns=["ECO_NAME", "BIOME_NAME"], bbox=box)
    shapes = shapely.from_wkb(wkb)
    hit = [(None, None)] * len(lats)
    for reach in (shapely.points(lons, lats), shapely.box(lons - 0.02, lats - 0.02, lons + 0.02, lats + 0.02)):
        left = [i for i, h in enumerate(hit) if h[0] is None]               # second pass: within about 2 km, for shorelines
        for j, i in zip(*shapely.STRtree(reach[left]).query(shapes, predicate="intersects")):   # asked from the polygon side, so each is prepared once
            hit[left[i]] = (eco[j], biome[j])
    return hit


def quality(lat, basis, flag, state, country, habitat):
    """How far a map can trust the point. Plot only the first two."""
    if not pd.isna(lat):
        if isinstance(flag, str) and flag and not (flag == "coordinates at sea" and habitat == "marine or coastal"):
            return "coordinates in doubt"
        return "submitter's coordinates" if basis == "sample record" else "recovered coordinates"
    return "state only" if isinstance(state, str) else "country only" if isinstance(country, str) else None   # an empty cell can be NaN, which counts as true


def add_places(res, zipped, recovered=None):
    res = res.copy()
    res["lat"], res["lon"] = res.lat_archive.astype(float), res.lon_archive.astype(float)
    res["coordinates_basis"] = [None if pd.isna(x) else "sample record" for x in res.lat]
    res["coordinates_paper"] = None
    res["coordinates_differ"] = None
    if recovered:
        p = recovered_points(recovered).reindex(res["sample"])
        p.index = res.index
        fill = res.lat.isna() & p.lat.notna()
        both = res.lat.notna() & p.lat.notna()
        res.loc[both, "coordinates_differ"] = ((res.lat - p.lat).abs() > 0.05) | ((res.lon - p.lon).abs() > 0.07)
        res.loc[fill, ["lat", "lon"]] = p.loc[fill, ["lat", "lon"]].astype(float)
        res.loc[fill, "coordinates_basis"] = p.loc[fill, "source"]
        res.loc[fill, "coordinates_paper"] = p.loc[fill, "paper_key"]
    res["coordinate_decimals"] = pd.array([None if pd.isna(a) else max(decimals(a), decimals(b)) for a, b in zip(res.lat, res.lon)], dtype="Int64")
    points = res.loc[res.lat.notna(), ["lat", "lon"]].drop_duplicates()
    names = dict(zip(points.itertuples(index=False, name=None), ecoregions(zipped, points.lat.to_numpy(), points.lon.to_numpy())))
    found = [names.get((a, b), (None, None)) for a, b in zip(res.lat, res.lon)]
    res["ecoregion"], res["biome"] = [f[0] for f in found], [f[1] for f in found]
    res["location_quality"] = [quality(*x) for x in zip(res.lat, res.coordinates_basis, res.location_flag, res.state, res.country, res.habitat)]
    res.loc[res.location_quality == "coordinates in doubt", ["ecoregion", "biome"]] = None   # a wrong point names a wrong region
    return res
