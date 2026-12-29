"""Adds the outlines of more countries to land.json, the land behind every map, and writes the same countries by name for the map on the Places page.

    python land.py COUNTRIES

COUNTRIES is ne_50m_admin_0_countries.geojson from Natural Earth (public domain). The states and provinces of the USA and Canada, and Mexico, were
drawn from its files before; this leaves them as they are, and can be run again. The Places page has its states and provinces from leads.json, and
the countries from web/assets/countries.js.
"""
import json
import os
import sys

from geo import LEFT, TOP, RIGHT, BOTTOM, xy

LAND = os.path.join(os.path.dirname(os.path.abspath(__file__)), "land.json")
DRAWN = 64  # outlines that were there before
NAMED = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "web", "assets", "countries.js")
# Natural Earth's short names, as the catalog writes them.
NAMES = {"Antigua and Barb.": "Antigua and Barbuda", "British Virgin Is.": "British Virgin Islands", "Cayman Is.": "Cayman Islands", "Curaçao": "Curacao", "Dominican Rep.": "Dominican Republic",
         "Falkland Is.": "Falkland Islands", "St-Barthélemy": "Saint Barthelemy", "St-Martin": "Saint Martin", "St. Kitts and Nevis": "Saint Kitts and Nevis",
         "St. Vin. and Gren.": "Saint Vincent and the Grenadines", "Turks and Caicos Is.": "Turks and Caicos Islands", "U.S. Virgin Is.": "Virgin Islands",
         "Cook Is.": "Cook Islands", "Fr. Polynesia": "French Polynesia", "Fr. S. Antarctic Lands": "French Southern and Antarctic Lands", "Heard I. and McDonald Is.": "Heard Island and McDonald Islands",
         "Pitcairn Is.": "Pitcairn Islands", "S. Geo. and the Is.": "South Georgia", "Solomon Is.": "Solomon Islands", "Wallis and Futuna Is.": "Wallis and Futuna"}
SOUTH = ("Australia and New Zealand", "Melanesia", "Polynesia", "Antarctica")
SOUTH_TOO = ("Kiribati", "Nauru", "S. Geo. and the Is.", "Fr. S. Antarctic Lands", "Heard I. and McDonald Is.", "Indian Ocean Ter.")
SMALL = 3  # islands smaller than this on the map are drawn as a small square, or they would vanish


def spots(ring, digits=None):
    """The ring on the plane, without the seam that the file draws down Antarctica to the pole."""
    points = [xy(lon, lat, digits) for lon, lat, *_ in ring if lat > -84.4 or abs(lon) < 180]
    return [p for i, p in enumerate(points) if not i or p != points[i - 1]]


def outline(ring):
    points = spots(ring)
    xs, ys = zip(*points)
    if max(xs) - min(xs) < SMALL and max(ys) - min(ys) < SMALL:
        x, y = round(sum(xs) / len(xs)), round(sum(ys) / len(ys))
        return f"M{x - 1} {y - 1}L{x + 1} {y - 1}L{x + 1} {y + 1}L{x - 1} {y + 1}Z"
    return "M" + "L".join(f"{x} {y}" for x, y in points[:-1]) + "Z"


def fine(ring):
    """The outline to a tenth of a unit, for a map that zooms in on small countries."""
    points = spots(ring, 1)
    return "M" + "L".join(f"{x:g} {y:g}" for x, y in points[:-1]) + "Z"


def west_of_europe(ring):
    return all(lon < -30 for lon, *_ in ring)


def new_guinea(ring):
    """The part of Indonesia on New Guinea and beside it, so that the island is drawn whole."""
    return all(lon > 130 for lon, *_ in ring)


def overseas(ring):
    """The part of France that a ring west of Europe belongs to."""
    lat = ring[0][1]
    return "French Guiana" if lat < 10 else "Martinique" if lat < 15.2 else "Guadeloupe"


def indian_ocean(ring):
    return "Christmas Island" if ring[0][0] > 100 else "Cocos Islands"


def by_name(found):
    """{country: outline} of the same countries, with the parts of France apart."""
    named = {}
    for x in found:
        name, shape = x["properties"]["NAME"], x["geometry"]
        for part in [shape["coordinates"]] if shape["type"] == "Polygon" else shape["coordinates"]:
            if name != "France" or west_of_europe(part[0]):
                own = overseas(part[0]) if name == "France" else indian_ocean(part[0]) if name == "Indian Ocean Ter." else NAMES.get(name, name)
                named[own] = named.get(own, "") + fine(part[0])
    return dict(sorted(named.items()))


def country(shape, keep=lambda ring: True):
    kind, parts = shape["type"], shape["coordinates"]
    parts = [p for p in ([parts] if kind == "Polygon" else parts) if keep(p[0])]
    outlines = [outline(p[0]) for p in parts]
    return "".join(dict.fromkeys(outlines))


def main(countries):
    with open(countries) as f:
        found = [x for x in json.load(f)["features"] if x["properties"]["SUBREGION"] in ("Central America", "Caribbean", "South America", *SOUTH)
                 or x["properties"]["NAME"] in ("Greenland", "France", "Indonesia", *SOUTH_TOO)]
    with open(LAND) as f:
        paths = json.load(f)["paths"][:DRAWN]
    found = sorted((x for x in found if x["properties"]["NAME"] != "Mexico"), key=lambda x: x["properties"]["NAME"])
    # Of France, only French Guiana, Guadeloupe and Martinique: the file has no outlines of their own for them.
    part = {"France": [west_of_europe], "Indonesia": [new_guinea]}
    paths += [country(x["geometry"], *part.get(x["properties"]["NAME"], [])) for x in found]
    found = [x for x in found if x["properties"]["NAME"] != "Indonesia"]  # land to see, not a place to pick
    with open(LAND, "w") as f:
        json.dump({"view": [LEFT, TOP, RIGHT - LEFT, BOTTOM - TOP], "paths": paths}, f, separators=(",", ":"))
    with open(NAMED, "w") as f:
        f.write("// Made by site/edition/land.py from Natural Earth (public domain): the outlines of the countries that the Places page lists whole, on the plane of geo.py.\n"
                f"const COUNTRIES = {json.dumps(by_name(found), ensure_ascii=False, separators=(',', ':'))};\n")
    print(f"{len(found)} countries and territories added")


if __name__ == "__main__":
    main(*sys.argv[1:])
