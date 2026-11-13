"""Give back pavement the previous imagery-traced build had and the buffer rebuild lost (wide ramps the 30 m
offset check cannot reach): pieces of (previous - current) >= 60 m2 that the browser sampled as < 30 % grass join the
neighbouring surface they share the longest edge with (runways excluded), else stay as their previous class.
usage: addback.py ICAO CUR.gpkg PIECES.gpkg GREEN.json PREV.gpkg OUT.gpkg"""
import sys, os, json, warnings
warnings.filterwarnings("ignore")
import geopandas as gpd
from shapely.ops import unary_union
sys.path.insert(0, "/home/claude/src")
from surf_common import P, polys, tm_of
icao, cur_p, pcs_p, g_p, prev_p, dst = sys.argv[1:7]
s = gpd.read_file(cur_p); tm = tm_of(s[s.surface_class == "RUNWAY"]); s = s.to_crs(tm).reset_index(drop=True)
pcs = gpd.read_file(pcs_p).to_crs(tm); gr = json.load(open(g_p)); prev = gpd.read_file(prev_p).to_crs(tm)
U = P(s.geometry.union_all())
geoms = list(s.geometry); new = []; tot = 0
for q, (n, f) in zip(pcs.geometry, gr):
    if n == -1 or f >= 0.3:
        continue
    q = P(P(q.buffer(0.05)).difference(U))
    for z in polys(q):
        if z.area < 20:
            continue
        tot += z.area
        best, bl = None, 0
        for j in s.index[s.geometry.distance(z) < 0.3]:
            if s.surface_class[j] in ("RUNWAY", "STOPWAY"):
                continue
            l = z.boundary.intersection(geoms[j].buffer(0.3)).length
            if l > bl:
                best, bl = j, l
        if best is not None:
            geoms[best] = P(unary_union([geoms[best], z.buffer(0.02)]))
        else:
            k = prev[prev.intersects(z)]
            cls = k.iloc[k.intersection(z).area.argmax()].to_dict() if len(k) else dict(surface_class="APRON")
            cls["geometry"] = z; new.append(cls)
s["geometry"] = geoms
rank = s.surface_class.map({"RUNWAY": 0, "STOPWAY": 1, "TAXIWAY": 2, "APRON": 3, "RUNWAY_SHOULDER": 4, "TAXIWAY_SHOULDER": 5})
taken = P(unary_union([]) if False else s.geometry.iloc[0].buffer(0).difference(s.geometry.iloc[0].buffer(0)))
out = [None] * len(s)
for j in rank.sort_values(kind="stable").index:
    out[j] = P(P(s.geometry[j]).difference(taken)); taken = P(taken.union(out[j]))
s["geometry"] = out
if new:
    s = gpd.GeoDataFrame(list(s.to_dict("records")) + [{k: v for k, v in d.items() if k in s.columns or k == "geometry"} for d in new], geometry="geometry", crs=tm)
rows = []
for _, r in s.iterrows():
    for q in polys(P(r.geometry)):
        if q.area >= 1:
            d = r.to_dict(); d["geometry"] = q; rows.append(d)
o = gpd.GeoDataFrame(rows, geometry="geometry", crs=tm)
if os.path.exists(dst):
    os.remove(dst)
o.to_crs(4326).to_file(dst, layer=f"{icao}_Surfaces", driver="GPKG", geometry_type="Polygon")
print(f"added back {tot:.0f} m2 ({len(new)} stand-alone pieces) | features {len(o)}")
