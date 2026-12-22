"""Give each run a country, state and coordinates, and say where each came from.

Order for country: NCBI's own country value, then the submitter's place text, then the
coordinates. The original place text is always kept in the catalog.
"""
import json
import re

import pandas as pd
import shapely
from shapely.geometry import shape

ALIASES = {
    "united states": "USA", "united states of america": "USA", "us": "USA", "u.s.a.": "USA", "usa": "USA",
    "puerto rico": "Puerto Rico", "virgin islands": "Virgin Islands",
}
NORTH_AMERICA = {
    "USA", "Canada", "Mexico", "Costa Rica", "Panama", "Greenland", "Puerto Rico", "Nicaragua", "Belize", "Bermuda",
    "Guadeloupe", "Cuba", "Guatemala", "Haiti", "Cayman Islands", "Trinidad and Tobago", "Honduras",
    "Dominican Republic", "Bahamas", "El Salvador", "Netherlands Antilles", "Barbados", "Jamaica",
    "Turks and Caicos Islands", "Dominica", "Martinique", "Saint Kitts and Nevis", "Saint Lucia",
    "Saint Vincent and the Grenadines", "Montserrat", "Grenada", "British Virgin Islands", "Virgin Islands",
    "Antigua and Barbuda", "Aruba", "Curacao", "Anguilla", "Saint Martin", "Navassa Island",
}
NE_NAMES = {"United States of America": "USA", "The Bahamas": "Bahamas", "Curaçao": "Curacao",
            "United States Virgin Islands": "Virgin Islands"}
# Pairs that are the same place under two names, not a location error.
SAME = {("USA", "Puerto Rico"), ("USA", "Virgin Islands"), ("Martinique", "France"), ("Guadeloupe", "France"),
        ("Jan Mayen", "Norway"), ("Netherlands Antilles", "Curacao")}
PAIR = re.compile(r"^\s*(-?\d+(?:\.\d+)?)\s*°?\s*([NS]?)[\s,;]+(-?\d+(?:\.\d+)?)\s*°?\s*([EWO]?)\s*$", re.I)


def parse_pair(text):
    """'43.35 N 85.17 W' -> (43.35, -85.17); None when unreadable, out of range or 0,0."""
    m = PAIR.match(text or "")
    if not m:
        return None
    lat, ns, lon, ew = float(m[1]), m[2].upper(), float(m[3]), m[4].upper()
    lat = -abs(lat) if ns == "S" else lat
    lon = -abs(lon) if ew in ("W", "O") else lon
    if abs(lat) > 90 or abs(lon) > 180 or (lat == 0 and lon == 0):
        return None
    return lat, lon


def country_from_text(text):
    head = re.split(r"[:,;(]", text or "")[0].strip()
    name = ALIASES.get(head.lower(), head)
    return name if name in NORTH_AMERICA else None


class Places:
    def __init__(self, path, keep=lambda p: True):
        feats = [f for f in json.load(open(path))["features"] if f["geometry"] and keep(f["properties"])]
        self.props = [f["properties"] for f in feats]
        self.geoms = [shape(f["geometry"]) for f in feats]
        self.tree = shapely.STRtree(self.geoms)

    def find(self, lats, lons, tolerance):
        """Index of the containing polygon, else the nearest within `tolerance` degrees, else -1."""
        pts = shapely.points(lons, lats)
        hit = [-1] * len(pts)
        for i, j in zip(*self.tree.query_nearest(pts, max_distance=tolerance, all_matches=False)):
            hit[i] = int(j)
        return hit


def state_from_text(text, country, states):
    """A state or province named, or abbreviated, after the country in the place text."""
    if country not in states or not text:
        return None
    parts = [p.strip() for p in re.split(r"[:,;/()]", text)[1:]]
    names, codes = states[country]
    for p in parts:
        if p.lower() in names:
            return names[p.lower()]
        if p in codes:
            return codes[p]
    for p in parts:  # "northern Michigan", "Harvard Forest Massachusetts"
        for n in sorted(names, key=len, reverse=True):
            if re.search(rf"\b{re.escape(n)}\b", p.lower()):
                return names[n]
    return None


