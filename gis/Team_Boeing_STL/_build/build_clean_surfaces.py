"""Clean rebuild of <ICAO>_Surfaces + taxiway edge lines from buffered centrelines.

  TAXIWAY          = centreline buffered by half the taxiway width (75 ft, taxilanes 50 ft), flat ends at dead ends,
                     fillets from a closing of all pavement (radius FILLET_R), plus solid paved pads from the
                     imagery surfaces that the buffers miss (opened by PAD_OPEN, >= PAD_MIN m2).
  TAXIWAY_SHOULDER = taxiway buffered by its measured shoulder width (closing for smooth corners), minus pavement.
  RUNWAY, STOPWAY, RUNWAY_SHOULDER kept from the input; APRON kept but smoothed.
  TWY_EDGE         = the shoulder's outer edge offset inward by the shoulder width (= the taxiway pavement edge);
                     dashed alongside aprons, none against runway pavement. Offsets are verified.
  Holds are re-extended to the new taxiway edges.
usage: build_clean_surfaces.py ICAO SURFACES.gpkg MARKING_LINES.gpkg WIDTHS.csv OUT_DIR
"""
import sys, math, datetime
import numpy as np, pandas as pd, geopandas as gpd, shapely
from shapely.geometry import LineString, MultiLineString, Point, Polygon
from shapely.ops import unary_union, linemerge
sys.path.insert(0, "/home/claude/src")
from surf_common import P, polys, tm_of, FT

ICAO, SURF, ML, WID, OUT = sys.argv[1:6]
TWY_HALF, LANE_HALF = 75 * FT / 2, 50 * FT / 2
SH_DEFAULT = 8.5
FILLET_R = 15.0
PAD_OPEN, PAD_MIN = 6.0, 600.0
TODAY = datetime.date.today().isoformat()
COLS = ["surface_class", "ref", "surface", "width_ft", "length_ft", "movement_area", "src", "src_date", "method",
        "verified", "notes"]


def lines_of(g):
    if g.is_empty:
        return []
    if g.geom_type == "LineString":
        return [g]
    if g.geom_type == "MultiLineString":
        return list(g.geoms)
    return [x for x in getattr(g, "geoms", []) if x.geom_type == "LineString"]


def tidy(g, w=0.5, amin=5):
    """drop needles narrower than w and crumbs below amin m2"""
    g = P(g)
    o = P(g.buffer(-w / 2, join_style=2).buffer(w / 2, join_style=2).intersection(g))
    return P(unary_union([q for q in polys(o) if q.area >= amin]))


s = gpd.read_file(SURF)
tm = tm_of(s[s.surface_class == "RUNWAY"])
s = s.to_crs(tm)
ml = gpd.read_file(ML).to_crs(tm)
wid = pd.read_csv(WID)
U = lambda *c: P(unary_union(list(s[s.surface_class.isin(c)].geometry))) if s.surface_class.isin(c).any() else Polygon()
RW, ST, RS = U("RUNWAY"), U("STOPWAY"), U("RUNWAY_SHOULDER")
OLD_TW, OLD_AP = U("TAXIWAY"), U("APRON")
rwf = P(unary_union([RW, ST]))

# ---------- centrelines + widths ----------
cl = ml[ml.mark_type.isin(["TWY_CENTERLINE", "TAXILANE_CENTERLINE"])].reset_index(drop=True)
cl["ref"] = cl.feature_ref.fillna("").astype(str).str.upper()
cl["half"] = np.where(cl.mark_type == "TWY_CENTERLINE", TWY_HALF, LANE_HALF)
wid = wid.set_index("idx")
if ICAO != "KSTL":
    # GA fields: each centreline gets the standard width (35 or 50 ft) closest to its imagery-measured pavement width
    # (25th percentile, so wider infill does not count); unmeasured lines take their taxiway's, then their
    # neighbours', then the field default (35 ft). No paved taxiway shoulders here.
    SH_DEFAULT = 0.0
    std = lambda ft: 50.0 if ft >= 42 else 35.0
    meas = {i: std(wid.loc[i].half_p25 * 2 / FT) for i in cl.index if i in wid.index and wid.loc[i].n >= 5 and pd.notna(wid.loc[i].half_p25)}
    byref = {}
    for i, v in meas.items():
        if cl.ref[i]:
            byref.setdefault(cl.ref[i], []).append((cl.geometry[i].length, v))
    byref = {k: max(set(x for _, x in v), key=lambda w: sum(l for l, x in v if x == w)) for k, v in byref.items()}
    W = {i: meas.get(i, byref.get(cl.ref[i])) for i in cl.index}
    for _ in range(20):
        changed = False
        for i in cl.index:
            if W[i] is None:
                nb = [W[j] for j in cl.index if j != i and W[j] is not None and cl.geometry[j].distance(cl.geometry[i]) < 1.0]
                if nb:
                    W[i] = max(set(nb), key=nb.count); changed = True
        if not changed:
            break
    cl["wft"] = [W[i] if W[i] is not None else 35.0 for i in cl.index]
    cl["half"] = np.where(cl.mark_type == "TWY_CENTERLINE", cl.wft * FT / 2, np.minimum(cl.wft, 35.0) * FT / 2)
    print("widths ft", cl.wft.value_counts().to_dict())
