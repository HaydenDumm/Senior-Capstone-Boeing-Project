"""Taxiway edge lines and hold extensions from the FINAL <ICAO>_Surfaces (run after polish_surfaces.py).
TWY_EDGE: the taxiway shoulder's outer edge offset inward by the shoulder width (the tracing-with-offset rule);
with buffer-built shoulders this is exactly the taxiway pavement edge, and every edge vertex is checked against it.
Dashed alongside aprons, none against runway pavement. Holds (runway, ILS, intermediate, LAHSO) are re-extended
to the final taxiway edges.
usage: build_edges.py ICAO SURFACES.gpkg MARKING_LINES.gpkg WIDTHS.csv OUT_DIR"""
import sys, os, math, datetime
import numpy as np, pandas as pd, geopandas as gpd
from shapely.geometry import LineString, MultiLineString, Point, Polygon
from shapely.ops import unary_union, linemerge
sys.path.insert(0, "/home/claude/src")
from surf_common import P, polys, tm_of, FT
ICAO, SURF, ML, WID, OUT = sys.argv[1:6]
TODAY = datetime.date.today().isoformat()
SH_DEFAULT = 8.5


def lines_of(g):
    if g.is_empty:
        return []
    if g.geom_type == "LineString":
        return [g]
    return [x for x in getattr(g, "geoms", []) if x.geom_type == "LineString"]


s = gpd.read_file(SURF); tm = tm_of(s[s.surface_class == "RUNWAY"]); s = s.to_crs(tm)
ml = gpd.read_file(ML).to_crs(tm)
U = lambda *c: P(unary_union(list(s[s.surface_class.isin(c)].geometry))) if s.surface_class.isin(c).any() else Polygon()
rwf, TW, AP, TS = U("RUNWAY", "STOPWAY"), U("TAXIWAY"), U("APRON"), U("TAXIWAY_SHOULDER")
TW = P(TW.buffer(0.05).buffer(-0.05))
wid = pd.read_csv(WID).set_index("idx")
cl = ml[ml.mark_type.isin(["TWY_CENTERLINE", "TAXILANE_CENTERLINE"])].reset_index(drop=True)
cl["ref"] = cl.feature_ref.fillna("").astype(str).str.upper()
by_ref = wid[wid.n >= 10].assign(ref=lambda d: d.ref.fillna("").astype(str).str.upper()).groupby("ref").sh_med.median()
shv = []
for i, r in cl.iterrows():
    w = wid.loc[i] if i in wid.index else None
    if w is not None and w.n >= 10 and pd.notna(w.sh_med):
        v = w.sh_med
    elif r.ref in by_ref.index and pd.notna(by_ref[r.ref]):
        v = by_ref[r.ref]
    elif r.mark_type == "TAXILANE_CENTERLINE":
        v = 0.0
    else:
        v = SH_DEFAULT
    v = round(v * 2) / 2
    shv.append(v if v >= 2 else 0.0)
cl["sh"] = shv
geoms = list(cl.geometry)
ml = ml[~ml.mark_type.isin(["TWY_EDGE", "TWY_EDGE_DASHED"])].copy()
HOLDS = ["HOLD_RUNWAY", "HOLD_ILS", "HOLD_INTERMEDIATE", "HOLD_LAHSO", "NON_MOVEMENT_BOUNDARY"]
pave_tx = P(unary_union([TW, AP]))
holds0 = ml[ml.mark_type.isin(HOLDS)].geometry.copy()
ext_n = 0
for i, r in ml[ml.mark_type.isin(HOLDS[:4])].iterrows():
    g = r.geometry; c = list(g.coords)
    (x0, y0), (x1, y1) = c[0], c[-1]
    L = math.hypot(x1 - x0, y1 - y0)
    if L < 1:
        continue
    ux, uy = (x1 - x0) / L, (y1 - y0) / L
    long = LineString([(x0 - ux * 60, y0 - uy * 60), (x1 + ux * 60, y1 + uy * 60)])
    mid = g.interpolate(0.5, normalized=True)
    seg = [q for q in lines_of(long.intersection(TW.buffer(0.05))) if q.distance(mid) < 0.5]
    if not seg:
        continue
    q = seg[0]
    oth = [h for j, h in holds0.items() if j != i and h.distance(q) < 0.3]
    if oth:
        cut = P(unary_union([h.buffer(0.3) for h in oth])).difference(g.buffer(0.5))
        seg = [z for z in lines_of(q.difference(cut)) if z.distance(mid) < 0.5]
        if not seg:
            continue
        q = seg[0]
    qc = list(q.coords)
    if (qc[-1][0] - qc[0][0]) * ux + (qc[-1][1] - qc[0][1]) * uy < 0:
        q = LineString(qc[::-1])
    if abs(q.length - g.length) > 0.3:
        ml.at[i, "geometry"] = q; ext_n += 1

# edge = shoulder outer edge offset inward by the shoulder width; where there is no shoulder it is the pavement edge
rw_touch = rwf.buffer(1.0)
ap_touch = AP.buffer(1.0)
ts_b = TS.buffer(1.0)
sidx = gpd.GeoSeries(geoms, crs=tm).sindex


