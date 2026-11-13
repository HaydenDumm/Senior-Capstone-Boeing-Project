"""Step 3: taxiway + apron surfaces with imagery-confirmed fillet/infill, re-cut shoulders,
taxiway edge lines from the final surfaces, and hold lines extended to the pavement edge.

Usage: python3 build_surfaces.py <Team_Boeing_STL dir> --step2 <dir with step-2 outputs> --masks <dir> --out <dir>

Inputs
  FAA layers (Runways, Runway_Ends, Overruns) from the Vectors folders - never modified.
  Step-2 outputs: <ICAO>_Runway_Shoulders, KSTL_Taxiway_Shoulders, <ICAO>_Marking_Lines.
  _working/OSM: Taxiway_Draft_Polygons, Taxiway_Centerlines, Aprons, Aero_Buildings.
  <ICAO>_pavement_mask.tif: Esri World Imagery paved/unpaved classification (1 = paved) of the
  zone around the drafts/aprons and the concave pockets between surfaces (see mask_spec.py).

Rules
  * Infill = imagery-paved cells inside pockets (morphological closing of all surfaces minus the
    surfaces) or inside a 14 m band around drafts/aprons; pieces must touch existing pavement.
  * Infill within reach of a taxiway centreline becomes taxiway; otherwise apron if it touches an
    apron, else taxiway. Grass islands stay as interior rings.
  * Precedence (no overlaps): runway > overrun > taxiway > apron > runway shoulder > taxiway shoulder.
  * Taxiway polygons are split per taxiway designator (nearest OSM centreline).
  * Coverage-preserving simplification (shapely.coverage_simplify) keeps shared edges identical.
"""
import os, sys, math, argparse, datetime, json
import numpy as np, pandas as pd, geopandas as gpd, shapely, rasterio, rasterio.features
from shapely.geometry import shape, Polygon, MultiPolygon, LineString, MultiLineString, Point, box
from shapely.ops import unary_union, linemerge
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from surf_common import Airport, P, polys, rd, FT

TODAY = datetime.date.today().isoformat()
R_CLOSE = {"KSTL": 40, "KSUS": 30, "1H0": 25}
TWY_HALF = {"KSTL": 75 * FT / 2, "KSUS": 50 * FT / 2, "1H0": 35 * FT / 2}
SURF = {"KSTL": "CONC", "KSUS": "PAVED", "1H0": "PAVED"}
SIMPLIFY = 0.5            # m, coverage simplification tolerance
IMG = "Esri World Imagery z18 (pavement classifier)"
# Paved areas found by the coverage checker's imagery gap pass that were checked by eye on imagery
# and confirmed as airside pavement. Each point selects the gap blob that contains it.
GAP_ENCLOSE = 100        # m, closing radius that defines "between airfield surfaces"
BAND_MIN_HALF = 1.5      # m, opening radius for the taxiway band pass (drops thin edge fringes)
GAP_MIN_HALF = 5         # m, opening radius: paved strips narrower than ~10 m (roads) are not added
CONFIRMED_GAPS = {
    "KSTL": [(-90.36039, 38.74632, "Concrete pad beside the north parallel taxiway (old runway/holding bay)")],
}


def lines_of(g):
    if g is None or g.is_empty:
        return []
    if g.geom_type == "LineString":
        return [g]
    out = []
    for x in getattr(g, "geoms", []):
        out += lines_of(x)
    return out


def smooth_mask(path, tm, sigma=0.8):
    """Raster mask -> smooth polygons: Gaussian blur (sigma in cells) and sub-pixel 0.5 contours
    (marching squares), so outlines follow the pavement edge instead of the cell staircase."""
    from scipy import ndimage
    from skimage import measure
    from shapely.ops import polygonize
    with rasterio.open(path) as d:
        m = d.read(1).astype("float32")
        t = d.transform
        cell = abs(t.a) * 111320 * math.cos(math.radians(d.bounds.top))
    pad = 2
    z = ndimage.gaussian_filter(np.pad(m, pad), sigma)
    lines = []
    for c in measure.find_contours(z, 0.5):
        if len(c) < 4:
            continue
        rr, cc = c[:, 0] - pad, c[:, 1] - pad
        xs = t.c + (cc + 0.5) * t.a
        ys = t.f + (rr + 0.5) * t.e
        lines.append(LineString(np.column_stack([xs, ys])))
    if not lines:
        return Polygon(), cell
    g = gpd.GeoSeries(lines, crs=4326).to_crs(tm)
    faces = list(polygonize(unary_union(list(g))))
    inv = ~t
    keep = []
    gf = gpd.GeoSeries(faces, crs=tm).to_crs(4326)
    for f_tm, f_ll in zip(faces, gf):
        p = f_ll.representative_point()
        col, row = inv * (p.x, p.y)
        r, c = int(row) + pad, int(col) + pad
        if 0 <= r < z.shape[0] and 0 <= c < z.shape[1] and z[r, c] >= 0.5:
            keep.append(f_tm)
    return P(unary_union(keep)) if keep else Polygon(), cell


