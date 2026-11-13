"""Step 2: runway shoulders, taxiway shoulders and taxiway edge lines.

Usage: python3 build_shoulders_edges.py <Team_Boeing_STL dir> --out <dir>

Inputs (read-only): <ICAO>_Runways / _Runway_Ends / _Runway_Overruns_Stopways / _Marking_Lines,
_working/OSM/<ICAO>/<ICAO>_OSM_Taxiway_Draft_Polygons, _OSM_Taxiway_Centerlines, _OSM_Aprons.
Outputs: <ICAO>_Runway_Shoulders.gpkg (existing schema), KSTL_Taxiway_Shoulders.gpkg (new),
<ICAO>_Marking_Lines.gpkg with TWY_EDGE / TWY_EDGE_DASHED rows replaced.

Widths are imagery measurements (Esri World Imagery, transects every 25-30 m, 0.25 m steps,
paved/unpaved tone classifier) - see SHOULDER_* tables below. Surface precedence:
runway > overrun > taxiway > apron > runway shoulder > taxiway shoulder.
"""
import sys, os, math, argparse, datetime
import numpy as np
import shapely
import geopandas as gpd
import pandas as pd
from shapely.geometry import LineString, Polygon, MultiLineString, Point
from shapely.ops import unary_union, linemerge, nearest_points

FT = 0.3048
TODAY = datetime.date.today().isoformat()
IMG = "Esri World Imagery transects"

# --- runway shoulders: metres beyond the FAA edge, two-side average (cancels imagery offset) ---
SHOULDER_RWY = {
    "KSTL": {"06/24": 8.4, "11/29": 8.55, "12L/30R": 8.25, "12R/30L": 8.65},
    "KSUS": {},   # 08L/26R, 08R/26L measured 0-2 m: no shoulders
    "1H0": {},    # 16/34 measured none
}
RWY_PRIORITY = {"KSTL": ["12R/30L", "12L/30R", "11/29", "06/24"]}

# --- taxiway shoulders (KSTL only; KSUS/1H0 measured at nominal width -> none) ---
# Per-transect measurements (half-extent of paved surface from the OSM centreline, m) are in
# KSTL_taxiway_shoulder_transects.csv next to this script. Each OSM way takes the median of the
# transects lying on it; ways without >= MIN_SHOULDER_N transects get KSTL_TWY_DEFAULT.
TRANSECTS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "KSTL_taxiway_shoulder_transects.csv")
KSTL_TWY_HALF = 75 * FT / 2
KSTL_TWY_DEFAULT = 8.5        # m, = runway shoulder width; used for taxiways with < 2 transects
MIN_SHOULDER = 3.0            # m; narrower measured values treated as "no shoulder"
MIN_SHOULDER_N = 3


def tm_of(g):
    c = g.to_crs(4326).union_all().centroid
    return f"+proj=tmerc +lat_0={c.y} +lon_0={c.x} +k=1 +ellps=WGS84 +units=m +no_defs"


def rd(path):
    if not os.path.exists(path):
        return None
    d = gpd.read_file(path)
    return d if len(d) else None


def P(g):
    g = shapely.set_precision(shapely.make_valid(g), 0.01)
    if g.geom_type == "GeometryCollection":
        g = unary_union([x for x in g.geoms if x.geom_type in ("Polygon", "MultiPolygon")])
    return g


def polys(g):
    if g is None or g.is_empty:
        return []
    if g.geom_type == "Polygon":
        return [g]
    return [p for p in getattr(g, "geoms", []) if p.geom_type == "Polygon"]


def clean(g, min_w=1.0, min_area=20.0):
    """drop slivers: morphological opening by min_w/2 and tiny parts."""
    if g.is_empty:
        return g
    g = unary_union(polys(P(g)))
    if g.is_empty:
        return g
    o = shapely.intersection(g.buffer(-min_w / 2, join_style=2).buffer(min_w / 2, join_style=2), g, grid_size=0.01)
    out = [p for p in polys(P(o)) if p.area >= min_area]
    return unary_union(out) if out else Polygon()


def lines_of(g):
    if g.is_empty:
        return []
    if g.geom_type == "LineString":
        return [g]
    if g.geom_type == "MultiLineString":
        return list(g.geoms)
    if hasattr(g, "geoms"):
        r = []
        for x in g.geoms:
            r += lines_of(x)
        return r
    return []


