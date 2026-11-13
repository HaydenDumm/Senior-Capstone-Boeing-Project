"""Shoulders as pure offsets of the pavement edge (restart of the edge work).
Every taxiway centreline piece and runway side gets ONE shoulder width, measured on the Esri imagery (browser OFFCHK:
rays every 3 m from the pavement edge to the first grass, median per piece side). Widths are made consistent:
  - long pieces (>= LONG m) keep their own width if <= MAXW, snapped to the taxiway's typical width when within SNAP m;
  - a side measured < NOSH m has no shoulder (grass at the pavement edge) - reliable at any length;
  - everything else takes the taxiway's typical width (length-weighted median of its long pieces), else the airport's.
TAXIWAY_SHOULDER = each taxiway cell side offset by its width (round joins), smoothed (closing / opening), minus pavement.
RUNWAY_SHOULDER  = each runway side offset by its width (flat ends), minus pavement.
Rings enclosed by the result are filled completely when they were pavement in the imagery-checked previous build
(< 50 % grass there), otherwise kept as grass islands. No partial growth or carving.
usage: build_offsets.py ICAO BASE.gpkg LINES.gpkg WIDTHS.json PREV_FINAL.gpkg OUT.gpkg"""
import sys, os, json, warnings
warnings.filterwarnings("ignore")
import numpy as np, pandas as pd, geopandas as gpd, shapely
from shapely.geometry import Polygon, LineString
from shapely.ops import unary_union
sys.path.insert(0, "/home/claude/src")
from surf_common import P, polys, tm_of, FT


def gsmooth(poly, sig):
    """Gaussian smoothing of a polygon outline (circular), 1 m resampling."""
    ring = LineString(poly.exterior.coords); Lr = ring.length; n = int(Lr)
    sig = min(sig, max(1.0, (n - 2) / 6.0))
    if n < 12:
        return poly
    pts = np.array([ring.interpolate(Lr * i / n).coords[0] for i in range(n)])
    r = int(3 * sig); x = np.arange(-r, r + 1); w = np.exp(-x ** 2 / (2 * sig ** 2)); w /= w.sum()
    sm = np.column_stack([np.convolve(np.r_[pts[-r:, j], pts[:, j], pts[:r, j]], w, mode="valid") for j in (0, 1)])
    ps = polys(P(Polygon(sm).buffer(0)))
    return max(ps, key=lambda z: z.area) if ps else poly

LONG, MAXW, SNAP, NOSH, CLOSE, OPEN = 40.0, 16.0, 2.0, 2.5, 6.0, 3.0
icao, base_p, lines_p, w_p, prev_p, dst = sys.argv[1:7]
s = gpd.read_file(base_p); tm = tm_of(s[s.surface_class == "RUNWAY"]); s = s.to_crs(tm)
L = gpd.read_file(lines_p).to_crs(tm)
W = json.load(open(w_p))
ml = gpd.read_file("/home/claude/cons/out/KSTL/Vectors/KSTL_Marking_Lines.gpkg").to_crs(tm)
cl = ml[ml.mark_type == "TWY_CENTERLINE"].reset_index(drop=True)
nt = len(cl)
refs = list(cl.feature_ref.fillna("").astype(str).str.upper())
U = lambda *c: P(unary_union(list(s[s.surface_class.isin(c)].geometry))) if s.surface_class.isin(c).any() else Polygon()
RW, ST, TW, AP = U("RUNWAY"), U("STOPWAY"), U("TAXIWAY"), U("APRON")
rwf = P(unary_union([RW, ST]))
# aprons: remove thin spurs / notches and smooth the imagery outline (4 m), holes >= 200 m2 kept
_ap = []
for p in polys(P(AP.buffer(-4, join_style="round").buffer(8, join_style="round").buffer(-4, join_style="round"))):
    if p.area < 200:
        continue
    outer = gsmooth(Polygon(p.exterior), 4.0)
    hs = [gsmooth(Polygon(r), 4.0) for r in p.interiors if Polygon(r).area >= 200]
    _ap.append(P(outer.difference(unary_union(hs))) if hs else outer)