def resolve(con, raw):
    """Create table run_geo(acc, country, country_source, state, lat, lon, location_flag)."""
    keys = "country_ncbi, geo_text, country_ena, latlon_text, lat_text, lon_text"
    df = con.execute(f"select distinct {keys} from located").df().astype(object)
    df = df.where(df.notna(), None)
    admin1 = Places(f"{raw}/geo/admin1.geojson", lambda p: p["adm0_a3"] in ("USA", "CAN", "MEX"))
    admin0 = Places(f"{raw}/geo/admin0.geojson")
    iso = {"USA": "USA", "CAN": "Canada", "MEX": "Mexico"}
    states = {c: ({}, {}) for c in iso.values()}
    english = {}
    for p in admin1.props:
        names, codes = states[iso[p["adm0_a3"]]]
        if p["name"]:
            names[p["name"].lower()] = p["name"]
            if p.get("name_en"):
                english[(iso[p["adm0_a3"]], p["name_en"].lower())] = p["name"]
            if p.get("postal"):
                codes[p["postal"]] = p["name"]
    for (country, n), name in english.items():  # never over a real name: DC's English name is "Washington"
        states[country][0].setdefault(n, name)

    pairs = []
    for r in df.itertuples():
        pair = parse_pair(r.latlon_text)
        if pair is None and r.lat_text is not None and r.lon_text is not None:
            pair = parse_pair(f"{r.lat_text} {r.lon_text}")
        pairs.append(pair)
    have = [i for i, p in enumerate(pairs) if p]
    lats, lons = [pairs[i][0] for i in have], [pairs[i][1] for i in have]
    c_at = dict(zip(have, admin0.find(lats, lons, 0.5)))  # 0.5 degrees keeps near-shore samples
    s_at = dict(zip(have, admin1.find(lats, lons, 0.05)))

    rows = []
    for i, r in enumerate(df.itertuples()):
        ncbi = r.country_ncbi if r.country_ncbi not in (None, "uncalculated") else None
        text = country_from_text(r.geo_text) or country_from_text(r.country_ena)
        j = c_at.get(i, -1)
        coord = NE_NAMES.get(admin0.props[j]["ADMIN"], admin0.props[j]["ADMIN"]) if j >= 0 else None
        # A place given in words outside North America wins over coordinates.
        elsewhere = ncbi is None and text is None and bool(r.geo_text or r.country_ena)
        country, source = next(((c, s) for c, s in [(ncbi, "NCBI"), (text, "place text"),
                                (coord if coord in NORTH_AMERICA and not elsewhere else None, "coordinates")] if c),
                               (None, None))
        lat, lon = pairs[i] or (None, None)
        flag = None
        if country and lat is not None:
            if coord is None:
                flag = "coordinates at sea"
            elif coord != country and (country, coord) not in SAME:
                flag = f"coordinates fall in {coord}"
        k = s_at.get(i, -1)
        state = state_from_text(r.geo_text or r.country_ena, country, states)
        if state is None and flag is None and k >= 0 and iso[admin1.props[k]["adm0_a3"]] == country:
            state = admin1.props[k]["name"]
        rows.append((country, source, state, lat, lon, flag))
    df[["country", "country_source", "state", "lat", "lon", "location_flag"]] = pd.DataFrame(rows, index=df.index)
    con.register("geo_df", df.astype({"lat": float, "lon": float}))
    on = " and ".join(f"l.{k} is not distinct from d.{k}" for k in keys.split(", "))
    con.execute(f"""create or replace table run_geo as select l.acc, d.country, d.country_source, d.state, d.lat, d.lon,
        d.location_flag from located l join geo_df d on {on}""")
