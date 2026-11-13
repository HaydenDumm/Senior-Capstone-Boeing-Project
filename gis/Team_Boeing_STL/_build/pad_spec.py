"""Rays for the blast-pad check at every runway end (browser measures distance to first grass along each ray).
Longitudinal rays run outward along the runway axis at lateral offsets; lateral rays run sideways from the
extended centreline. Each ray stops where it re-enters existing coverage. usage: pad_spec.py SURF.gpkg OUT.json"""
import sys, json, math, hashlib, warnings
warnings.filterwarnings("ignore")
import geopandas as gpd
from shapely.geometry import LineString, Point
sys.path.insert(0, "/home/claude/src")
from surf_common import P, polys, tm_of
src, dst = sys.argv[1:3]
s = gpd.read_file(src); tm = tm_of(s[s.surface_class == "RUNWAY"]); s = s.to_crs(tm)
U = P(s.geometry.union_all())
rw = s[s.surface_class == "RUNWAY"]
ends = []
for ref, g in rw.groupby("ref"):
    G = P(g.geometry.union_all()); m = G.minimum_rotated_rectangle; c = list(m.exterior.coords)
    e = sorted([(c[j], c[j + 1]) for j in range(4)], key=lambda z: math.dist(*z))
    mids = [((a[0] + b[0]) / 2, (a[1] + b[1]) / 2) for a, b in e[:2]]
    W = math.dist(*e[0])
    for i, (lab) in enumerate(ref.split("/")):
        # end i: the mid of the short side nearer to the numeral's end is not known; use both and label by order
        pass
    for k in (0, 1):
        p, q = mids[k], mids[1 - k]
        d = math.dist(p, q); ux, uy = (p[0] - q[0]) / d, (p[1] - q[1]) / d
        ends.append(dict(ref=ref, x=p[0], y=p[1], ux=ux, uy=uy, W=W))
UB = U.boundary


def maxlen(x, y, dx, dy, cap):
    """first stretch of the ray outside existing coverage: (start, end) in metres from the ray origin"""
    ln = LineString([(x, y), (x + dx * cap, y + dy * cap)])
    out = ln.difference(U)
    segs = [g for g in getattr(out, "geoms", [out]) if not g.is_empty and g.length > 1.0]
    if not segs:
        return (0.0, 0.0)
    o = Point(x, y)
    segs.sort(key=lambda g: min(o.distance(Point(g.coords[0])), o.distance(Point(g.coords[-1]))))
    g = segs[0]; a, b = o.distance(Point(g.coords[0])), o.distance(Point(g.coords[-1]))
    return (round(min(a, b), 1), round(max(a, b), 1))


rays, meta = [], []
for ei, e in enumerate(ends):
    nx, ny = -e["uy"], e["ux"]
    for o in (-20, -10, 0, 10, 20):
        x, y = e["x"] + nx * o, e["y"] + ny * o
        rays.append((x, y, e["ux"], e["uy"], maxlen(x, y, e["ux"], e["uy"], 150))); meta.append((ei, "L", o))
    for t in range(5, 150, 10):
        x, y = e["x"] + e["ux"] * t, e["y"] + e["uy"] * t
        if U.contains(Point(x, y)):
            continue
        for sd in (1, -1):
            rays.append((x, y, nx * sd, ny * sd, maxlen(x, y, nx * sd, ny * sd, 45))); meta.append((ei, "T", t * sd))
pts = gpd.GeoSeries([Point(r[0], r[1]) for r in rays], crs=tm).to_crs(4326)
# compact: lon lat dx dy max (dx,dy in local east/north metres: tm is ~ conformal, fine at this scale)
out = [[round(p.x, 7), round(p.y, 7), round(r[2], 4), round(r[3], 4), r[4]] for p, r in zip(pts, rays)]
json.dump(dict(ends=ends, meta=meta, rays=out), open(dst, "w"))
t = json.dumps(out, separators=(",", ":"))
print(len(ends), "ends", len(out), "rays", len(t), "chars", hashlib.sha256(t.encode()).hexdigest()[:12])
