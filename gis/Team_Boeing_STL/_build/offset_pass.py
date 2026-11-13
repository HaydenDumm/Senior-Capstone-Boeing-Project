"""Extra offset pass on the edges that still stop short of the grass.
Input: boundary lines (uncovered side on the LEFT) and the browser EDGECHK result: per 6 m section, how far pavement
continues past our edge before the first grass (half metres; < 1.5 m and non-grass already zeroed, 3-section median).
Each continuous stretch of uncovered pavement becomes ONE constant offset (median width of the stretch; a new
stretch starts where the width changes by more than 3 m), tapered to zero over 6 m at its ends, so the new edge is
another clean offset line. Additions join the neighbouring surface they share the longest edge with.
usage: offset_pass.py SURF.gpkg SPEC.json RES.json OUT.gpkg"""
import os, sys, os, json, math, warnings
warnings.filterwarnings("ignore")
import numpy as np, geopandas as gpd, shapely
from shapely.geometry import Polygon, LineString
from shapely.ops import unary_union
sys.path.insert(0, "/home/claude/src"); sys.path.insert(0, "/home/claude/cons")
from surf_common import P, polys, tm_of
from rim_common import dec, ALPH

src, spec_p, res_p, dst = sys.argv[1:5]
res2_p = sys.argv[5] if len(sys.argv) > 5 else None
prev_p = sys.argv[6] if len(sys.argv) > 6 else None
SEC, TAPER, JUMP, MINW, MINRUN, GAP = 6.0, 20.0, 3.0, 3.0, 5, 2
s = gpd.read_file(src); tm = tm_of(s[s.surface_class == "RUNWAY"]); s = s.to_crs(tm).reset_index(drop=True)
spec = json.load(open(spec_p)); res = json.load(open(res_p))
if res2_p:   # two imagery rules (stop at green / stop at non-pavement): take the smaller width per section
    r2 = json.load(open(res2_p))
    res = ["".join(ALPH[min(ALPH.index(a), ALPH.index(b))] for a, b in zip(x, y)) for x, y in zip(res, r2)]
U = P(s.geometry.union_all())


def runs_of(v):
    """split section widths (m) into stretches of one constant width"""
    out, i, n = [], 0, len(v)
    while i < n:
        if v[i] <= 0:
            i += 1; continue
        j = i; cur = [v[i]]
        while j + 1 < n and v[j + 1] > 0:
            med = float(np.median(cur))
            if abs(v[j + 1] - med) > JUMP and j + 2 < n and abs(v[j + 2] - med) > JUMP:
                break
            j += 1; cur.append(v[j])
        out.append((i, j, float(np.median(cur))))
        i = j + 1
    return out


strips, stats = [], dict(stretches=0, length=0.0)
for code, vals in zip(spec["lines"], res):
    r = dec(code); lon0, lat0 = r[0]; k = math.cos(math.radians(lat0)) * 111320
    xy = [((a - lon0) * k, (b - lat0) * 110540) for a, b in r]
    line = LineString(xy); L = line.length
    n = max(1, round(L / SEC))
    v = [ALPH.index(c) / 2 for c in vals]
    v = [x if x >= MINW else 0.0 for x in v]
    # bridge short gaps inside a stretch
    for i in range(1, len(v) - 1):
        if v[i] == 0:
            lo = next((v[j] for j in range(i - 1, max(-1, i - 1 - GAP), -1) if v[j] > 0), 0)
            hi = next((v[j] for j in range(i + 1, min(len(v), i + 1 + GAP)) if v[j] > 0), 0)
            if lo and hi:
                v[i] = min(lo, hi)
    for i0, i1, w in runs_of(v):
        if (i1 - i0 + 1) < MINRUN and (w < 6.0 or os.environ.get("STRICT")):
            continue
        w = round(w * 2) / 2
        t0, t1 = L * i0 / n, L * (i1 + 1) / n
        a, b = max(0.0, t0 - TAPER), min(L, t1 + TAPER)
        base, off = [], []
        for t in list(np.arange(a, b, 1.0)) + [b]:
            p = line.interpolate(t); pa = line.interpolate(max(0, t - 1)); pb = line.interpolate(min(L, t + 1))
            dx, dy = pb.x - pa.x, pb.y - pa.y; nn = math.hypot(dx, dy) or 1
            nx, ny = -dy / nn, dx / nn
            f = 1.0 if t0 <= t <= t1 else 0.5 * (1 + math.cos(math.pi * min(1.0, min(abs(t - t0), abs(t - t1)) / TAPER)))
            ww = w * f
            base.append((p.x, p.y)); off.append((p.x + nx * ww, p.y + ny * ww))
        g = P(Polygon(base + off[::-1]).buffer(0))
        if g.is_empty:
            continue
        g = shapely.transform(g, lambda c: np.column_stack([c[:, 0] / k + lon0, c[:, 1] / 110540 + lat0]))
        strips.append(g); stats["stretches"] += 1; stats["length"] += t1 - t0
