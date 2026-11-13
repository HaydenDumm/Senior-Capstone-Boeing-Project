"""Close the gaps check_coverage.py calls slivers (small holes and enclosed cracks) by giving each one to the
neighbouring non-runway surface with the longest shared edge. usage: heal_slivers.py ICAO IN.gpkg OUT.gpkg"""
import sys, os
import geopandas as gpd
from shapely.geometry import Polygon
from shapely.ops import unary_union
sys.path.insert(0, "/home/claude/src")
from surf_common import P, polys, tm_of

icao, src, dst = sys.argv[1:4]
s = gpd.read_file(src); tm = tm_of(s[s.surface_class == "RUNWAY"]); s = s.to_crs(tm).reset_index(drop=True)
rank = {"RUNWAY": 0, "STOPWAY": 1, "TAXIWAY": 2, "APRON": 3, "RUNWAY_SHOULDER": 4, "TAXIWAY_SHOULDER": 5}
for it in range(4):
    allu = P(s.geometry.union_all())
    holes = [Polygon(r) for p in polys(allu) for r in p.interiors]
    gaps = [h for h in holes if (h.area < 50 or h.buffer(-0.5).is_empty) and h.area >= 0.01]
    # closing by 0.5 m, done in 250 m tiles (one buffer of the whole airport is very slow)
    x0, y0, x1, y1 = allu.bounds; parts = []
    import numpy as np
    from shapely.geometry import box
    shapely_prep = allu
    for tx in np.arange(x0, x1, 250.0):
        for ty in np.arange(y0, y1, 250.0):
            b = box(tx, ty, tx + 250, ty + 250); sub = P(allu.intersection(b.buffer(3)))
            if sub.is_empty:
                continue
            parts.append(P(sub.buffer(0.5, join_style=1).buffer(-0.5, join_style=1).intersection(b)))
    crack = P(P(unary_union(parts)).difference(allu))
    gaps += [c for c in polys(crack) if c.area > 0.05 and c.boundary.intersection(allu.buffer(0.05)).length >= 0.6 * c.length]
    if not gaps:
        break
    g = list(s.geometry)
    import shapely
    tree = shapely.STRtree(g); bufs = {}
    give = {}
    for h in gaps:
        best, bl = None, 0
        for j in tree.query(h, predicate="dwithin", distance=0.05):
            if s.surface_class[j] == "RUNWAY":
                continue
            if j not in bufs:
                bufs[j] = g[j].boundary.buffer(0.05)
            l = h.boundary.intersection(bufs[j]).length
            if l > bl:
                best, bl = j, l
        if best is not None:
            give.setdefault(best, []).append(h.buffer(0.01, join_style="mitre"))
    for j, hs in give.items():                    # one union per receiving surface
        g[j] = P(unary_union([g[j]] + hs))
    taken = Polygon()
    for j in s.surface_class.map(rank).sort_values(kind="stable").index:
        g[j] = P(g[j].difference(taken)); taken = P(taken.union(g[j]))
    s["geometry"] = g
    print("pass", it + 1, "gaps", len(gaps), round(sum(h.area for h in gaps), 1), "m2")
rows = []
for _, r in s.iterrows():
    for q in polys(P(r.geometry)):
        if q.area >= 1:
            d = r.to_dict(); d["geometry"] = q; rows.append(d)
s = gpd.GeoDataFrame(rows, geometry="geometry", crs=tm)
if os.path.exists(dst):
    os.remove(dst)
s.to_crs(4326).to_file(dst, layer=f"{icao}_Surfaces", driver="GPKG", geometry_type="Polygon")
print("features", len(s))
