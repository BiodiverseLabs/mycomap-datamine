import sys
from pathlib import Path

import pandas as pd
from shapely.geometry import box

sys.path.insert(0, str(Path(__file__).parent.parent))
import fill_globalfungi as fg
from place import quality

GF = fg.GF_CREDIT


class Places:   # Chile is the only land
    props = [{"ADMIN": "Chile"}, {"ADMIN": "Peru"}]

    def find(self, lats, lons, tolerance):
        return [0 if box(-75, -50, -68, -20).covers(p) else 1 if p.y > -15 else -1 for p in map(fg_point, lons, lats)]


def fg_point(x, y):
    from shapely import Point
    return Point(x, y)


def table(**columns):
    base = dict.fromkeys(["country", "state", "lat", "lon", "coordinates_basis", "coordinate_decimals", "ecoregion", "biome", "location_flag", "collected_from", "collected_to", "collected_precision",
                          "collected_original", "habitat", "habitat_basis", "habitat_from", "habitat_original", "material", "material_group", "material_basis", "material_from", "material_original", "region_group"])
    n = len(columns["sample"])
    return pd.DataFrame({"sample_role": ["sample"] * n, "terms_version": ["old"] * n, **{k: pd.Series([None] * n, dtype=object) for k in base}, **columns})


def values(*rows):
    base = dict(country="Chile", latitude=-33.5, longitude=-70.6, sample_type="soil", biome="forest", sampling_year_from=2015.0, sampling_year_to=2015.0, ph_study=5.5, doi="10.1/x", fills_coordinates=True)
    return pd.DataFrame([{**base, **r} for r in rows])


def run(t, v, monkeypatch):
    monkeypatch.setattr(fg, "ecoregions", lambda z, lats, lons: [("Matorral", "Mediterranean")] * len(lats))
    return fg.fill(t, v, Places(), None).set_index("sample")


def test_fills_only_what_is_empty_and_can_be_undone(monkeypatch):
    t = table(sample=["empty", "full", "blank", "other"], sample_role=["sample", "sample", "negative", "sample"], country=[None, "Peru", None, None],
              lat=[None, -12.0, None, None], lon=[None, -77.0, None, None], coordinates_basis=[None, "sample record", None, None], habitat=[None, "farmland", None, None],
              material=[None, "root", None, None], collected_from=[None, "2011-01-02", None, None], collected_to=[None, "2011-01-02", None, None], collected_original=["missing", "2011-01-02", None, None])
    r = run(t, values(dict(sample="empty"), dict(sample="full"), dict(sample="blank")), monkeypatch)
    x = r.loc["empty"]
    assert (x.country, x.lat, x.habitat, x.material, x.collected_from, x.collected_precision, x.location_quality) == ("Chile", -33.5, "forest", "soil", "2015", "year", "recovered coordinates")
    assert {x.country_basis, x.coordinates_basis, x.habitat_basis, x.material_basis, x.collected_basis} == {GF}
    assert x.globalfungi_filled == "country, coordinates, date, habitat, material" and x.collected_original == "missing"
    x = r.loc["full"]
    assert (x.country, x.lat, x.habitat, x.material, x.collected_from, x.country_basis) == ("Peru", -12.0, "farmland", "root", "2011-01-02", "catalog")
    assert pd.isna(x.globalfungi_filled) and x.globalfungi_ph == 5.5
    assert r.loc[["blank", "other"], ["country", "lat", "habitat", "globalfungi_filled", "globalfungi_ph"]].isna().all().all()

    back = fg.remove(r.reset_index())
    assert set(back.columns) == {*t.columns, "location_quality"}
    same = t.columns.drop("terms_version")
    assert back[same].astype(object).where(back[same].notna(), None).equals(t[same].astype(object).where(t[same].notna(), None))


def test_values_left_out(monkeypatch):
    t = table(sample=list("abcde"), country=["Peru", "Chile", "Chile", None, None], habitat=[None, None, "marine or coastal", None, None], collected_original=["spring 2011", None, None, None, None])
    sea = dict(latitude=-33.0, longitude=-90.0)
    r = run(t, values(dict(sample="a"), dict(sample="b", **sea), dict(sample="c", **sea), dict(sample="d", fills_coordinates=False, biome="anthropogenic"), dict(sample="e"), dict(sample="e", latitude=-34.0)), monkeypatch)
    assert r.lat.notna().tolist() == [False, False, True, False, False]   # other country, at sea, marine sample, far from the archive, two values for one BioSample
    assert pd.isna(r.loc["a", "collected_from"])                          # the submitter gave a date, though not one we can read
    assert pd.isna(r.loc["d", "habitat"]) and r.loc["d", "country"] == "Chile"


def test_missing_state_is_not_a_state():
    nan = float("nan")
    assert [quality(nan, None, None, s, c, None) for s, c in (("Ohio", "USA"), (nan, "China"), (nan, nan), (None, None))] == ["state only", "country only", None, None]
