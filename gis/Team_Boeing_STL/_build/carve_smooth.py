"""Grass-island clean-up after grow_rims.py:
  1. carve: the browser walked outward from every grass-island edge (6 m sections) and reported how far grass
     continues under the surfaces (edge blur of 1 m removed, 3-section median). Each section's strip is cut out of
     the shoulders / aprons / grown pieces (runways and the buffered taxiway pavement are never cut).
  2. smooth: every island outline is resampled at 1 m and Gaussian-smoothed (sigma SIG m) into one continuous
     curve; the smoothed curve may only take pavement back to grass (it never covers grass), then a light
     1.5 m pass removes the kinks.
usage: carve_smooth.py ICAO IN.gpkg PROTECT_TAXIWAY.gpkg RINGS.json RESULTS.json OUT.gpkg"""
import sys, os, json, math, warnings
warnings.filterwarnings("ignore")
import numpy as np, geopandas as gpd, shapely
from shapely.geometry import Polygon, Point, LineString
from shapely.ops import unary_union
sys.path.insert(0, "/home/claude/src"); sys.path.insert(0, "/home/claude/cons")
from surf_common import P, polys, tm_of
from rim_common import dec, local, sections, ALPH

SIG, SEC = 10.0, 6.0
DEAD = 1.5
icao, src, prot_p, rings_p, res_p, dst = sys.argv[1:7]
s = gpd.read_file(src); tm = tm_of(s[s.surface_class == "RUNWAY"]); s = s.to_crs(tm).reset_index(drop=True)
pt = gpd.read_file(prot_p).to_crs(tm)
PROT = P(unary_union(list(s[s.surface_class.isin(["RUNWAY", "STOPWAY"])].geometry) +
                     list(pt[pt.surface_class.isin(["TAXIWAY", "RUNWAY_SHOULDER"])].geometry)))
spec = json.load(open(rings_p)); res = json.load(open(res_p))
U = P(s.geometry.union_all())
holes = [Polygon(r) for p in polys(U) for r in p.interiors]
holes = [h for h in holes if h.area >= 1]
assert len(holes) == len(spec["holes"]) == len(res)
assert all(abs(a - round(h.area)) <= 1 for a, h in zip(spec["area"], holes)), "ring list changed"


def carve_strips(code, vals):
    xy, (lon0, lat0, k) = local(dec(code))
    secs, cum = sections(xy, SEC)
    poly = Polygon(xy); Pt = cum[-1]

    def at(t):
        t = t % Pt; i = 1
        while i < len(cum) - 1 and cum[i] < t:
            i += 1
        f = (t - cum[i - 1]) / ((cum[i] - cum[i - 1]) or 1)
        return (xy[i - 1][0] + f * (xy[i][0] - xy[i - 1][0]), xy[i - 1][1] + f * (xy[i][1] - xy[i - 1][1]))
    v = np.array([ALPH.index(ch) / 2 for ch in vals])
    if len(v) >= 5:
        vm = np.array([np.median(np.take(v, range(i - 2, i + 3), mode="wrap")) for i in range(len(v))])
        v = np.array([np.mean(np.take(vm, range(i - 1, i + 2), mode="wrap")) for i in range(len(vm))])
    out = []
    for (s0, s1), w in zip(secs, v):
        if w < 2.0:
            continue
        base, off = [], []
        for t in list(np.arange(s0, s1, 1.0)) + [s1]:
            p, a, b = at(t), at(t - 1), at(t + 1)
            dx, dy = b[0] - a[0], b[1] - a[1]; n = math.hypot(dx, dy) or 1
            nx, ny = -dy / n, dx / n
            if poly.contains(Point(p[0] + nx * 0.7, p[1] + ny * 0.7)):
                nx, ny = -nx, -ny
            base.append(p); off.append((p[0] + nx * w, p[1] + ny * w))
        out.append(P(Polygon(base + off[::-1]).buffer(0).buffer(0.8)))
    if not out:
        return None
    g = unary_union(out)
    return shapely.transform(g, lambda c: np.column_stack([c[:, 0] / k + lon0, c[:, 1] / 110540 + lat0]))


def gsmooth(poly, sig):
    """Gaussian smoothing of a polygon's exterior (circular), 1 m resampling."""
    ring = LineString(poly.exterior.coords)
    L = ring.length
    n = int(L)
    if n < 6 * sig + 8:
        return poly
    pts = np.array([ring.interpolate(L * i / n).coords[0] for i in range(n)])
    r = int(3 * sig); x = np.arange(-r, r + 1); w = np.exp(-x ** 2 / (2 * sig ** 2)); w /= w.sum()
    sm = np.column_stack([np.convolve(np.r_[pts[-r:, j], pts[:, j], pts[:r, j]], w, mode="valid") for j in (0, 1)])
    q = P(Polygon(sm).buffer(0))
    ps = polys(q)
    return max(ps, key=lambda z: z.area) if ps else poly


