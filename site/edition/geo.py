"""The flat map every DataMine page draws: Albers equal area for North America, and South America joined to it at the Panama border.

South America has an equal-area projection of its own, at the same scale, because North America's would flatten it. It is turned a little,
so that the Caribbean islands and the coast of Venezuela fit each other too. Places in North America are where they always were."""
import math

SCALE, X, Y = 640, 530, 430
LEFT, TOP, RIGHT, BOTTOM = 110, -75, 1300, 1510  # what the pages show of it: Alaska to the east of Brazil, and the north of Greenland to Cape Horn
# Countries and territories as specimens name them (ISO 3166), as in the catalog's region_group.
NORTH_AMERICA = set("US CA MX GL PM BM BZ GT HN SV NI CR PA CU JM HT DO PR VI VG BS TC KY AG AI AW BB BL BQ CW DM GD GP KN LC MF MQ MS SX TT VC".split())
SOUTH_AMERICA = set("AR BO BR CL CO EC FK GF GY PE PY SR UY VE".split())
AMERICAS = NORTH_AMERICA | SOUTH_AMERICA
# The same for a catalog's column region_group: the runs that the site covers. It is null for runs without a country.
COVERED = "(region_group like 'USA%' or region_group in ('Rest of North America', 'South America'))"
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
    if lon < -95 or lon > -30:
        return False
    if lat < (7.15 if lon > -83 else 2):
        return True
    return lon > -77.4 and lat < (12.6 if lon < -71 else 12.3 if lon < -69.3 else 11.95)


def xy(lon, lat, digits=None):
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
