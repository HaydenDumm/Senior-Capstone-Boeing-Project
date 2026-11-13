"""Measure pavement half-width and shoulder width per taxiway centreline from the imagery-traced surfaces.
Rays every 8 m, perpendicular, from the centreline; first exit from TAXIWAY (pavement) and from
TAXIWAY+TAXIWAY_SHOULDER (shoulder extent). Samples near ends / junctions / runway / apron are skipped.
usage: measure_twy.py SURFACES.gpkg MARKING_LINES.gpkg OUT.csv"""
import sys, math
import numpy as np, pandas as pd, geopandas as gpd, shapely
from shapely.geometry import LineString, Point
from shapely.ops import unary_union
sys.path.insert(0, "/home/claude/src")
from surf_common import P, tm_of

s = gpd.read_file(sys.argv[1]); ml = gpd.read_file(sys.argv[2])
tm = tm_of(s[s.surface_class == "RUNWAY"]); s = s.to_crs(tm); ml = ml.to_crs(tm)
U = lambda *c: P(unary_union(list(s[s.surface_class.isin(c)].geometry)))
twy, sh, other = U("TAXIWAY"), U("TAXIWAY", "TAXIWAY_SHOULDER"), U("RUNWAY", "APRON", "RUNWAY_SHOULDER", "STOPWAY")
cl = ml[ml.mark_type.isin(["TWY_CENTERLINE", "TAXILANE_CENTERLINE"])].reset_index(drop=True)
allcl = unary_union(list(cl.geometry))
oth_b = other.buffer(3)
twy_b, sh_b = twy.boundary, sh.boundary


def exit_dist(o, d, poly_b, R=45):
    ray = LineString([o, (o[0] + d[0] * R, o[1] + d[1] * R)])
    x = ray.intersection(poly_b)
    if x.is_empty:
        return None
    pts = [g for g in getattr(x, "geoms", [x])]
    return min(Point(o).distance(g) for g in pts)


rows = []
# junction nodes: endpoints shared by >= 3 lines, or an endpoint landing on another line's interior
from collections import Counter
ends = Counter()
for g in cl.geometry:
    for c in (g.coords[0], g.coords[-1]):
        ends[(round(c[0], 1), round(c[1], 1))] += 1
J = [Point(k) for k, v in ends.items() if v >= 3]
for i, g in enumerate(cl.geometry):
    for c in (g.coords[0], g.coords[-1]):
        pt = Point(c)
        if any(j != i and h.distance(pt) < 0.5 and min(Point(h.coords[0]).distance(pt), Point(h.coords[-1]).distance(pt)) > 0.5
               for j, h in enumerate(cl.geometry)):
            J.append(pt)
others_all = unary_union(J).buffer(45)
for i, r in cl.iterrows():
    g = r.geometry; L = g.length
    others = others_all
    hw, sw = [], []
    for t in np.arange(2, L - 2, 6):
        p = g.interpolate(t)
        if others.contains(p) or oth_b.contains(p):
            continue
        a, b = g.interpolate(max(t - 3, 0)), g.interpolate(min(t + 3, L))
        dx, dy = b.x - a.x, b.y - a.y; n = math.hypot(dx, dy)
        if n == 0:
            continue
        nx, ny = -dy / n, dx / n
        for sg in (1, -1):
            d = (nx * sg, ny * sg)
            if Point(p.x + d[0] * 30, p.y + d[1] * 30).within(oth_b):
                continue
            e1 = exit_dist((p.x, p.y), d, twy_b); e2 = exit_dist((p.x, p.y), d, sh_b)
            if e1 is not None and 3 < e1 < 30:
                hw.append(e1)
                if e2 is not None and e2 >= e1 - 0.2:
                    sw.append(e2 - e1)
    rows.append(dict(idx=i, mark_type=r.mark_type, ref=r.feature_ref, length=round(L), n=len(hw),
                     half_med=round(float(np.median(hw)), 2) if hw else None,
                     half_p25=round(float(np.percentile(hw, 25)), 2) if hw else None,
                     sh_med=round(float(np.median(sw)), 2) if sw else None))
d = pd.DataFrame(rows); d.to_csv(sys.argv[3], index=False)
print(d.n.describe()); print((d.half_med * 2 / 0.3048).round(-1).value_counts().sort_index())
print(d.sh_med.describe())
