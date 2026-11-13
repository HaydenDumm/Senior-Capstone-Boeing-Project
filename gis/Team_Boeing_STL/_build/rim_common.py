"""Shared ring geometry for the browser rim check (must match RIMCHK in the browser exactly).
Rings are polyline-encoded (1e-6, lat/lon); local metres: x = (lon-lon0)*cos(lat0)*111320, y = (lat-lat0)*110540,
lon0/lat0 = mean of the decoded ring vertices. Each ring is cut into n = max(1, round(perimeter / SEC)) equal
sections; rays at 25/50/75 % of each section. Result per section: half-metres of pavement inward from the edge
(alphabet index), 63 = reached the other side / >= 31.5 m."""
import math
SEC = 12.0
ALPH = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_"


def dec(s):
    out, i, lat, lon = [], 0, 0, 0
    while i < len(s):
        vals = []
        for _ in range(2):
            r, sh = 0, 0
            while True:
                b = ord(s[i]) - 63; i += 1
                r |= (b & 0x1f) << sh; sh += 5
                if b < 0x20:
                    break
            vals.append(~(r >> 1) if r & 1 else r >> 1)
        lat += vals[0]; lon += vals[1]
        out.append((lon / 1e6, lat / 1e6))
    return out


def local(ring):
    lon0 = sum(p[0] for p in ring) / len(ring); lat0 = sum(p[1] for p in ring) / len(ring)
    k = math.cos(math.radians(lat0)) * 111320
    return [((lo - lon0) * k, (la - lat0) * 110540) for lo, la in ring], (lon0, lat0, k)


def sections(xy, sec=None):
    """list of (start, end) arc-lengths"""
    cum = [0.0]
    for (x0, y0), (x1, y1) in zip(xy, xy[1:]):
        cum.append(cum[-1] + math.hypot(x1 - x0, y1 - y0))
    P = cum[-1]
    n = max(1, round(P / (sec or SEC)))
    return [(P * k / n, P * (k + 1) / n) for k in range(n)], cum
