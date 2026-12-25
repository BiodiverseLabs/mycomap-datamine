"""Adds the outlines of more countries to land.json, the land behind every map.

    python land.py COUNTRIES

COUNTRIES is ne_50m_admin_0_countries.geojson from Natural Earth (public domain). The states and provinces of the USA and Canada, and Mexico, were
drawn from its files before; this leaves them as they are, and can be run again.
"""
import json
import os
import sys

from geo import LEFT, TOP, RIGHT, BOTTOM, xy

LAND = os.path.join(os.path.dirname(os.path.abspath(__file__)), "land.json")
DRAWN = 64  # outlines that were there before
SMALL = 3  # islands smaller than this on the map are drawn as a small square, or they would vanish


def outline(ring):
    points = [xy(lon, lat) for lon, lat, *_ in ring]
    points = [p for i, p in enumerate(points) if not i or p != points[i - 1]]
    xs, ys = zip(*points)
    if max(xs) - min(xs) < SMALL and max(ys) - min(ys) < SMALL:
        x, y = round(sum(xs) / len(xs)), round(sum(ys) / len(ys))
        return f"M{x - 1} {y - 1}L{x + 1} {y - 1}L{x + 1} {y + 1}L{x - 1} {y + 1}Z"
    return "M" + "L".join(f"{x} {y}" for x, y in points[:-1]) + "Z"


def west_of_europe(ring):
    return all(lon < -30 for lon, *_ in ring)


def country(shape, keep=lambda ring: True):
    kind, parts = shape["type"], shape["coordinates"]
    parts = [p for p in ([parts] if kind == "Polygon" else parts) if keep(p[0])]
    outlines = [outline(p[0]) for p in parts]
    return "".join(dict.fromkeys(outlines))


def main(countries):
    with open(countries) as f:
        found = [x for x in json.load(f)["features"] if x["properties"]["SUBREGION"] in ("Central America", "Caribbean", "South America") or x["properties"]["NAME"] in ("Greenland", "France")]
    with open(LAND) as f:
        paths = json.load(f)["paths"][:DRAWN]
    found = sorted((x for x in found if x["properties"]["NAME"] != "Mexico"), key=lambda x: x["properties"]["NAME"])
    # Of France, only French Guiana, Guadeloupe and Martinique: the file has no outlines of their own for them.
    paths += [country(x["geometry"], *([west_of_europe] if x["properties"]["NAME"] == "France" else [])) for x in found]
    with open(LAND, "w") as f:
        json.dump({"view": [LEFT, TOP, RIGHT - LEFT, BOTTOM - TOP], "paths": paths}, f, separators=(",", ":"))
    print(f"{len(found)} countries and territories added")


if __name__ == "__main__":
    main(*sys.argv[1:])