def mask_polys(path, tm):
    u, c = smooth_mask(path, tm)
    # remove single-cell noise and pinholes, then light simplification
    u = P(u.buffer(-0.6 * c, join_style=1).buffer(0.6 * c, join_style=1))
    u = P(u.buffer(0.5 * c, join_style=1).buffer(-0.5 * c, join_style=1)).simplify(0.2)
    return P(u), c


def fill_small_holes(g, min_hole=25.0):
    out = []
    for p in polys(g):
        out.append(Polygon(p.exterior, [i for i in p.interiors if Polygon(i).area >= min_hole and not Polygon(i).buffer(-0.5).is_empty]))
    return P(unary_union(out)) if out else Polygon()


def Pn(g):
    """make_valid + polygon parts only, without precision snapping (snapping re-opens hairline needles)"""
    g = shapely.make_valid(g)
    if g.geom_type == "GeometryCollection":
        g = unary_union([x for x in g.geoms if x.geom_type in ("Polygon", "MultiPolygon")])
    return g


def absorb_small(items, min_area=5.0):
    """items: list of (key, polygon). Pieces < min_area merge into the touching piece with the longest
    shared edge (so dropping them never opens a gap). Returns the new list."""
    big = [[k, g] for k, g in items if g.area >= min_area]
    small = [(k, g) for k, g in items if g.area < min_area]
    if not big:
        return items
    tree = shapely.STRtree([g for _, g in big])
    for k, g in small:
        best, bl = None, 0.0
        for j in tree.query(g.buffer(0.05)):
            l = g.boundary.intersection(big[j][1].buffer(0.05)).length
            if l > bl:
                best, bl = j, l
        if best is not None:
            big[best][1] = P(big[best][1].union(g))
    return [(k, q) for k, g in big for q in polys(g)]


