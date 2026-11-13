"""Last pass after finalize_surfaces.py on the buffer-built surfaces:
  1. unnamed taxiway pieces (connectors, fillets, pads) and crumbs < 300 m2 join the neighbouring taxiway they share
     the longest edge with, so each taxiway is as few polygons as possible;
  2. solid pavement from the previous imagery build that lies outside the new outline (>= 8 m wide, >= 1500 m2,
     touching the surfaces) is added back with the class it had.
usage: polish_surfaces.py ICAO IN.gpkg OLD_IMAGERY.gpkg OUT.gpkg"""
import sys, os
import pandas as pd, geopandas as gpd
from shapely.geometry import Polygon
from shapely.ops import unary_union
sys.path.insert(0, "/home/claude/src")
from surf_common import P, polys, tm_of

icao, src, oldp, dst = sys.argv[1:5]
s = gpd.read_file(src); tm = tm_of(s[s.surface_class == "RUNWAY"]); s = s.to_crs(tm).reset_index(drop=True)
old = gpd.read_file(oldp).to_crs(tm)
s["ref"] = s["ref"].fillna("").astype(str)

# 1. merge unnamed / tiny taxiway pieces into the neighbour with the longest shared edge
changed = True
while changed:
    changed = False
    tw = s[s.surface_class == "TAXIWAY"]
    for i, r in tw.iterrows():
        if r.ref and r.geometry.area >= 300:
            continue
        best, bl = None, 0.5
        for j, q in tw.iterrows():
            if j == i or (not q.ref and q.geometry.area >= r.geometry.area and r.ref == ""):
                pass
            if j == i:
                continue
            l = r.geometry.exterior.intersection(q.geometry.buffer(0.05)).length
            if l > bl and (q.ref or not r.ref and q.geometry.area > r.geometry.area):
                best, bl = j, l
        if best is not None:
            s.at[best, "geometry"] = P(unary_union([s.geometry[best], r.geometry]))
            s = s.drop(index=i).reset_index(drop=True)
            changed = True
            break

# 2. solid pavement outside the new outline
cur = P(s.geometry.union_all())
env = P(unary_union([Polygon(p.exterior) for p in polys(cur)]))
miss = P(old.geometry.union_all().difference(env))
solid = P(miss.buffer(-4, join_style="round").buffer(4, join_style="round").intersection(miss))
added = 0
for q in polys(solid):
    if q.area < 1500 or q.distance(cur) > 1:
        continue
    q = P(q.buffer(2, join_style="round").buffer(-2, join_style="round").simplify(0.5).difference(cur))
    if q.is_empty:
        continue
    cls = old[old.intersects(q)].assign(a=lambda d: d.geometry.intersection(q).area).groupby("surface_class").a.sum().idxmax()
    nb = s[(s.surface_class == cls)]
    nb = nb[nb.geometry.distance(q) < 1]
    if len(nb):
        j = nb.index[nb.geometry.apply(lambda g: g.exterior.intersection(q.buffer(0.5)).length).argmax()]
        s.at[j, "geometry"] = P(unary_union([s.geometry[j], q]))
    else:
        row = s[s.surface_class == cls].iloc[0].copy(); row["geometry"] = q; row["ref"] = ""
        s = pd.concat([s, gpd.GeoDataFrame([row], crs=tm)], ignore_index=True)
    added += q.area
# 3. heal cracks / small holes (< 50 m2 or < 1 m wide) into the neighbour with the longest shared edge,
#    then simplify all polygons together (shared edges stay shared) to cut vertex count
import shapely
s = s.reset_index(drop=True)
s["geometry"] = [P(g) for g in shapely.coverage_simplify(s.geometry.values, 0.3, simplify_boundary=True)]
cur = P(s.geometry.union_all())
holes = [Polygon(r) for p in polys(cur) for r in p.interiors]
cracks = [h for h in holes if h.area < 50 or 2 * h.area / h.length < 1.0]
cl = P(cur.buffer(0.5, join_style="mitre").buffer(-0.5, join_style="mitre")).difference(cur)
cracks += [q for q in polys(P(cl)) if q.area >= 0.01 and not any(q.within(h.buffer(0.01)) for h in cracks)]
tree_g = list(s.geometry)
for h in cracks:
    best, bl = None, 0
    for j, g in enumerate(tree_g):
        if s.surface_class[j] == "RUNWAY" or g.distance(h) > 0.05:
            continue
        l = h.boundary.intersection(g.buffer(0.05)).length
        if l > bl:
            best, bl = j, l
    if best is not None:
        tree_g[best] = P(unary_union([tree_g[best], h.buffer(0.02, join_style="mitre")]))
# precedence clean-up after the small growths: earlier class wins
s["geometry"] = tree_g
rank = s.surface_class.map({"RUNWAY": 0, "STOPWAY": 1, "TAXIWAY": 2, "APRON": 3, "RUNWAY_SHOULDER": 4, "TAXIWAY_SHOULDER": 5})
taken = Polygon(); new_g = [None] * len(s)
for j in rank.sort_values(kind="stable").index:
    g = P(s.geometry[j].difference(taken)); new_g[j] = g; taken = P(taken.union(g))
s["geometry"] = new_g
s = s[~s.geometry.is_empty].reset_index(drop=True)
rows = []
for _, r in s.iterrows():
    for q in polys(P(r.geometry)):
        if q.area >= 1:
            d = r.to_dict(); d["geometry"] = q; rows.append(d)
s = gpd.GeoDataFrame(rows, geometry="geometry", crs=tm)
order = {"RUNWAY": 0, "STOPWAY": 1, "TAXIWAY": 2, "APRON": 3, "RUNWAY_SHOULDER": 4, "TAXIWAY_SHOULDER": 5}
s = s.sort_values(["surface_class", "ref"], key=lambda c: c.map(order) if c.name == "surface_class" else c).reset_index(drop=True)
if os.path.exists(dst):
    os.remove(dst)
s.to_crs(4326).to_file(dst, layer=f"{icao}_Surfaces", driver="GPKG", geometry_type="Polygon")
print(icao, "features", len(s), s.surface_class.value_counts().to_dict(), "| solid pavement added back", round(added), "m2")