AP = P(P(unary_union(_ap)).difference(rwf).difference(TW))
# pads (paved bays from the imagery build that the centreline buffers do not explain) get round, smooth outlines
RAW = P(unary_union([g.buffer(75 * FT / 2 + 1.0) for g in ml[ml.mark_type == "TWY_CENTERLINE"].geometry]))
RAW = P(unary_union([RAW, rwf, AP]).buffer(15).buffer(-15).intersection(TW.buffer(1.0)))
PADS = [p for p in polys(P(TW.difference(RAW))) if p.area >= 50]
TWCORE = P(TW.intersection(RAW)); PADS_SM = Polygon()
if PADS:
    pads = P(unary_union(PADS))
    sm = P(pads.buffer(8, join_style="round").buffer(-16, join_style="round").buffer(8, join_style="round"))
    sm = P(P(sm.simplify(2.5)).buffer(3, join_style="round").buffer(-6, join_style="round").buffer(3, join_style="round"))
    PADS_SM = P(P(sm).difference(unary_union([rwf, AP])))
    TW = P(unary_union([P(TW.difference(pads)), PADS_SM]))
    TW = P(TW.buffer(4, join_style="round").buffer(-4, join_style="round"))    # no thin grass gaps between pad and taxiway
    print("pads smoothed", len(PADS), round(pads.area), "->", round(P(sm).area), "m2")

# ---- consistent widths ----
q = lambda x: round(x * 2) / 2
lens = [g.length for g in L.geometry[:nt]]
trusted = {}
for i in range(nt):
    for w in W[i]:
        if w is not None and lens[i] >= LONG and NOSH <= w <= MAXW:
            trusted.setdefault(refs[i], []).append((w, lens[i]))
allv = [x for v in trusted.values() for x in v]


def wmed(v):
    v = sorted(v); tot = sum(l for _, l in v); acc = 0
    for w, l in v:
        acc += l
        if acc >= tot / 2:
            return w
DEF = q(wmed(allv))
REFW = {r: q(wmed(v)) for r, v in trusted.items()}
widths, how = [], []
for i in range(nt):
    rw = REFW.get(refs[i]) if refs[i] else None
    pair = []
    for w in W[i]:
        if w is not None and w < NOSH:
            pair.append(0.0); how.append("no shoulder (grass at edge)")
        elif w is not None and lens[i] >= LONG and w <= (25.0 if lens[i] >= 150 else MAXW):
            v = rw if (rw is not None and abs(w - rw) <= SNAP) else q(w)
            pair.append(v); how.append("measured")
        else:
            pair.append(rw if rw is not None else DEF); how.append("taxiway typical" if rw is not None else "airport typical")
    widths.append(pair)
print("airport typical", DEF, "| per taxiway", dict(sorted(REFW.items())))
print(pd.Series(how).value_counts().to_dict())

# ---- taxiway cells: pavement split to the nearest piece, then left/right of that piece ----
geoms = list(cl.geometry)
order = sorted(range(nt), key=lambda i: -geoms[i].length)
cells, taken = {}, Polygon()
for i in order:
    c = P(geoms[i].buffer(75 * FT / 2 + 0.5, cap_style="flat").intersection(TW).difference(taken))
    if not c.is_empty:
        cells[i] = c; taken = P(taken.union(c))
rest = P(TW.difference(taken))
tree = shapely.STRtree(geoms)
for pc in polys(rest):
    j = int(tree.nearest(pc.centroid)); cells[j] = P(unary_union([cells.get(j, Polygon()), pc]))