PROT_B = None


def offset_smooth(poly, med_n=31, sig=15.0):
    """Smooth an island outline as an offset from the hard pavement edge: distance to the nearest runway /
    taxiway / runway-shoulder edge is median- and Gaussian-smoothed along the outline, then the outline is
    rebuilt at the smoothed offset (corners keep the fillet shape, widths change gradually)."""
    ring = LineString(poly.exterior.coords); L = ring.length; n = int(L)
    if n < 40:
        return poly
    sig = min(sig, (n - 2) / 6.0); med_n = min(med_n, max(3, (n // 4) | 1))
    pts = shapely.points(np.array([ring.interpolate(L * i / n).coords[0] for i in range(n)]))
    sl = shapely.shortest_line(pts, PROT_B)
    a = shapely.get_coordinates(shapely.get_point(sl, 0)); b = shapely.get_coordinates(shapely.get_point(sl, 1))
    d = np.hypot(*(a - b).T)
    if np.median(d) > 40:          # island not bordered by runway/taxiway pavement: plain smoothing
        return gsmooth(poly, sig)
    u = (a - b) / np.maximum(d, 1e-6)[:, None]
    def med(v, k):
        hh = k // 2
        return np.array([np.median(np.take(v, range(i - hh, i + hh + 1), mode="wrap")) for i in range(len(v))])

    def gconv(v, sg):
        sg = min(sg, (len(v) - 2) / 6.0)
        r = max(1, int(3 * sg)); x = np.arange(-r, r + 1); w = np.exp(-x ** 2 / (2 * sg ** 2)); w /= w.sum()
        return np.convolve(np.r_[v[-r:], v, v[:r]], w, mode="valid")
    ds = gconv(med(d, med_n), sig)                 # smooth baseline width
    dl = gconv(med(d, 5), 2.5)                     # lightly smoothed measured width
    dev = dl - ds
    dev = np.sign(dev) * np.maximum(np.abs(dev) - DEAD, 0)   # keep real widenings / grass intrusions > DEAD
    df = gconv(ds + dev, 3.0)
    newp = b + u * df[:, None]
    q = P(Polygon(newp).buffer(0))
    ps = polys(q)
    if not ps:
        return poly
    return gsmooth(max(ps, key=lambda z: z.area), 2.0)


PROT_B = PROT.boundary; shapely.prepare(PROT_B)
new_holes, carved, smoothed_back = [], 0.0, 0.0
for h, code, vals in zip(holes, spec["holes"], res):
    G = h
    st = carve_strips(code, vals)
    if st is not None:
        c = gpd.GeoSeries([st], crs=4326).to_crs(tm).iloc[0]
        c = P(c.buffer(3, join_style="round").buffer(-3, join_style="round"))
        c = P(c.intersection(U).difference(PROT))
        c = P(unary_union([q for q in polys(c) if q.area >= 2 and q.distance(h) < 0.5]))
        if not c.is_empty:
            carved += c.area
            G = P(unary_union([h, c]))
            G = max(polys(G), key=lambda z: z.area) if polys(G) else h
    # smooth: only ever give pavement back to grass, never cover grass
    G2 = offset_smooth(Polygon(G.exterior))
    G2 = P(G2.difference(PROT))
    smoothed_back += G2.area - G.area
    new_holes.append(G2)

NH = P(unary_union(new_holes))
gain = P(P(unary_union(holes)).difference(NH))
geoms = list(s.geometry)
for q in polys(gain):
    if q.area < 0.05:
        continue
    best, bl = None, 0
    for j in s.index[s.geometry.distance(q) < 0.1]:
        if s.surface_class[j] in ("RUNWAY", "STOPWAY"):
            continue
        l = q.boundary.intersection(geoms[j].buffer(0.1)).length
        if l > bl:
            best, bl = j, l
    if best is not None:
        geoms[best] = P(unary_union([geoms[best], q]))
s["geometry"] = geoms
geoms = []
for j, r in s.iterrows():
    g = r.geometry
    if r.surface_class not in ("RUNWAY", "STOPWAY"):
        keep = P(g.intersection(PROT))
        g = P(unary_union([P(g.difference(NH)), keep]))
    geoms.append(g)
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
print(f"islands {len(holes)} | carved back to grass {carved:.0f} m2 | smoothing net {smoothed_back:.0f} m2 to grass, {gain.area:.0f} m2 to pavement | features {len(s)}")