def split_by_ref(surface, cl, maxd=400):
    """Split a taxiway surface into per-designator pieces using a Voronoi of densified centrelines."""
    pts, refs = [], []
    for ref, g in zip(cl.key, cl.geometry):
        n = max(2, int(g.length // 5))
        for i in range(n + 1):
            pts.append(g.interpolate(i / n, normalized=True))
            refs.append(ref)
    mp = shapely.MultiPoint(pts)
    vor = shapely.voronoi_polygons(mp, extend_to=surface.envelope.buffer(maxd))
    cells = list(vor.geoms)
    tree = shapely.STRtree(pts)
    lab = {}
    for c in cells:
        i = tree.query(c, predicate="contains")
        if len(i):
            lab.setdefault(refs[i[0]], []).append(c)
    pieces = []
    for ref, cs in lab.items():
        ref = "" if ref.startswith("way/") or ref.isdigit() else ref
        g = P(surface.intersection(unary_union(cs)))
        pieces += [[ref, p] for p in polys(g)]
    # merge pieces of the same designator, then fold stray fragments (not the main body of their
    # designator, or tiny) into the neighbour with the longest shared edge
    for _ in range(3):
        by = {}
        for r, p in pieces:
            by.setdefault(r, []).append(p)
        pieces = [[r, p] for r, ps in by.items() for p in polys(P(unary_union(ps)))]
        main = {}
        for r, p in pieces:
            if r not in main or p.area > main[r].area:
                main[r] = p
        keep, stray = [], []
        for r, p in pieces:
            (keep if (p is main[r] and p.area >= 150) else stray).append([r, p])
        if not stray:
            break
        for r, p in sorted(stray, key=lambda x: x[1].area):
            best, bl = None, 0
            for k in keep:
                sh = p.boundary.intersection(k[1].buffer(0.05)).length
                if sh > bl:
                    best, bl = k, sh
            if best is not None and bl > 0.5:
                best[1] = P(best[1].union(p))
            else:
                keep.append([r, p])
        pieces = keep
    out = {}
    for r, p in pieces:
        out.setdefault(r, []).append(p)
    return {r: P(unary_union(ps)) for r, ps in out.items()}


def build(root, step2, masks, out, icao):
    a = Airport(root, icao, step2)
    tm = a.tm
    rw_fam = P(unary_union([a.rw_paved, a.ov]))
    tsh_old = rd(f"{step2}/{icao}_Taxiway_Shoulders.gpkg", tm)
    tsh_u = P(tsh_old.geometry.union_all()) if tsh_old is not None else Polygon()
    base = a.base()
    b2 = P(base.union(tsh_u))
    R = R_CLOSE[icao]
    pockets = P(b2.buffer(R, join_style=1).buffer(-R, join_style=1).difference(b2))
    band = P(unary_union([a.drafts, a.aprons]).buffer(14, join_style=1).difference(b2))
    paved, cell = mask_polys(f"{masks}/{icao}_pavement_mask.tif", tm)
    zone = P(unary_union([pockets, band]))
    cand = P(paved.intersection(zone).difference(b2).difference(a.buildings))
    # keep pieces touching existing pavement and big enough
    touch = b2.buffer(cell * 0.75)
    cand = P(cand.buffer(-1.6, join_style=1).buffer(1.6, join_style=1))   # drop thin fringes along edges
    pieces = [p for p in polys(cand) if p.area >= 25 and p.intersects(touch)]
    infill = P(unary_union(pieces)) if pieces else Polygon()
    # uncovered pavement next to the surfaces (gap pass of the imagery classifier): keep what is enclosed by
    # the airfield (between runways / taxiways / aprons), wider than a road, and joined to the surfaces
    conf = []
    gpath = f"{masks}/{icao}_fill_mask.tif"     # non-vegetation inside pockets enclosed by the surfaces
    if os.path.exists(gpath):
        gp, _ = mask_polys(gpath, tm)
        cur = P(unary_union([b2, infill]))
        enclosed = P(cur.buffer(GAP_ENCLOSE, join_style=1).buffer(-GAP_ENCLOSE, join_style=1))
        g = P(gp.intersection(enclosed).difference(cur).difference(a.buildings))
        g = P(g.buffer(-GAP_MIN_HALF, join_style=1).buffer(GAP_MIN_HALF, join_style=1))   # roads, paths, verges out
        g = P(g.intersection(enclosed).difference(cur).difference(a.buildings))
        edge = cur.buffer(1.5)
        for q in polys(g):
            if q.area >= 100 and q.boundary.intersection(edge).length >= 10:
                conf.append((q, "Paved area between airfield surfaces seen on imagery"))
        for lon, lat, why in CONFIRMED_GAPS.get(icao, []):
            pt = gpd.GeoSeries([Point(lon, lat)], crs=4326).to_crs(tm).iloc[0]
            for q in polys(gp):
                if q.buffer(3).contains(pt):
                    q = P(q.buffer(-2, join_style=1).buffer(2, join_style=1).difference(cur).difference(a.buildings))
                    conf = [(c, w) for c, w in conf if not c.intersects(q)] + [(q, why)]
        infill = P(unary_union([infill] + [q for q, _ in conf]))
    # taxiway band pass: paved-looking imagery within 60 m of the surfaces, with OSM buildings, parking and public
    # roads removed in the browser. Keep pieces that join taxiway / shoulder / runway pavement more than aprons
    # (fillet corners, widened sections, holding bays, stubs).
    bpath = f"{masks}/{icao}_band_mask.tif"
    if os.path.exists(bpath):
        bp, _ = mask_polys(bpath, tm)
        cur = P(unary_union([b2, infill]))
        twyish = P(cur.difference(a.aprons).buffer(1.5))      # taxiways, fillets, shoulders, runways
        apish = P(a.aprons.buffer(1.5))
        g = P(bp.difference(cur).difference(a.buildings))
        g = P(g.buffer(-BAND_MIN_HALF, join_style=1).buffer(BAND_MIN_HALF, join_style=1))
        g = P(g.difference(cur))
        for q in polys(g):
            if q.area < 20 or 2 * q.area / q.length < 2.5:
                continue
            ct = q.boundary.intersection(twyish).length
            ca = q.boundary.intersection(apish).length
            if ct + ca >= 5:          # any paved piece joined to the airfield surfaces (OSM buildings/parking/roads already out)
                conf.append((q, "Paved area joined to taxiway pavement seen on imagery"))
        for lon, lat, why in CONFIRMED_GAPS.get(icao, []):
            pt = gpd.GeoSeries([Point(lon, lat)], crs=4326).to_crs(tm).iloc[0]
            for q in polys(bp):
                if q.buffer(3).contains(pt):
                    q = P(q.difference(cur).difference(a.buildings))
                    conf = [(c, w) for c, w in conf if not c.intersects(q)] + [(q, why)]
        infill = P(unary_union([infill] + [q for q, _ in conf]))

    # ---- assign infill to taxiway or apron ----
    half = TWY_HALF[icao]
    cl = a.cl.copy()
    cl["key"] = [r if isinstance(r, str) and r else str(o) for r, o in zip(cl.ref, cl.osm_id)]
    cl_reach = P(unary_union(list(cl.geometry)).buffer(half + 30, cap_style=1))
    twy_inf, ap_inf = [], []
    for p in polys(infill):
        near = P(p.intersection(cl_reach))
        far = P(p.difference(cl_reach))
        if not near.is_empty:
            twy_inf.append(near)
        for q in polys(far):
            (ap_inf if q.buffer(cell).intersects(a.aprons) else twy_inf).append(q)
    twy = P(unary_union([a.drafts] + twy_inf).difference(rw_fam))
    twy = fill_small_holes(twy)
    apr = P(unary_union([a.aprons] + ap_inf).difference(rw_fam).difference(twy))
    apr = fill_small_holes(apr)
    # apron pieces that end up as slivers between taxiway and grass -> taxiway
    apr_keep, to_twy = [], []
    for p in polys(apr):
        (apr_keep if p.area >= 150 or p.buffer(-1.5).area > 0 and p.area >= 60 else to_twy).append(p)
    if to_twy:
        twy = P(unary_union([twy] + to_twy))
    apr = P(unary_union(apr_keep)) if apr_keep else Polygon()

    # ---- shoulders ----
    rsh = P(a.rsh.difference(rw_fam).difference(twy).difference(apr))
    tsh = Polygon()
    if tsh_old is not None:
        # KSTL: all pavement around the taxiways (drafts + measured shoulders + imagery infill) is split
        # into full-strength taxiway (core) and shoulder = the outer SH_W metres that face unpaved
        # ground. Fillets therefore get a shoulder band on their outside, like the real pavement.
        SH_W = 8.5
        paved_all = P(unary_union([twy, tsh_u]).difference(rw_fam).difference(apr))
        others = P(unary_union([paved_all, rw_fam, apr, rsh]))
        nonpaved = P(others.envelope.buffer(50).difference(others))
        core = P(unary_union([P(a.drafts.difference(rw_fam).difference(apr)),
                              paved_all.difference(nonpaved.buffer(SH_W, join_style=1))]))
        core = P(core.buffer(0.5, join_style=1).buffer(-0.5, join_style=1).intersection(paved_all))
        twy = core
        tsh = P(paved_all.difference(core))
        rsh = P(rsh.difference(twy))
    layers = {"twy": twy, "apr": apr, "rsh": rsh, "tsh": tsh}
    ORDER = ["twy", "apr", "rsh", "tsh"]

    def precedence(layers):
        acc = rw_fam
        for k in ORDER:
            if not layers[k].is_empty:
                layers[k] = P(layers[k].difference(acc))
                acc = P(acc.union(layers[k]))

    def heal(layers):
        """cracks (< 1.2 m wide) and holes < 50 m2 between surfaces -> neighbour with the longest shared edge"""
        allu = P(unary_union([rw_fam] + [v for v in layers.values() if not v.is_empty]))
        cracks = P(allu.buffer(0.6, join_style=1).buffer(-0.6, join_style=1).difference(allu))
        tiny = [Polygon(r) for p in polys(allu) for r in p.interiors
                if Polygon(r).area < 50 or Polygon(r).buffer(-0.5).is_empty]
        fix = [c for c in polys(P(unary_union([cracks] + tiny))) if c.area > 0.01]
        lk = [k for k in ORDER if not layers[k].is_empty]
        parts_k = [(k, q) for k in lk for q in polys(layers[k])]
        if not parts_k or not fix:
            return
        tree = shapely.STRtree([q for _, q in parts_k])
        add = {k: [] for k in lk}
        for c in fix:
            ring = c.exterior
            pts = [ring.interpolate(t, normalized=True) for t in np.linspace(0, 1, 12, endpoint=False)]
            votes = {}
            for pt, j in zip(pts, tree.nearest(pts)):
                k, q = parts_k[j]
                if q.distance(pt) < 0.3:
                    votes[k] = votes.get(k, 0) + 1
            if votes:
                add[max(votes, key=votes.get)].append(c)
        for k, cs in add.items():
            if cs:
                layers[k] = P(unary_union([layers[k]] + cs))

    precedence(layers)
    heal(layers)
    precedence(layers)
    # ---- coverage simplify of the non-runway surfaces (shared edges stay shared; edges lying on the
    # straight FAA runway edges stay on them). Runway polygons are never modified.
    parts, owner = [], []
    for k in ORDER:
        for p in polys(layers[k]):
            if p.area >= 1:
                parts.append(p); owner.append(k)
    simp = list(shapely.coverage_simplify(parts, SIMPLIFY))
    for k in ORDER:
        layers[k] = P(unary_union([g for g, o in zip(simp, owner) if o == k]))
    precedence(layers)
    heal(layers)
    for k in ORDER:
        layers[k] = fill_small_holes(layers[k], 50)
    precedence(layers)
    heal(layers)          # last pass fills only empty space, so no precedence after it
    # small pieces of any layer join the neighbouring surface instead of being dropped at write time
    items = absorb_small([(k, q) for k in ORDER for q in polys(layers[k])])
    for k in ORDER:
        layers[k] = P(unary_union([q for kk, q in items if kk == k])) if any(kk == k for kk, _ in items) else Polygon()
    precedence(layers)
    twy, apr, rsh, tsh = (layers.get(k, Polygon()) for k in ["twy", "apr", "rsh", "tsh"])
    # ---- final pieces (taxiways split by designator) and a last heal at piece level, so the written
    # features close every crack / tiny hole the checker looks for
    pieces = [["twy", r, q] for r, q in absorb_small([(r, q) for r, g in split_by_ref(twy, cl).items() for q in polys(g)])]
    for k, g in (("apr", apr), ("rsh", rsh), ("tsh", tsh)):
        pieces += [[k, None, q] for q in polys(g) if q.area > 0.01]
    # close hairline needles (< 4 cm) left by vertex snapping, then re-apply precedence locally
    rank = {k: i for i, k in enumerate(ORDER)}
    for x in pieces:
        x[2] = Pn(x[2].buffer(0.02, join_style=2).buffer(-0.02, join_style=2))
    tree = shapely.STRtree([q for _, _, q in pieces])
    for i, x in enumerate(pieces):
        hi = [pieces[j][2] for j in tree.query(x[2]) if j != i and
              (rank[pieces[j][0]], j) < (rank[x[0]], i)]
        x[2] = Pn(x[2].difference(unary_union([rw_fam.intersection(x[2].envelope)] + hi)))
    pieces = [[k, r, q] for k, r, g in pieces for q in polys(g) if q.area > 0.01]
    for _ in range(3):
        allu = Pn(unary_union([rw_fam] + [q for _, _, q in pieces]))
        cracks = Pn(allu.buffer(0.6, join_style=2).buffer(-0.6, join_style=2).difference(allu))
        tiny = [Polygon(r) for p in polys(allu) for r in p.interiors
                if Polygon(r).area < 50 or Polygon(r).buffer(-0.5).is_empty]
        fix = [c for c in polys(Pn(unary_union([cracks] + tiny))) if c.area > 1e-4]
        if not fix:
            break
        tree = shapely.STRtree([q for _, _, q in pieces])
        add = {}
        for c in fix:
            pts = [c.exterior.interpolate(t, normalized=True) for t in np.linspace(0, 1, 12, endpoint=False)]
            votes = {}
            for pt, j in zip(pts, tree.nearest(pts)):
                if pieces[j][2].distance(pt) < 0.3:
                    votes[j] = votes.get(j, 0) + 1
            if votes:
                add.setdefault(max(votes, key=votes.get), []).append(c)
        for j, cs in add.items():
            pieces[j][2] = Pn(unary_union([pieces[j][2]] + cs))
    pieces = [[k, r, q] for k, r, g in pieces for q in polys(g) if q.area > 0.01]
    twy = P(unary_union([q for k, _, q in pieces if k == "twy"]))

    # ---- write surfaces ----
    os.makedirs(out, exist_ok=True)
    SCOLS = ["surface_class", "ref", "width_ft", "surface", "movement_area", "src", "src_date", "method", "verified", "notes", "geometry"]
    SCOLS_G = list(SCOLS); SCOLS = SCOLS[:-1]

    def write(rows, name, cols):
        p = f"{out}/{icao}_{name}.gpkg"
        if os.path.exists(p):
            os.remove(p)
        if rows:
            g = gpd.GeoDataFrame(rows, geometry="geometry", crs=tm).to_crs(4326)[cols + ["geometry"]]
        else:
            g = gpd.GeoDataFrame({c: pd.Series(dtype="object") for c in cols}, geometry=gpd.GeoSeries([], crs=4326))
        g.to_file(p, layer=f"{icao}_{name}", driver="GPKG", geometry_type="Polygon")
        return g

    inf_u = P(unary_union(twy_inf)) if twy_inf else Polygon()
    twy_rows = []
    for _k, ref, p in [x for x in pieces if x[0] == "twy"]:
        if True:
            fr = p.intersection(inf_u).area / p.area if not inf_u.is_empty else 0
            twy_rows.append(dict(twy_id=ref,
                                 width_ft=round(2 * half / FT), surface=SURF[icao], movement_area="Y",
                                 src=f"OpenStreetMap (ODbL) taxiway centrelines + {IMG}", src_date=TODAY,
                                 method="OSM_BUFFERED+IMAGERY_INFILL" if fr > 0.02 else "OSM_BUFFERED",
                                 verified=0,
                                 notes=(f"Taxiway surface: OSM centreline buffered to {round(2*half/FT)} ft plus imagery-confirmed fillet/infill "
                                        f"({fr:.0%} of this piece). Split from neighbours at the nearest-centreline line. "
                                        + ("" if ref else "No taxiway designator in OSM. ")
                                        + ("Fillet infill includes any paved shoulder around it. " if icao == "KSTL" else ""))[:250],
                                 geometry=p))

    ap_rows = []
    osm_ap = a.aprons_gdf
    for p in [q for k, _, q in pieces if k == "apr"]:
        nm, sf = "", "PAVED"
        if osm_ap is not None:
            hit = osm_ap[osm_ap.intersects(p.representative_point().buffer(1))]
            if len(hit):
                nm = hit.iloc[0].get("name") or ""
                sf = {"concrete": "CONC", "asphalt": "ASPH"}.get(hit.iloc[0].get("surface") or "", SURF[icao] if icao == "KSTL" else "PAVED")
        own = p.intersection(a.aprons).area / p.area if not a.aprons.is_empty else 0
        cf = [w for q, w in conf if q.intersection(p).area > 0.5 * p.area]
        ap_rows.append(dict(name=nm, surface=sf, movement_area="N",
                            src=f"OpenStreetMap (ODbL) aeroway=apron + {IMG}", src_date=TODAY,
                            method=("IMAGERY_DETECTED+VISUAL_CHECK" if cf else "OSM" if own > 0.98 else "OSM+IMAGERY_INFILL"), verified=0,
                            notes=((f"Paved area not in OSM, from imagery: {cf[0]}. " if cf else
                                    f"Apron: OSM outline ({own:.0%}) plus imagery-paved infill; cut by runways and taxiways. ")
                                   + "Non-movement assumed - confirm against the airport diagram.")[:250], geometry=p))

    rs0 = rd(f"{step2}/{icao}_Runway_Shoulders.gpkg", tm)
    rs_rows = []
    if rs0 is not None:
        for p in [q for k, _, q in pieces if k == "rsh"]:
            src = rs0.iloc[rs0.distance(p.representative_point()).idxmin()]
            d = src.to_dict(); d["geometry"] = p
            d["notes"] = (d["notes"] + " Re-cut by the step-3 taxiway/apron surfaces.")[:250]
            rs_rows.append(d)

    ts_rows = []
    if tsh_old is not None:
        for p in [q for k, _, q in pieces if k == "tsh"]:
            src = tsh_old.iloc[tsh_old.distance(p.representative_point()).idxmin()]
            d = src.to_dict(); d["geometry"] = p
            grew = p.difference(tsh_u).area / p.area
            d["notes"] = (f"Taxiway shoulder (~{d['width_ft']} ft). Re-cut by step-3 surfaces"
                          + (f"; {grew:.0%} added from imagery-paved strip along the new taxiway edge." if grew > 0.02 else ".")
                          + " Provisional.")
            ts_rows.append(d)

    # ---- one surface layer: every paved point outside the runways, typed by surface_class ----
    merged = []
    for d in twy_rows:
        merged.append(dict(surface_class="TAXIWAY", ref=d["twy_id"] or "", **{k: d[k] for k in SCOLS_G[2:]}))
    for d in ap_rows:
        merged.append(dict(surface_class="APRON", ref=d["name"] or "", width_ft=None, **{k: d[k] for k in SCOLS_G[3:]}))
    for d in rs_rows:
        merged.append(dict(surface_class="RUNWAY_SHOULDER", ref=f"{d['rwy_id']} {d['side']}".strip(), width_ft=d["width_ft"],
                           surface=d["surface"], movement_area="", **{k: d[k] for k in SCOLS_G[5:]}))
    for d in ts_rows:
        merged.append(dict(surface_class="TAXIWAY_SHOULDER", ref=d["twy_id"] or "", width_ft=d["width_ft"],
                           surface=d["surface"], movement_area="", **{k: d[k] for k in SCOLS_G[5:]}))
    for old in ("Taxiways", "Ramps_Aprons", "Runway_Shoulders", "Taxiway_Shoulders"):
        if os.path.exists(f"{out}/{icao}_{old}.gpkg"):
            os.remove(f"{out}/{icao}_{old}.gpkg")
    write(merged, "Airfield_Surfaces", SCOLS)

    # ---- marking lines: edges from final taxiways, holds extended to the pavement edge ----
    ml = gpd.read_file(f"{step2}/{icao}_Marking_Lines.gpkg").to_crs(tm)
    ml = ml[~ml.mark_type.isin(["TWY_EDGE", "TWY_EDGE_DASHED"])].copy()
    pave_tx = P(unary_union([twy, apr]))
    ext_n = 0
    holds0 = ml[ml.mark_type.isin(["HOLD_RUNWAY", "HOLD_ILS", "HOLD_INTERMEDIATE", "NON_MOVEMENT_BOUNDARY"])].geometry.copy()
    for i, r in ml[ml.mark_type.isin(["HOLD_RUNWAY", "HOLD_ILS", "HOLD_INTERMEDIATE", "NON_MOVEMENT_BOUNDARY"])].iterrows():
        g = r.geometry
        c = list(g.coords)
        (x0, y0), (x1, y1) = c[0], c[-1]
        L = math.hypot(x1 - x0, y1 - y0)
        if L < 1:
            continue
        ux, uy = (x1 - x0) / L, (y1 - y0) / L
        E = 60
        long = LineString([(x0 - ux * E, y0 - uy * E), (x1 + ux * E, y1 + uy * E)])
        mid = g.interpolate(0.5, normalized=True)
        seg = [s for s in lines_of(long.intersection(pave_tx.buffer(0.05))) if s.distance(mid) < 0.5]
        if not seg:
            continue
        s = seg[0]
        # an extension never crosses another hold / boundary line (junctions with two OSM boundaries)
        oth = [h for j, h in holds0.items() if j != i and h.distance(s) < 0.3]
        if oth:
            cut = P(unary_union([h.buffer(0.3) for h in oth])).difference(r.geometry.buffer(0.5))
            seg = [q for q in lines_of(s.difference(cut)) if q.distance(mid) < 0.5]
            if not seg:
                continue
            s = seg[0]
        # keep original orientation (left_side convention)
        sc = list(s.coords)
        if (sc[-1][0] - sc[0][0]) * ux + (sc[-1][1] - sc[0][1]) * uy < 0:
            s = LineString(sc[::-1])
        if s.length > g.length + 0.5:
            ml.at[i, "geometry"] = s
            ml.at[i, "notes"] = (str(r.notes).replace("; extended to the pavement edge in the surfaces step", "")
                                 + f" Extended to the taxiway/apron pavement edge ({g.length/FT:.0f} -> {s.length/FT:.0f} ft).")[:250]
            ext_n += 1
        elif s.length < g.length - 0.5 and r.mark_type != "NON_MOVEMENT_BOUNDARY":
            pass  # never shorten
    edge_rows = []
    rw_touch = rw_fam.buffer(1.0)
    ap_touch = apr.buffer(1.0) if not apr.is_empty else Polygon()
    tsh_b = tsh.buffer(1.0) if not tsh.is_empty else Polygon()
    geoms, keys = list(cl.geometry), list(cl.key)
    sidx = gpd.GeoSeries(geoms, crs=tm).sindex

    def nearest_cl(pt):
        j = sidx.nearest(pt, return_all=False)[1][0]
        return keys[j], geoms[j]

    def ang(seg, ref, pt):
        d = ref.project(pt)
        p0 = ref.interpolate(max(d - 3, 0)); p1 = ref.interpolate(min(d + 3, ref.length))
        v1 = np.subtract(seg.coords[-1], seg.coords[0]); v2 = np.subtract(p1.coords[0], p0.coords[0])
        cth = abs(np.dot(v1, v2)) / (np.linalg.norm(v1) * np.linalg.norm(v2) + 1e-9)
        return math.degrees(math.acos(min(1, cth)))

    twy_u = P(twy.buffer(0.05).buffer(-0.05))
    for pg in polys(twy_u):
        rings = [LineString(pg.exterior.coords)] + [LineString(x.coords) for x in pg.interiors]
        for ring in rings:
            for piece in lines_of(ring.difference(rw_touch)):
                Lp = piece.length
                n = max(1, int(Lp // 4))
                runs = []
                for k in range(n):
                    sg = LineString([piece.interpolate(Lp * k / n), piece.interpolate(Lp * (k + 1) / n)])
                    m = sg.interpolate(0.5, normalized=True)
                    if not ap_touch.is_empty and ap_touch.contains(m):
                        _, ref = nearest_cl(m)
                        cls = "DASHED" if ang(sg, ref, m) < 35 else None
                    else:
                        cls = "SOLID"
                    if runs and runs[-1][0] == cls:
                        runs[-1][1].append(sg)
                    else:
                        runs.append([cls, [sg]])
                for cls, sgs in runs:
                    if cls is None:
                        continue
                    for ln in lines_of(linemerge(MultiLineString([list(s.coords) for s in sgs]))):
                        if ln.length < (6 if cls == "SOLID" else 15):
                            continue
                        ln = ln.simplify(0.3)
                        k, _ = nearest_cl(ln.interpolate(0.5, normalized=True))
                        k = "" if k.startswith("way/") or k.isdigit() else k
                        adj = "shoulder" if (not tsh_b.is_empty and tsh_b.intersects(ln)) else "unpaved ground"
                        if cls == "SOLID":
                            edge_rows.append(dict(mark_type="TWY_EDGE", feature_ref=k, color="YELLOW", width_in=6.0, style="DOUBLE_SOLID",
                                                  left_side="TAXIWAY", faa_ref="AC 150/5340-1M", src=f"Boundary of {icao}_Taxiways (step 3)",
                                                  src_date="", method="DERIVED_FROM_SURFACE", verified=0,
                                                  notes=f"Continuous taxiway edge (two 6 in yellow lines, 6 in apart) where the taxiway meets {adj}. Not drawn where the taxiway meets runway pavement.",
                                                  geometry=ln))
                        else:
                            edge_rows.append(dict(mark_type="TWY_EDGE_DASHED", feature_ref=k, color="YELLOW", width_in=6.0, style="DOUBLE_DASHED_15_25",
                                                  left_side="TAXIWAY", faa_ref="AC 150/5340-1M", src=f"Boundary of {icao}_Taxiways / {icao}_Ramps_Aprons (step 3)",
                                                  src_date="", method="DERIVED_FROM_SURFACE", verified=0,
                                                  notes="Dashed taxiway edge (two 6 in yellow dashed lines, 15 ft dashes / 25 ft gaps) where the taxiway runs alongside apron pavement. Mouths into the apron are left open.",
                                                  geometry=ln))
    if edge_rows:
        e = gpd.GeoDataFrame(edge_rows, geometry="geometry", crs=tm)
        ml = pd.concat([ml, e[ml.columns]], ignore_index=True)
    ml = gpd.GeoDataFrame(ml, geometry="geometry", crs=tm).to_crs(4326)
    p = f"{out}/{icao}_Marking_Lines.gpkg"
    if os.path.exists(p):
        os.remove(p)
    ml.to_file(p, layer=f"{icao}_Marking_Lines", driver="GPKG", geometry_type="LineString")

    nverts = lambda g: sum(len(q.exterior.coords) + sum(len(x.coords) for x in q.interiors) for q in polys(g))
    return dict(icao=icao, infill_m2=round(infill.area), twy_infill_m2=round(sum(x.area for x in twy_inf)),
                apron_infill_m2=round(sum(x.area for x in ap_inf)),
                taxiways=len(twy_rows), taxiway_m2=round(twy.area), taxiway_holes=sum(len(q.interiors) for q in polys(twy_u)),
                aprons=len(ap_rows), apron_m2=round(apr.area), rwy_sh=len(rs_rows), twy_sh=len(ts_rows),
                twy_sh_m2=round(tsh.area), holds_extended=ext_n,
                edges=sum(r["mark_type"] == "TWY_EDGE" for r in edge_rows), edges_dashed=sum(r["mark_type"] == "TWY_EDGE_DASHED" for r in edge_rows),
                vertices=dict(twy=nverts(twy), apr=nverts(apr), rsh=nverts(rsh), tsh=nverts(tsh)))


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("root"); ap.add_argument("--step2", required=True); ap.add_argument("--masks", required=True)
    ap.add_argument("--out", required=True); ap.add_argument("--icao", nargs="*", default=["KSTL", "KSUS", "1H0"])
    a = ap.parse_args()
    for i in a.icao:
        print(json.dumps(build(a.root, a.step2, a.masks, a.out, i)))
