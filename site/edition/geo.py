"""The flat map every DataMine page draws: Albers equal area for North America, in a box about 1,000 wide."""
import math

SCALE, X, Y = 640, 530, 430
LEFT, TOP, RIGHT, BOTTOM = 110, 10, 880, 780  # what the pages show of it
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


def xy(lon, lat, digits=None):
    x, y = _project(lon, lat)
    x, y = X + x * SCALE, Y - y * SCALE
    if lat < 24 and lon < -154:  # Hawaii, moved beside Mexico
        a, b = _project(-157, 20.5)
        x, y = x - (X + a * SCALE) + 230, y - (Y - b * SCALE) + 640
    return round(x, digits), round(y, digits)