bands = []
for i, c in cells.items():
    g = geoms[i]
    cs = list(g.coords)
    def ext(a, b, d=400.0):
        vx, vy = a[0] - b[0], a[1] - b[1]; n = (vx * vx + vy * vy) ** 0.5 or 1.0
        return (a[0] + vx / n * d, a[1] + vy / n * d)
    ge = LineString([ext(cs[0], cs[1])] + cs + [ext(cs[-1], cs[-2])])      # extended so the whole cell has a side
    left = P(ge.buffer(400, single_sided=True)); right = P(ge.buffer(-400, single_sided=True))
    for side, region in ((0, left), (1, right)):
        w = widths[i][side]
        if w <= 0:
            continue
        part = P(c.intersection(region))
        if part.is_empty:
            continue
        bands.append(P(part.buffer(w, join_style="round")))
# pads: their own constant offset = median distance from the pad edge to the imagery-checked grass of the previous build
prev0 = gpd.read_file(prev_p).to_crs(tm); pu0 = P(prev0.geometry.union_all())
GR = P(pu0.envelope.buffer(200).difference(pu0))
for pd_ in (polys(PADS_SM) if not PADS_SM.is_empty else []):
    ring = LineString(pd_.exterior.coords); n = max(8, int(ring.length / 3))
    pts = [ring.interpolate(ring.length * k / n) for k in range(n)]
    ds = sorted(d for d in (pt.distance(GR) for pt in pts if not TWCORE.buffer(0.5).contains(pt)) if d <= 20)
    if len(ds) >= 4:
        w = q(ds[len(ds) // 2])
        if w >= NOSH:
            bands.append(P(pd_.buffer(w, join_style="round")))
            print("pad offset", w, "m", round(pd_.area), "m2")
OUT = P(unary_union(bands))
OUT = P(OUT.buffer(CLOSE, join_style="round").buffer(-CLOSE, join_style="round"))
OUT = P(OUT.buffer(-OPEN, join_style="round").buffer(OPEN, join_style="round"))

# ---- runway shoulders: straight offsets of each runway side, flat at the ends ----
rbands = []
for k in range(nt, len(L)):
    g, h = L.geometry[k], L.half[k]
    for side, sg in ((0, 1), (1, -1)):
        w = W[k][side]
        if w is None or w < NOSH:
            continue
        rbands.append(P(g.buffer(sg * (h + q(w)), single_sided=True, cap_style="flat")))
RSB = P(unary_union(rbands))
RSH = P(RSB.difference(rwf).difference(TW))
RSH = P(unary_union([q for q in polys(RSH) if q.area >= 20]))

# concave corners where shoulders meet (taxiway/taxiway, taxiway/runway): fill with an 8 m radius, never across a grass strip
COMB = P(unary_union([rwf, TW, AP, OUT, RSB]))
ADD = P(COMB.buffer(8, join_style="round").buffer(-8, join_style="round").difference(COMB))
CLO = P(COMB.buffer(8, join_style="round").buffer(-8, join_style="round"))
GRASS = P(CLO.envelope.buffer(50).difference(CLO))          # grass that stays grass after the closing
ADD = P(unary_union([q for q in polys(ADD) if 2 <= q.area <= 400 and q.buffer(0.3).intersects(GRASS)]))   # wedges, not whole islands
print("corner fills", len(polys(ADD)), round(ADD.area), "m2")
OUT = P(unary_union([OUT, ADD]))
TSH = P(OUT.difference(unary_union([rwf, TW, AP, RSH])))
TSH = P(unary_union([q for q in polys(TSH) if q.area >= 20]))

# ---- assemble, then rings ----
rows = []
for _, r in s[s.surface_class.isin(["RUNWAY", "STOPWAY"])].iterrows():
    rows.append(r.to_dict())
ap_t = s[s.surface_class == "APRON"].iloc[0].to_dict()
for p in polys(AP):
    d = dict(ap_t); d.update(geometry=p, notes="Apron / ramp pavement (OSM outline + imagery), outline smoothed 4 m. Non-movement assumed."); rows.append(d)
tw_t = s[s.surface_class == "TAXIWAY"]
for i, c in cells.items():
    pass
for _, r in tw_t.iterrows():
    d = r.to_dict(); d["geometry"] = P(r.geometry.intersection(TW)); rows.append(d)
gap = P(TW.difference(P(unary_union(list(tw_t.geometry)))))
for p in polys(gap):
    d = tw_t.iloc[0].to_dict(); d.update(ref="", geometry=p); rows.append(d)
tmpl = s[s.surface_class == "TAXIWAY_SHOULDER"].iloc[0].to_dict()
for cls, G, note in (("RUNWAY_SHOULDER", RSH, "Runway shoulder: runway edge offset by its imagery-measured width (one width per runway side)."),
                     ("TAXIWAY_SHOULDER", TSH, "Taxiway shoulder: taxiway pavement edge offset by its imagery-measured width (one width per taxiway piece side, made consistent per taxiway).")):
    for p in polys(G):
        d = dict(tmpl); d.update(surface_class=cls, ref="", width_ft=None, method="OFFSET_MEASURED", notes=note, geometry=p)
        rows.append(d)
g = gpd.GeoDataFrame(rows, geometry="geometry", crs=tm)
allu = P(g.geometry.union_all())
holes = [Polygon(r) for p in polys(allu) for r in p.interiors]
prev = gpd.read_file(prev_p).to_crs(tm)
pu = P(prev.geometry.union_all())
prev_grass = [Polygon(r) for p in polys(pu) for r in p.interiors]
PG = P(unary_union(prev_grass)) if prev_grass else Polygon()
fill, keep, kept = [], 0, []
for hh in holes:
    gf = hh.intersection(PG).area / hh.area if hh.area > 0 else 0
    if gf < 0.5 or hh.area < 50 or hh.buffer(-0.5).is_empty:
        fill.append(hh)
    else:
        keep += 1; kept.append(hh)
# light 3 m outline smoothing of the kept grass islands (removes small steps between pieces); never moves taxiway/runway pavement
HARD = P(unary_union([rwf, TW]))
newg = []
for hh in kept:
    hs = P(gsmooth(hh, 3.0).difference(HARD))
    hs = max(polys(hs), key=lambda z: z.area) if polys(hs) else hh
    fill += [q for q in polys(P(hh.difference(hs))) if q.area >= 0.05]
    newg.append(hs)
NEWG = P(unary_union(newg)) if newg else Polygon()
geoms2 = list(g.geometry)
for hh in fill:
    best, bl = None, 0
    for j in g.index[g.geometry.distance(hh) < 0.1]:
        if g.surface_class[j] in ("RUNWAY", "STOPWAY"):
            continue
        l = hh.exterior.intersection(geoms2[j].buffer(0.1)).length
        if l > bl:
            best, bl = j, l
    if best is not None:
        geoms2[best] = P(unary_union([geoms2[best], hh]))
geoms2 = [P(x.difference(NEWG)) if c not in ("RUNWAY", "STOPWAY") else x for x, c in zip(geoms2, g.surface_class)]
g["geometry"] = geoms2
rows = []
for _, r in g.iterrows():
    for p in polys(P(r.geometry)):
        if p.area >= 1:
            d = r.to_dict(); d["geometry"] = p; rows.append(d)
g = gpd.GeoDataFrame(rows, geometry="geometry", crs=tm)
if os.path.exists(dst):
    os.remove(dst)
g.to_crs(4326).to_file(dst, layer=f"{icao}_Surfaces", driver="GPKG", geometry_type="Polygon")
json.dump(dict(widths=widths, ref_typical=REFW, airport_typical=DEF), open(dst.replace(".gpkg", "_widths.json"), "w"))
print(f"rings filled {len(fill)} ({sum(h.area for h in fill):.0f} m2), grass islands kept {keep} | features {len(g)}",
      g.surface_class.value_counts().to_dict())
