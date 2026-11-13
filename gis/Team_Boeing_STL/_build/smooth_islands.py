"""Final light smoothing of every grass-island outline (Gaussian, SIG m) - removes small kinks left by the offset
passes; runway and the buffered taxiway pavement never move. usage: smooth_islands.py IN.gpkg BASE_TAXIWAY.gpkg OUT.gpkg SIG"""
import os, sys, os, warnings
warnings.filterwarnings("ignore")
import numpy as np, geopandas as gpd
from shapely.geometry import Polygon, LineString
from shapely.ops import unary_union
sys.path.insert(0, "/home/claude/src")
from surf_common import P, polys, tm_of
src, base_p, dst, SIG = sys.argv[1], sys.argv[2], sys.argv[3], float(sys.argv[4])
s = gpd.read_file(src); tm = tm_of(s[s.surface_class == "RUNWAY"]); s = s.to_crs(tm).reset_index(drop=True)
b = gpd.read_file(base_p).to_crs(tm)
HARD = P(unary_union(list(s[s.surface_class.isin(["RUNWAY", "STOPWAY"])].geometry) + list(b[b.surface_class == "TAXIWAY"].geometry)))
def gsmooth(poly, sig):
    ring = LineString(poly.exterior.coords); L = ring.length; n = int(L)
    sig = min(sig, max(1.0, (n - 2) / 6.0))
    if n < 12: return poly
    pts = np.array([ring.interpolate(L * i / n).coords[0] for i in range(n)])
    r = int(3 * sig); x = np.arange(-r, r + 1); w = np.exp(-x ** 2 / (2 * sig ** 2)); w /= w.sum()
    sm = np.column_stack([np.convolve(np.r_[pts[-r:, j], pts[:, j], pts[:r, j]], w, mode="valid") for j in (0, 1)])
    ps = polys(P(Polygon(sm).buffer(0)))
    return max(ps, key=lambda z: z.area) if ps else poly
U = P(s.geometry.union_all())
holes = [Polygon(r) for p in polys(U) for r in p.interiors if Polygon(r).area >= 50]
new, gain = [], []
for h in holes:
    hs = P(gsmooth(h, SIG).difference(HARD))
    hs = max(polys(hs), key=lambda z: z.area) if polys(hs) else h
    new.append(hs); gain += [q for q in polys(P(h.difference(hs))) if q.area > 0.05]
NH = P(unary_union(new))
geoms = list(s.geometry)
for q in gain:
    best, bl = None, 0
    for j in s.index[s.geometry.distance(q) < 0.1]:
        if s.surface_class[j] in ("RUNWAY", "STOPWAY"): continue
        l = q.boundary.intersection(geoms[j].buffer(0.1)).length
        if l > bl: best, bl = j, l
    if best is not None: geoms[best] = P(unary_union([geoms[best], q]))
geoms = [P(g.difference(NH)) if c not in ("RUNWAY", "STOPWAY") else g for g, c in zip(geoms, s.surface_class)]
s["geometry"] = geoms
rows = []
for _, r in s.iterrows():
    for q in polys(P(r.geometry)):
        if q.area >= 1: d = r.to_dict(); d["geometry"] = q; rows.append(d)
s = gpd.GeoDataFrame(rows, geometry="geometry", crs=tm)
if os.path.exists(dst): os.remove(dst)
s.to_crs(4326).to_file(dst, layer=os.environ.get("ICAO", "KSTL") + "_Surfaces", driver="GPKG", geometry_type="Polygon")
print("islands smoothed", len(holes), "| features", len(s))