def build(root, out, icao):
    A = f"{root}/St_Louis/Data/Culture/Airfields_Boeing/{icao}/Vectors"
    W = f"{root}/_working/OSM/{icao}"
    rw = gpd.read_file(f"{A}/{icao}_Runways.gpkg")
    ends = gpd.read_file(f"{A}/{icao}_Runway_Ends.gpkg")
    tm = tm_of(rw)
    rw_t = rw.to_crs(tm)
    ends_t = ends.to_crs(tm)
    paved_rw = rw_t[rw_t.surface != "TURF"]
    rw_u = paved_rw.geometry.union_all()
    ov = rd(f"{A}/{icao}_Runway_Overruns_Stopways.gpkg")
    ov_u = ov.to_crs(tm).geometry.union_all() if ov is not None else Polygon()
    dr = gpd.read_file(f"{W}/{icao}_OSM_Taxiway_Draft_Polygons.gpkg").to_crs(tm)
    dr_u = dr.geometry.union_all().buffer(0)
    ap = rd(f"{W}/{icao}_OSM_Aprons.gpkg")
    ap_u = ap.to_crs(tm).geometry.union_all().buffer(0) if ap is not None else Polygon()
    cl = gpd.read_file(f"{W}/{icao}_OSM_Taxiway_Centerlines.gpkg")
    cl = cl[cl.aeroway == "taxiway"].to_crs(tm)
    cl["key"] = [r if isinstance(r, str) and r else f"way/{o}" if not str(o).startswith("way/") else o
                 for r, o in zip(cl.ref, cl.osm_id)]

    # ---------------- runway shoulders ----------------
    rs_rows = []
    taken = Polygon()
    order = RWY_PRIORITY.get(icao, list(SHOULDER_RWY[icao]))
    rw_u, dr_u, ap_u = P(rw_u), P(dr_u), P(ap_u)
    hard = P(unary_union([rw_u, ov_u, dr_u, ap_u]))
    for rid in order:
        w = SHOULDER_RWY[icao].get(rid)
        if not w:
            continue
        r = paved_rw[paved_rw.rwy_id == rid].iloc[0]
        e = ends_t[ends_t.rwy_id == rid]
        p0, p1 = [np.array(g.coords[0]) for g in e.geometry]
        u = (p1 - p0) / np.linalg.norm(p1 - p0)
        n = np.array([-u[1], u[0]])
        half = r.width_ft * FT / 2
        for side, sgn in (("L", 1), ("R", -1)):
            a, b = half * sgn, (half + w) * sgn
            strip = Polygon([p0 + n * a, p1 + n * a, p1 + n * b, p0 + n * b])
            g = clean(strip.difference(hard).difference(taken))
            g = P(g)
            if g.is_empty:
                continue
            # side named by compass direction of the outward normal
            nv = n * sgn
            ang = (math.degrees(math.atan2(nv[0], nv[1])) + 360) % 360
            comp = ["N", "NE", "E", "SE", "S", "SW", "W", "NW"][int((ang + 22.5) // 45) % 8]
            for pg in polys(g):
                rs_rows.append(dict(rwy_id=rid, side=comp, width_ft=round(w / FT), surface="ASPH",
                                    src=IMG, src_date=TODAY, method="IMAGERY_MEASURED+FAA_EDGE", verified=0,
                                    notes=(f"Paved shoulder {w:.2f} m ({w/FT:.0f} ft) beyond the FAA runway edge, measured from imagery "
                                           "(mean of both sides). Cut by runway, taxiway and apron pavement. Surface assumed asphalt from image tone."),
                                    geometry=pg))
            taken = P(taken.union(g))
    rs_u = taken

    # ---------------- taxiway shoulders (KSTL) ----------------
    ts_rows = []
    if icao == "KSTL":
        tr = pd.read_csv(TRANSECTS).dropna(subset=["half_extent_m"])
        tr_geo = gpd.GeoSeries([LineString([(r.lon_a, r.lat_a), (r.lon_b, r.lat_b)]) for r in tr.itertuples()], crs=4326).to_crs(tm)
        way_vals = {}
        for r, g in zip(tr.itertuples(), tr_geo):
            mid = g.interpolate(0.5, normalized=True)
            dd = cl.geometry.distance(mid)
            w_i = dd.idxmin()
            if dd[w_i] < 3:
                way_vals.setdefault(cl.loc[w_i, "osm_id"], []).extend(float(x) for x in str(r.half_extent_m).split())
        bands = []
        for oid, k, g in zip(cl.osm_id, cl.key, cl.geometry):
            v = way_vals.get(oid, [])
            if len(v) >= MIN_SHOULDER_N:
                sm = float(np.median(v)) - KSTL_TWY_HALF
                s, how = (round(sm * 2) / 2 if sm >= MIN_SHOULDER else 0.0), f"measured, {len(v)} transects"
            else:
                s, how = KSTL_TWY_DEFAULT, "not measured - KSTL default"
            if s <= 0:
                continue
            near = dr_u.intersection(g.buffer(KSTL_TWY_HALF + 25, cap_style=2))
            band = near.buffer(s, join_style=1).intersection(g.buffer(KSTL_TWY_HALF + s + 25, cap_style=2))
            bands.append((s, k, how, band, oid))
        bands.sort(key=lambda x: -x[0])          # wider shoulder wins at junctions
        hard2 = P(unary_union([hard, rs_u]))
        tk = Polygon()
        for s, k, how, band, oid in bands:
            g = clean(P(band).difference(hard2).difference(tk))
            if g.is_empty:
                continue
            for pg in polys(g):
                ts_rows.append(dict(twy_id="" if k.startswith("way/") else k, width_ft=round(s / FT), surface="ASPH",
                                    src=f"{IMG}; OpenStreetMap (ODbL) {oid}",
                                    src_date=TODAY, method="IMAGERY_MEASURED" if how.startswith("measured") else "KSTL_DEFAULT",
                                    verified=0,
                                    notes=(f"Taxiway shoulder {s:.1f} m ({s/FT:.0f} ft) beyond the 75 ft taxiway edge ({how}"
                                           "). Provisional: rebuilt from final taxiway surfaces in step 3."),
                                    geometry=pg))
            tk = P(tk.union(g))
    ts_u = unary_union([r["geometry"] for r in ts_rows]) if ts_rows else Polygon()

    # ---------------- taxiway edge lines ----------------
    # boundary of taxiway draft surface, minus runway / overrun contact; apron contact -> dashed if
    # parallel to the taxiway, dropped if it is the mouth across the taxiway.
    edge_rows = []
    rw_touch = unary_union([rw_u, ov_u]).buffer(1.0)
    ap_touch = ap_u.buffer(1.5) if not ap_u.is_empty else Polygon()
    cl_u = unary_union(list(cl.geometry))
    keys = list(cl.key)
    geoms = list(cl.geometry)
    sidx = gpd.GeoSeries(geoms, crs=tm).sindex

    def nearest_cl(pt):
        i = sidx.nearest(pt, return_all=False)[1][0]
        return keys[i], geoms[i]

    def dir_angle(line_seg, ref_line, pt):
        d = ref_line.project(pt)
        a = ref_line.interpolate(max(d - 3, 0)); b = ref_line.interpolate(min(d + 3, ref_line.length))
        v1 = np.subtract(line_seg.coords[-1], line_seg.coords[0]); v2 = np.subtract(b.coords[0], a.coords[0])
        c = abs(np.dot(v1, v2)) / (np.linalg.norm(v1) * np.linalg.norm(v2) + 1e-9)
        return math.degrees(math.acos(min(1, c)))

    for pg in polys(dr_u):
        rings = [LineString(pg.exterior.coords)] + [LineString(i.coords) for i in pg.interiors]
        for ring in rings:
            # orient so the taxiway is on the left: exterior CCW, interiors CW
            for piece in lines_of(ring.difference(rw_touch)):
                # split into ~4 m chunks, classify, then re-merge runs of the same class
                L = piece.length
                n = max(1, int(L // 4))
                cls_runs = []
                for i in range(n):
                    seg = LineString([piece.interpolate(L * i / n), piece.interpolate(L * (i + 1) / n)])
                    mid = seg.interpolate(0.5, normalized=True)
                    if not ap_touch.is_empty and ap_touch.contains(mid):
                        k, ref = nearest_cl(mid)
                        c = "DASHED" if dir_angle(seg, ref, mid) < 35 else None
                    else:
                        c = "SOLID"
                    if cls_runs and cls_runs[-1][0] == c:
                        cls_runs[-1][1].append(seg)
                    else:
                        cls_runs.append([c, [seg]])
                for c, segs in cls_runs:
                    if c is None:
                        continue
                    g = linemerge(MultiLineString([list(s.coords) for s in segs]))
                    for ln in lines_of(g):
                        if ln.length < (6 if c == "SOLID" else 15):
                            continue
                        ln = ln.simplify(0.3)
                        k, _ = nearest_cl(ln.interpolate(0.5, normalized=True))
                        adj = "shoulder" if ts_u.buffer(1).intersects(ln) else "unpaved"
                        if c == "SOLID":
                            edge_rows.append(dict(mark_type="TWY_EDGE", feature_ref="" if k.startswith("way/") else k,
                                                  color="YELLOW", width_in=6.0, style="DOUBLE_SOLID", left_side="TAXIWAY",
                                                  faa_ref="AC 150/5340-1M", src=f"Boundary of {icao}_OSM_Taxiway_Draft_Polygons",
                                                  src_date="", method="DERIVED_FROM_SURFACE", verified=0,
                                                  notes=(f"Continuous taxiway edge (two 6 in yellow lines, 6 in apart) where the taxiway meets {adj}. "
                                                         "Not drawn where the taxiway meets runway pavement. Provisional until step 3 surfaces.")
                                                  , geometry=ln))
                        else:
                            edge_rows.append(dict(mark_type="TWY_EDGE_DASHED", feature_ref="" if k.startswith("way/") else k,
                                                  color="YELLOW", width_in=6.0, style="DOUBLE_DASHED_15_25", left_side="TAXIWAY",
                                                  faa_ref="AC 150/5340-1M", src=f"Boundary of {icao}_OSM_Taxiway_Draft_Polygons; {icao}_OSM_Aprons",
                                                  src_date="", method="DERIVED_FROM_SURFACE", verified=0,
                                                  notes=("Dashed taxiway edge (two 6 in yellow dashed lines, 15 ft dashes / 25 ft gaps) where the taxiway "
                                                         "runs alongside apron pavement. Mouths where the taxiway enters the apron are left open. Provisional."),
                                                  geometry=ln))

    os.makedirs(out, exist_ok=True)
    # runway shoulders (existing schema; empty file kept for airports without shoulders)
    rs_cols = ["rwy_id", "side", "width_ft", "surface", "src", "src_date", "method", "verified", "notes"]
    rs = gpd.GeoDataFrame(rs_rows, columns=rs_cols + ["geometry"], geometry="geometry", crs=tm) \
        .dissolve(by=["rwy_id", "side"], aggfunc="first", as_index=False).explode(index_parts=False)[rs_cols + ["geometry"]] \
        .to_crs(4326) if rs_rows else \
        gpd.GeoDataFrame({c: pd.Series(dtype="object") for c in rs_cols}, geometry=gpd.GeoSeries([], crs=4326))
    p = f"{out}/{icao}_Runway_Shoulders.gpkg"
    if os.path.exists(p):
        os.remove(p)
    rs.to_file(p, layer=f"{icao}_Runway_Shoulders", driver="GPKG", geometry_type="Polygon")

    if ts_rows:
        ts = gpd.GeoDataFrame(ts_rows, geometry="geometry", crs=tm)
        # merge touching pieces of the same taxiway / width / method so one shoulder = one polygon
        key = ["twy_id", "width_ft", "method"]
        ts = ts.dissolve(by=key, aggfunc="first", as_index=False).explode(index_parts=False)
        ts["geometry"] = [clean(P(g.simplify(0.2)).difference(hard2)) for g in ts.geometry]
        ts = ts[~ts.geometry.is_empty].explode(index_parts=False)
        ts = ts[ts.geometry.area >= 20].to_crs(4326)[[c for c in ts_rows[0] if c != "geometry"] + ["geometry"]]
        p = f"{out}/{icao}_Taxiway_Shoulders.gpkg"
        if os.path.exists(p):
            os.remove(p)
        ts.to_file(p, layer=f"{icao}_Taxiway_Shoulders", driver="GPKG", geometry_type="Polygon")

    # marking lines: replace any previous TWY_EDGE* rows
    ml_path = f"{A}/{icao}_Marking_Lines.gpkg"
    ml = gpd.read_file(ml_path)
    ml = ml[~ml.mark_type.isin(["TWY_EDGE", "TWY_EDGE_DASHED"])]
    if edge_rows:
        e = gpd.GeoDataFrame(edge_rows, geometry="geometry", crs=tm).to_crs(4326)
        ml = pd.concat([ml, e[ml.columns]], ignore_index=True)
    ml = gpd.GeoDataFrame(ml, geometry="geometry", crs=4326)
    p = f"{out}/{icao}_Marking_Lines.gpkg"
    if os.path.exists(p):
        os.remove(p)
    ml.to_file(p, layer=f"{icao}_Marking_Lines", driver="GPKG", geometry_type="LineString")

    return dict(icao=icao, rwy_shoulders=len(rs), rwy_sh_m2=round(rs_u.area),
                twy_shoulders=len(ts) if ts_rows else 0, twy_sh_m2=round(ts_u.area),
                edges=sum(r["mark_type"] == "TWY_EDGE" for r in edge_rows),
                edges_dashed=sum(r["mark_type"] == "TWY_EDGE_DASHED" for r in edge_rows),
                edge_km=round(sum(r["geometry"].length for r in edge_rows) / 1000, 2))


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("root")
    ap.add_argument("--out", required=True)
    ap.add_argument("--icao", nargs="*", default=["KSTL", "KSUS", "1H0"])
    a = ap.parse_args()
    for i in a.icao:
        print(build(a.root, a.out, i))