ADD = gpd.GeoSeries([unary_union(strips)], crs=4326).to_crs(tm).iloc[0] if strips else Polygon()
ADD = P(P(ADD).buffer(0.3).buffer(-0.3).difference(U)) if not P(ADD).is_empty else Polygon()
ADD = P(ADD.buffer(-0.75, join_style="round").buffer(0.75, join_style="round"))          # no needles
if not ADD.is_empty:
  ADD = P(P(unary_union([ADD, U])).buffer(3, join_style="round").buffer(-3, join_style="round").difference(U).intersection(ADD.buffer(3)))
if prev_p and not ADD.is_empty:     # never more than 3 m into what the imagery-checked previous build mapped as grass
    pv = P(gpd.read_file(prev_p).to_crs(tm).geometry.union_all())
    G4 = P(pv.envelope.buffer(300).difference(pv))
    ADD = P(ADD.difference(G4.buffer(-3, join_style="round")))
    ADD = P(ADD.buffer(-0.75, join_style="round").buffer(0.75, join_style="round"))
ADD = P(unary_union([q for q in polys(ADD) if q.area >= 5 and q.distance(U) < 0.5]))
geoms = list(s.geometry)
for q in polys(ADD):
    best, bl = None, 0
    for j in s.index[s.geometry.distance(q) < 0.6]:
        if s.surface_class[j] in ("RUNWAY", "STOPWAY"):
            continue
        l = q.boundary.intersection(geoms[j].buffer(0.6)).length
        if l > bl:
            best, bl = j, l
    if best is not None:
        geoms[best] = P(unary_union([P(geoms[best]), P(q.buffer(0.05))]))
s["geometry"] = geoms
# precedence clean-up (the 5 cm glue never overlaps another surface)
rank = s.surface_class.map({"RUNWAY": 0, "STOPWAY": 1, "TAXIWAY": 2, "APRON": 3, "RUNWAY_SHOULDER": 4, "TAXIWAY_SHOULDER": 5})
taken = Polygon(); out = [None] * len(s)
for j in rank.sort_values(kind="stable").index:
    out[j] = P(s.geometry[j].difference(taken)); taken = P(taken.union(out[j]))
s["geometry"] = out
rows = []
for _, r in s.iterrows():
    for q in polys(P(r.geometry)):
        if q.area >= 1:
            d = r.to_dict(); d["geometry"] = q; rows.append(d)
s = gpd.GeoDataFrame(rows, geometry="geometry", crs=tm)
if os.path.exists(dst):
    os.remove(dst)
s.to_crs(4326).to_file(dst, layer=os.environ.get("ICAO", "KSTL") + "_Surfaces", driver="GPKG", geometry_type="Polygon")
print(f"offset stretches {stats['stretches']} over {stats['length']:.0f} m | added {ADD.area:.0f} m2 | features {len(s)}")