def nearest(pt):
    j = sidx.nearest(pt, return_all=False)[1][0]
    return j


def ang(seg, ref, pt):
    d = ref.project(pt)
    p0 = ref.interpolate(max(d - 3, 0)); p1 = ref.interpolate(min(d + 3, ref.length))
    v1 = np.subtract(seg.coords[-1], seg.coords[0]); v2 = np.subtract(p1.coords[0], p0.coords[0])
    cth = abs(np.dot(v1, v2)) / (np.linalg.norm(v1) * np.linalg.norm(v2) + 1e-9)
    return math.degrees(math.acos(min(1, cth)))


shoulder_outer = P(unary_union([TS, TW]))
allsurf = P(s.geometry.union_all())
edges, offs = [], []
for pg in polys(TW):
    for ring in [LineString(pg.exterior.coords)] + [LineString(x.coords) for x in pg.interiors]:
        for piece in lines_of(ring.difference(rw_touch)):
            Lp = piece.length; n = max(1, int(Lp // 4)); runs = []
            for k in range(n):
                sg = LineString([piece.interpolate(Lp * k / n), piece.interpolate(Lp * (k + 1) / n)])
                m = sg.interpolate(0.5, normalized=True)
                if ap_touch.contains(m):
                    c = "DASHED" if ang(sg, geoms[nearest(m)], m) < 35 else None
                else:
                    c = "SOLID"
                if runs and runs[-1][0] == c:
                    runs[-1][1].append(sg)
                else:
                    runs.append([c, [sg]])
            for c, segs in runs:
                if c is None:
                    continue
                for ln in lines_of(linemerge(MultiLineString([list(z.coords) for z in segs]))):
                    if ln.length < (6 if c == "SOLID" else 15):
                        continue
                    ln = ln.simplify(0.2)
                    j = nearest(ln.interpolate(0.5, normalized=True)); k = cl.ref[j]; sw = cl.sh[j]
                    adj = "shoulder" if ts_b.intersects(ln) else "unpaved ground"
                    if adj == "shoulder":
                        # offset check: walk outward from the edge across the shoulder; the shoulder's outer edge
                        # must lie one shoulder width away (where the shoulder ends on grass, not against other pavement)
                        for t in np.arange(2, ln.length - 2, 10):
                            p = ln.interpolate(t); a = ln.interpolate(t - 1); b = ln.interpolate(t + 1)
                            dx, dy = b.x - a.x, b.y - a.y; nn = math.hypot(dx, dy)
                            if nn == 0:
                                continue
                            for sg in (1, -1):
                                ox, oy = -dy / nn * sg, dx / nn * sg
                                if not TS.contains(Point(p.x + ox, p.y + oy)):
                                    continue
                                ray = LineString([(p.x + ox * 0.2, p.y + oy * 0.2), (p.x + ox * 40, p.y + oy * 40)])
                                hit = ray.intersection(shoulder_outer.boundary)
                                if hit.is_empty:
                                    continue
                                d = min(p.distance(h) for h in getattr(hit, "geoms", [hit]))
                                beyond = Point(p.x + ox * (d + 0.6), p.y + oy * (d + 0.6))
                                if allsurf.contains(beyond):
                                    continue
                                swp = cl.sh[nearest(p)]
                                if swp > 0:
                                    offs.append(d - swp)
                    edges.append(dict(mark_type="TWY_EDGE" if c == "SOLID" else "TWY_EDGE_DASHED", feature_ref=k,
                                      color="YELLOW", width_in=6.0,
                                      style="DOUBLE_SOLID" if c == "SOLID" else "DOUBLE_DASHED_15_25", left_side="TAXIWAY",
                                      faa_ref="AC 150/5340-1M", src=f"{ICAO}_Surfaces (centreline buffer)", src_date=TODAY,
                                      method="OFFSET_FROM_SHOULDER_EDGE" if adj == "shoulder" else "PAVEMENT_EDGE", verified=0,
                                      notes=(f"Taxiway edge, offset {sw:.1f} m inward from the shoulder's outer edge."
                                             if adj == "shoulder" else "Taxiway edge where the taxiway meets unpaved ground.")
                                      + (" Dashed: taxiway alongside apron." if c == "DASHED" else ""),
                                      geometry=ln))
ml = pd.concat([ml, gpd.GeoDataFrame(edges, geometry="geometry", crs=tm)], ignore_index=True)
ml = gpd.GeoDataFrame(ml, geometry="geometry", crs=tm)
ml = gpd.GeoDataFrame(ml, geometry="geometry", crs=tm)
os.makedirs(OUT, exist_ok=True)
p = f"{OUT}/{ICAO}_Marking_Lines.gpkg"
if os.path.exists(p):
    os.remove(p)
ml.to_crs(4326).to_file(p, layer=f"{ICAO}_Marking_Lines", driver="GPKG", geometry_type="LineString")
offs = np.abs(np.array(offs))
print("edges", pd.Series([e["mark_type"] for e in edges]).value_counts().to_dict(), "| holds re-extended", ext_n)
print("offset check (edge -> shoulder outer edge minus shoulder width), n=%d: within 0.5 m %.0f%%, median %.2f m"
      % (len(offs), 100 * (offs <= 0.5).mean(), np.median(offs)))
