"""Boundary lines for the browser edge check: every grass-island ring and every exterior stretch that borders a
shoulder / taxiway / runway (aprons excluded: they border buildings and roads), oriented so the uncovered side
is on the LEFT. usage: edge_spec.py SURF.gpkg OUT_PREFIX [simplify]"""
import sys, json, hashlib, warnings
warnings.filterwarnings("ignore")
import geopandas as gpd, shapely
from shapely.geometry import Polygon, LineString
from shapely.ops import unary_union, linemerge
sys.path.insert(0, "/home/claude/src")
from surf_common import P, polys, tm_of, enc

f, pre = sys.argv[1], sys.argv[2]
tol = float(sys.argv[3]) if len(sys.argv) > 3 else 0.5
mask_p = sys.argv[4] if len(sys.argv) > 4 else None
s = gpd.read_file(f); tm = tm_of(s[s.surface_class == "RUNWAY"]); s = s.to_crs(tm)
U = P(s.geometry.union_all())
AP = P(unary_union(list(s[s.surface_class == "APRON"].geometry)))
lines = []
for p in polys(U):
    # exterior: polygon is on the left of a CCW ring, so reverse to put the outside on the left
    ext = shapely.geometry.polygon.orient(Polygon(p.exterior), 1.0).exterior
    e = LineString(list(ext.coords)[::-1])
    keep = e.difference(AP.buffer(1.0))
    for g in getattr(keep, "geoms", [keep]):
        if g.geom_type == "LineString" and g.length >= 12:
            lines.append(("E", g))
    for r in p.interiors:
        h = Polygon(r)
        if h.area < 30:
            continue
        # hole as a CCW ring: its interior (the grass) is on the left
        lines.append(("H", LineString(shapely.geometry.polygon.orient(h, 1.0).exterior.coords)))
if mask_p:   # only the boundary stretches near the given areas (e.g. a carve)
    M = P(gpd.read_file(mask_p).to_crs(tm).union_all()).buffer(12)
    cl = []
    for k, g in lines:
        g2 = g.intersection(M)
        for h in getattr(g2, "geoms", [g2]):
            if h.geom_type == "LineString" and h.length >= 12:
                cl.append(("E", h))
    lines = cl
gs = gpd.GeoSeries([g.simplify(tol) for _, g in lines], crs=tm).to_crs(4326)
codes = [enc(list(g.coords)) for g in gs]
kinds = [k for k, _ in lines]
gpd.GeoDataFrame(dict(kind=kinds), geometry=[g for _, g in lines], crs=tm).to_file(pre + "_lines.gpkg", driver="GPKG")
json.dump(dict(lines=codes, kind=kinds), open(pre + "_spec.json", "w"))
ch, cur = [], []
for c in codes:
    if cur and sum(map(len, cur)) + len(c) > 2100:
        ch.append(cur); cur = []
    cur.append(c)
ch.append(cur)
json.dump(ch, open(pre + "_chunks.json", "w"))
print(len(codes), "lines", sum(map(len, codes)), "chars,", round(sum(g.length for _, g in lines)), "m")
for i, c in enumerate(ch):
    t = json.dumps(c, separators=(",", ":")); print(i, len(c), len(t), hashlib.sha256(t.encode()).hexdigest()[:12])