else:
    cl["wft"] = np.where(cl.mark_type == "TWY_CENTERLINE", 75.0, 50.0)
sh = []
by_ref = wid[(wid.n >= 10)].assign(ref=lambda d: d.ref.fillna("").astype(str).str.upper()).groupby("ref").sh_med.median()
for i, r in cl.iterrows():
    w = wid.loc[i] if i in wid.index else None
    if w is not None and w.n >= 10 and pd.notna(w.sh_med):
        v, how = w.sh_med, f"measured on this segment ({int(w.n)} rays)"
    elif r.ref and r.ref in by_ref.index and pd.notna(by_ref[r.ref]):
        v, how = by_ref[r.ref], f"median of taxiway {r.ref}"
    elif r.mark_type == "TAXILANE_CENTERLINE":
        v, how = 0.0, "taxilane - no shoulder"
    else:
        v, how = SH_DEFAULT, "default (= runway shoulder width)"
    v = round(v * 2) / 2
    sh.append((v if v >= 2 else 0.0, how))
cl["sh"] = [a for a, _ in sh]; cl["sh_how"] = [b for _, b in sh]

# ---------- taxiway pavement ----------
geoms = list(cl.geometry)
endpts = [Point(c) for g in geoms for c in (g.coords[0], g.coords[-1])]


def free_end(pt, i):
    if pt.distance(rwf) < 3 or pt.distance(OLD_AP) < 3:
        return False
    return all(pt.distance(h) > 1.0 for j, h in enumerate(geoms) if j != i)


bufs = []
for i, r in cl.iterrows():
    g = r.geometry
    b = g.buffer(r.half, cap_style="flat", join_style="round")
    for c in (g.coords[0], g.coords[-1]):
        if not free_end(Point(c), i):
            b = b.union(Point(c).buffer(r.half))
    if r.mark_type == "TAXILANE_CENTERLINE":
        b = b.difference(OLD_AP)          # on the ramp a taxilane is apron, not a separate strip
    bufs.append(P(b))
raw = P(unary_union(bufs))
allp = P(unary_union([raw, rwf, OLD_AP]))
closed = P(allp.buffer(FILLET_R, join_style="round").buffer(-FILLET_R, join_style="round"))
fil = [q for q in polys(P(closed.difference(allp))) if q.distance(raw) < 0.5 and q.area > 1 and q.intersection(OLD_AP.buffer(1)).area < 0.5 * q.area]
# solid pads from the imagery surfaces that the buffers miss (holding bays, wide pads)
pads = []
miss = P(OLD_TW.difference(P(unary_union([raw] + fil)).buffer(0.5)))
for q in polys(P(miss.buffer(-PAD_OPEN, join_style="round").buffer(PAD_OPEN, join_style="round").intersection(miss))):
    if q.area >= PAD_MIN and q.distance(raw) < 2:
        q = P(q.buffer(4, join_style="round").buffer(-4, join_style="round").simplify(0.5))
        pads.append(q)
# a pad edge that ends a hair from the buffer is closed onto it
TW = P(unary_union([raw] + fil + [p.buffer(1.0, join_style="mitre").intersection(OLD_TW.buffer(1.0)) for p in pads]))
TW = P(TW.buffer(0.3).buffer(-0.3))
TW = tidy(P(TW.difference(rwf)), 0.5, 20)

# ---------- apron (smoothed), runway shoulder ----------
AP = P(OLD_AP.buffer(-2, join_style="round").buffer(4, join_style="round").buffer(-2, join_style="round"))
AP = tidy(P(AP.difference(P(unary_union([rwf, TW])))), 1.0, 50)
RS2 = tidy(P(RS.difference(P(unary_union([rwf, TW, AP])))), 0.5, 5)

# ---------- taxiway shoulders ----------
bands = []
for i, r in cl.iterrows():
    if r.sh <= 0:
        continue
    reg = TW.intersection(r.geometry.buffer(r.half + 20, cap_style="flat"))
    if reg.is_empty:
        continue
    bands.append(P(reg).buffer(r.sh, join_style="round"))
outer = P(unary_union(bands)) if bands else Polygon()
outer = P(outer.buffer(5).buffer(-5))
hard = P(unary_union([rwf, TW, AP, RS2]))
TS = tidy(P(outer.difference(hard)), 1.0, 20)

# ---------- assign taxiway pieces to refs ----------
order = cl.assign(L=cl.geometry.length).sort_values("L", ascending=False)
taken, tw_rows = Polygon(), []
cells = {}
for i, r in order.iterrows():
    cell = P(r.geometry.buffer(r.half + 0.5, cap_style="flat").intersection(TW).difference(taken))
    if cell.is_empty:
        continue
    cells.setdefault(r.ref, []).append(cell)
    taken = P(taken.union(cell))
