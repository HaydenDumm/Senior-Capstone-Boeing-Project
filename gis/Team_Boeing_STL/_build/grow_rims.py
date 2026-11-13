"""Variable-offset fill of the rings (holes) in <ICAO>_Surfaces, from the browser rim check (RIMCHK).
import warnings; warnings.filterwarnings("ignore")
Each ring edge is cut into ~12 m sections; the browser walks inward from each section over the Esri imagery and
reports how far the pavement goes before the first grass / non-paved ground. Here every section is offset inward by
its own distance, the sections are smoothed together (4 m closing, 1 m opening) and clipped to the ring, so the
surface edge follows the grass line. A ring whose leftover grass is < 50 m2 or < 1 m wide is filled completely.
Each grown piece joins the neighbouring surface it shares the longest edge with.
usage: grow_rims.py ICAO IN.gpkg RINGS.json RESULTS.json OUT.gpkg"""
import sys, os, json, math, warnings
warnings.filterwarnings("ignore")
import numpy as np, pandas as pd, geopandas as gpd
from shapely.geometry import Polygon, Point, LineString
from shapely.ops import unary_union
sys.path.insert(0, "/home/claude/src"); sys.path.insert(0, "/home/claude/cons")
from surf_common import P, polys, tm_of
from rim_common import dec, local, sections, ALPH

icao, src, rings_p, res_p, dst = sys.argv[1:6]
s = gpd.read_file(src); tm = tm_of(s[s.surface_class == "RUNWAY"]); s = s.to_crs(tm).reset_index(drop=True)
spec = json.load(open(rings_p)); res = json.load(open(res_p))
U = P(s.geometry.union_all())
holes = [Polygon(r) for p in polys(U) for r in p.interiors]
holes = [h for h in holes if h.area >= 1]
assert len(holes) == len(spec["holes"]) == len(res), (len(holes), len(spec["holes"]), len(res))
assert all(abs(a - round(h.area)) <= 1 for a, h in zip(spec["area"], holes)), "ring list changed"


def strips_for(code, vals):
    ring = dec(code)
    xy, (lon0, lat0, k) = local(ring)
    secs, cum = sections(xy)
    poly = Polygon(xy)
    Ptot = cum[-1]

    def at(t):
        t = t % Ptot
        i = 1
        while i < len(cum) - 1 and cum[i] < t:
            i += 1
        f = (t - cum[i - 1]) / ((cum[i] - cum[i - 1]) or 1)
        return (xy[i - 1][0] + f * (xy[i][0] - xy[i - 1][0]), xy[i - 1][1] + f * (xy[i][1] - xy[i - 1][1]))

    def normal(t):
        p, a, b = at(t), at(t - 1), at(t + 1)
        dx, dy = b[0] - a[0], b[1] - a[1]; n = math.hypot(dx, dy) or 1
        nx, ny = -dy / n, dx / n
        if not poly.contains(Point(p[0] + nx * 0.7, p[1] + ny * 0.7)):
            nx, ny = -nx, -ny
        return p, nx, ny

    out = []
    for (s0, s1), ch in zip(secs, vals):
        v = ALPH.index(ch)
        w = 200.0 if v == 63 else v / 2
        if w < 0.5:
            continue
        ts = list(np.arange(s0, s1, 1.0)) + [s1]
        base, off = [], []
        for t in ts:
            p, nx, ny = normal(t)
            ww = w
            if v == 63:
                # paved all the way across: offset exactly to where this ray leaves the ring, never further
                ray = LineString([(p[0] + nx * 0.3, p[1] + ny * 0.3), (p[0] + nx * 400, p[1] + ny * 400)])
                hit = ray.intersection(poly.exterior)
                ds = [Point(p).distance(q) for q in getattr(hit, "geoms", [hit])] if not hit.is_empty else []
                ww = min(min(ds) if ds else 0.0, 31.5)   # the browser only confirmed crossings shorter than its 31.5 m ray
            base.append(p); off.append((p[0] + nx * ww, p[1] + ny * ww))
        g = Polygon(base + off[::-1]).buffer(0)
        # widen each strip half a section along the edge so neighbours overlap (the closing smooths the steps)
        out.append(P(g.buffer(1.0)))
    if not out:
        return None
    g = unary_union(out)
    to_ll = lambda geom: shapely_transform(geom, lambda x, y: (x / k + lon0, y / 110540 + lat0))
    return to_ll(g)


from shapely.ops import transform as _tr
def shapely_transform(g, f):
    return _tr(lambda x, y, z=None: f(np.asarray(x), np.asarray(y)), g)


grow, stats = [], dict(rings=len(holes), touched=0, full=0, kept_grass_m2=0.0, grown_m2=0.0)
for h, code, vals in zip(holes, spec["holes"], res):
    g_ll = strips_for(code, vals)
    if g_ll is None:
        stats["kept_grass_m2"] += h.area
        continue
    g = gpd.GeoSeries([g_ll], crs=4326).to_crs(tm).iloc[0]
    g = P(g.intersection(h))
    g = P(g.buffer(4, join_style="round").buffer(-4, join_style="round").intersection(h))
    edge_zone = P(h.difference(h.buffer(-0.6)).intersection(g.buffer(1.5)))
    g = P(unary_union([g, edge_zone]))
    g = P(g.buffer(-1, join_style="round").buffer(1, join_style="round").intersection(h))
    left = P(h.difference(g))
    keep = [q for q in polys(left) if q.area >= 50 and not q.buffer(-0.5).is_empty]
    if not keep:
        g = h; stats["full"] += 1
    else:
        g = P(h.difference(unary_union(keep)))
    if g.is_empty or g.area < 1:
        stats["kept_grass_m2"] += h.area
        continue
    stats["touched"] += 1; stats["grown_m2"] += g.area; stats["kept_grass_m2"] += h.area - g.area
    grow.append(g)

geoms = list(s.geometry)
for g in grow:
    for q in polys(g):
        best, bl = None, 0
        for j in s.index[s.geometry.distance(q) < 0.1]:
            if s.surface_class[j] == "RUNWAY":
                continue
            l = q.boundary.intersection(geoms[j].buffer(0.1)).length
            if l > bl:
                best, bl = j, l
        if best is None:
            best = int(s.index[s.geometry.distance(q).argmin()])
        geoms[best] = P(unary_union([geoms[best], q]))
s["geometry"] = geoms
rows = []
for _, r in s.iterrows():
    for q in polys(P(r.geometry)):
        if q.area >= 1:
            d = r.to_dict(); d["geometry"] = q; rows.append(d)
s = gpd.GeoDataFrame(rows, geometry="geometry", crs=tm)
if os.path.exists(dst):
    os.remove(dst)
s.to_crs(4326).to_file(dst, layer=f"{icao}_Surfaces", driver="GPKG", geometry_type="Polygon")
print({k: (round(v) if isinstance(v, float) else v) for k, v in stats.items()}, "| features", len(s))
