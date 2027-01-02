"""The flat map every DataMine page draws: Albers equal area for North America, and South America joined to it at the Panama border.

South America has an equal-area projection of its own, at the same scale, because North America's would flatten it. It is turned a little,
so that the Caribbean islands and the coast of Venezuela fit each other too. Places in North America are where they always were.

Oceania and Antarctica are drawn at the same scale in the empty sea to the west and south of South America, each with an equal-area projection of
its own (Lambert's, around a middle point). They are not where they would be on a globe, nor is the distance between the parts true."""
import math

SCALE, X, Y = 640, 530, 430
LEFT, TOP, RIGHT, BOTTOM = -380, -75, 1300, 1940  # what the pages show of it: Western Australia to the east of Brazil, and the north of Greenland to the sea around Antarctica
# Countries and territories as specimens name them (ISO 3166), as in the catalog's region_group.
NORTH_AMERICA = set("US CA MX GL PM BM BZ GT HN SV NI CR PA CU JM HT DO PR VI VG BS TC KY AG AI AW BB BL BQ CW DM GD GP KN LC MF MQ MS SX TT VC".split())
SOUTH_AMERICA = set("AR BO BR CL CO EC FK GF GY PE PY SR UY VE".split())
# Australia, New Zealand and the Pacific islands south of the equator. Kiribati and Nauru lie on both sides of it or beside it.
OCEANIA = set("AU NZ PG SB VU NC FJ TV WF WS AS TO NU TK CK PF PN KI NR NF CX CC".split())
ANTARCTICA = set("AQ GS TF HM BV".split())
COUNTRIES = NORTH_AMERICA | SOUTH_AMERICA | OCEANIA | ANTARCTICA  # the ones whose specimens are on the maps
# Places that the catalog counts to Oceania and that the site doesn't cover, being north of the equator.
# The region_group of samples from people in countries that the site doesn't cover yet, or with no known place. They are searched and counted like all others,
# but they are on no map. When their region is covered, give them its region_group and add nothing twice.
HUMAN_ELSEWHERE = "Human studies elsewhere"
NOT_COVERED = ("Guam", "Marshall Islands", "Micronesia", "Northern Mariana Islands", "Palau", "Palmyra Atoll", "United States Minor Outlying Islands")


def covered(table=""):
    """The same for a catalog's columns region_group and country: the runs that the site covers. It is null for runs without a country."""
    region, country = (f"{table}.{c}" if table else c for c in ("region_group", "country"))
    return (f"({region} like 'USA%' or {region} in ('Rest of North America', 'South America', 'Antarctica', '{HUMAN_ELSEWHERE}')"
            f" or {region} = 'Oceania' and {country} not in {NOT_COVERED})")


COVERED = covered()
P1, P2, P0, L0 = (math.radians(v) for v in (20, 60, 45, -98))
N = (math.sin(P1) + math.sin(P2)) / 2
C = math.cos(P1) ** 2 + 2 * N * math.sin(P1)


def _rho(lat):
    return math.sqrt(max(C - 2 * N * math.sin(lat), 0)) / N


def _project(lon, lat):
    d = math.radians(lon) - L0
    d += 2 * math.pi if d < -math.pi else -2 * math.pi if d > math.pi else 0
    r = _rho(math.radians(lat))
    return r * math.sin(N * d), _rho(P0) - r * math.cos(N * d)


S1, S2, S0 = (math.radians(v) for v in (-5, -42, -60))  # South America's two standard parallels and its middle meridian
SN = (math.sin(S1) + math.sin(S2)) / 2
SC = math.cos(S1) ** 2 + 2 * SN * math.sin(S1)
TURN = math.radians(9)
JOIN = (-77.3, 7.9)  # where Panama meets Colombia


def _project_south(lon, lat):
    d = math.radians(lon) - S0
    r = math.sqrt(SC - 2 * SN * math.sin(math.radians(lat))) / SN
    return r * math.sin(SN * d), -r * math.cos(SN * d)


def _in_south(lon, lat):
    """Whether a spot is drawn with South America. Trinidad and Tobago is, and Aruba, Curaçao, Bonaire, Grenada and Cocos Island are not."""
    if lon < -95 or lon > -30 or lat <= -60:
        return False
    if lat < (7.15 if lon > -83 else 2):
        return True
    return lon > -77.4 and lat < (12.6 if lon < -71 else 12.3 if lon < -69.3 else 11.95)


def _around(lon0, lat0, lon, lat):
    """Lambert's azimuthal equal-area projection around a point."""
    d, p, p0 = math.radians(lon - lon0), math.radians(lat), math.radians(lat0)
    k = math.sqrt(2 / max(1 + math.sin(p0) * math.sin(p) + math.cos(p0) * math.cos(p) * math.cos(d), 1e-9))
    return k * math.cos(p) * math.sin(d), k * (math.cos(p0) * math.sin(p) - math.sin(p0) * math.cos(p) * math.cos(d))


OCEANIA_AT = (150, -25, 40, 1050)  # the middle of its projection, and where that is on the plane
SOUTH_POLE_AT = (0, -90, 450, 1600)


def _inset(lon, lat):
    """The part of the plane a spot belongs to if it is in Oceania or the Antarctic, South Georgia not included: it is beside the Falkland Islands."""
    if lat <= -60 or lat < -40 and -30 <= lon < 100:
        return SOUTH_POLE_AT
    if lat < 15 and (lon >= 90 or lon < -116):
        return OCEANIA_AT


def xy(lon, lat, digits=None):
    if inset := _inset(lon, lat):
        x, y = _around(*inset[:2], lon, lat)
        x, y = inset[2] + x * SCALE, inset[3] - y * SCALE
        if inset is OCEANIA_AT and 90 <= lon < 110:  # Christmas Island and the Cocos Islands, moved closer to Australia
            x += 150
        return round(x, digits), round(y, digits)
    if _in_south(lon, lat):
        (x, y), (a, b), (u, v) = _project(*JOIN), _project_south(*JOIN), _project_south(lon, lat)
        u, v = u - a, v - b
        x, y = x + u * math.cos(TURN) - v * math.sin(TURN), y + u * math.sin(TURN) + v * math.cos(TURN)
        return round(X + x * SCALE, digits), round(Y - y * SCALE, digits)
    x, y = _project(lon, lat)
    x, y = X + x * SCALE, Y - y * SCALE
    if lat < 24 and lon < -154:  # Hawaii, moved beside Mexico
        a, b = _project(-157, 20.5)
        x, y = x - (X + a * SCALE) + 230, y - (Y - b * SCALE) + 640
    return round(x, digits), round(y, digits)