rest = P(TW.difference(taken))
refs = [k for k in cells]
ref_u = {k: P(unary_union(v)) for k, v in cells.items()}
for q in polys(rest):
    best = max(refs, key=lambda k: q.exterior.intersection(ref_u[k].buffer(0.05)).length)
    ref_u[best] = P(ref_u[best].union(q))
# glue each ref's pieces to its own neighbours so no slivers remain between refs
rows = []
base_tw = s[s.surface_class == "TAXIWAY"].iloc[0].to_dict()
wft_ref = cl.groupby("ref").wft.agg(lambda v: v.mode().iloc[0]).to_dict()
for k, g in ref_u.items():
    for q in polys(g):
        if q.area < 1:
            continue
        rows.append(dict(surface_class="TAXIWAY", ref=k, surface=base_tw.get("surface", "CONC"), width_ft=float(wft_ref.get(k, 75.0)),
                         movement_area="Y", src="OpenStreetMap (ODbL) centrelines; Esri World Imagery for pads",
                         src_date=TODAY, method="CENTRELINE_BUFFER",
                         verified=0, notes=((f"Taxiway pavement: centreline buffered to {wft_ref.get(k, 75.0):.0f} ft, " if ICAO != "KSTL" else "Taxiway pavement: centreline buffered to 75 ft (taxilanes 50 ft), ")
                                            + f"{FILLET_R:.0f} m closing for fillets, imagery-detected pads joined"
                                            + (f"; designator {k}." if k else "; no designator in OSM.")),
                         geometry=q))
for q in polys(AP):
    rows.append(dict(surface_class="APRON", ref="", surface="CONC", movement_area="N", src="OpenStreetMap (ODbL); Esri World Imagery",
                     src_date=TODAY, method="OSM+IMAGERY_SMOOTHED", verified=0,
                     notes="Apron / ramp pavement (OSM outline + imagery-detected pavement), smoothed 2 m. Non-movement assumed.",
                     geometry=q))
for q in polys(RS2):
    rows.append(dict(surface_class="RUNWAY_SHOULDER", ref="", surface="ASPH", movement_area="N", src="Esri World Imagery transects",
                     src_date=TODAY, method="IMAGERY_MEASURED", verified=0,
                     notes="Paved runway shoulder, imagery-measured (27-28 ft).", geometry=q))
for q in polys(TS):
    rows.append(dict(surface_class="TAXIWAY_SHOULDER", ref="", surface="ASPH", movement_area="N", src="Esri World Imagery transects",
                     src_date=TODAY, method="TAXIWAY_BUFFER", verified=0,
                     notes="Paved taxiway shoulder: taxiway pavement buffered by the imagery-measured shoulder width "
                           "(per segment, else per taxiway, else 8.5 m).", geometry=q))
keep = s[s.surface_class.isin(["RUNWAY", "STOPWAY"])]
out = pd.concat([keep, gpd.GeoDataFrame(rows, geometry="geometry", crs=tm)], ignore_index=True)
out = gpd.GeoDataFrame(out, geometry="geometry", crs=tm)
extra = [c for c in out.columns if c not in COLS and c != "geometry"]
out = out[COLS + extra + ["geometry"]]

# ---------- marking lines ----------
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
                    if adj == "shoulder" and sw > 0:
                        # offset check: distance from the edge to the shoulder's outer boundary should equal sw
                        for t in np.linspace(0.1, 0.9, 5):
                            p = ln.interpolate(t, normalized=True)
                            if ts_b.contains(p):
                                offs.append(p.distance(shoulder_outer.boundary) - sw)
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

import os
os.makedirs(OUT, exist_ok=True)
for name, g, gt in [("Surfaces", out, "Polygon"), ("Marking_Lines", ml, "LineString")]:
    p = f"{OUT}/{ICAO}_{name}.gpkg"
    if os.path.exists(p):
        os.remove(p)
    g.to_crs(4326).to_file(p, layer=f"{ICAO}_{name}", driver="GPKG", geometry_type=gt)
offs = np.abs(offs) if len(offs) else np.zeros(1)
print("features", out.surface_class.value_counts().to_dict())
print("areas m2", {k: round(v) for k, v in out.groupby("surface_class").geometry.apply(lambda g: g.area.sum()).items()})
print("fillets", len(fil), "pads", len(pads), round(sum(p.area for p in pads)), "m2 | holds re-extended", ext_n)
print("edges", pd.Series([e["mark_type"] for e in edges]).value_counts().to_dict(),
      "| offset error m: median %.2f p95 %.2f max %.2f (n=%d)" % (np.median(offs), np.percentile(offs, 95), offs.max(), len(offs)))
print("shoulder width source", cl.sh_how.str.split(" ").str[0].value_counts().to_dict())
