"""
Refines generated layers with OSM-mapped fixture positions (staged by fetch_osm_aeroways.py).

    python3 apply_osm_refinements.py <Team_Boeing_STL dir>        (needs geopandas)

1. PAPI (KSTL, 1H0): along-runway station taken from the OSM papi node; FAA standard lateral layout kept
   (inboard unit 50 ft from edge, 30 ft spacing). KSUS has no OSM PAPIs -> unchanged (nominal).
2. KSTL runway edge lights: OSM 'rwe' nodes used as fixtures; gaps > 250 ft filled at <= 200 ft spacing
   on the per-side median OSM offset. Colours recomputed (caution zone, displaced area, inset at crossings).
3. KSTL Taxiway_Lighting: seeded from OSM 'txe' nodes (blue edge lights), tagged with nearest taxiway ref.
4. _working/OSM/<ICAO>/<ICAO>_OSM_Taxiway_Draft_Polygons.gpkg rebuilt: taxilanes dropped, per-airport widths
   measured on imagery, dissolved, and runway pavement + aprons clipped out.
Every changed feature: method starts with OSM_, verified = 0, src cites the OSM node.
"""
import math, sys
from pathlib import Path
import numpy as np
import pandas as pd
import geopandas as gpd
from shapely.geometry import Point, LineString
from shapely.ops import unary_union

FT = 0.3048
ROOT = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).resolve().parents[2]
AF = ROOT / "St_Louis" / "Data" / "Culture" / "Airfields_Boeing"  # <ICAO>/Vectors/*.gpkg
OSM = ROOT / "_working" / "OSM"
# measured on Esri World Imagery 2026-10-06 (twy B KSTL 75 ft; twy A KSUS 50 ft; twy F KSUS 35 ft; 1H0 35 ft)
TWY_WIDTH_FT = {"KSTL": lambda d_main_ft: 75, "KSUS": lambda d_main_ft: 50 if d_main_ft < 700 else 35,
                "1H0": lambda d_main_ft: 35}
MAIN_RWY = {"KSTL": "12R/30L", "KSUS": "08R/26L", "1H0": "16/34"}
OSM_SRC = "OpenStreetMap (ODbL) {}"


def vec(icao, layer):
    return AF / icao / "Vectors" / f"{icao}_{layer}.gpkg"


def read(p):
    return gpd.read_file(p) if Path(p).exists() else None


def save(gdf, path, geom_type):
    path = Path(path)
    if path.exists():
        path.unlink()
    gdf.to_file(path, layer=path.stem, driver="GPKG", engine="pyogrio", geometry_type=geom_type)


def local_tm(gdf):
    c = gdf.union_all().centroid
    return f"+proj=tmerc +lat_0={c.y} +lon_0={c.x} +k=1 +ellps=WGS84 +units=m +no_defs"


class RFrame:
    """s (ft) from end E toward the opposite end, t (ft) positive to the left of a pilot moving +s."""

    def __init__(self, e, o):
        self.o = np.array([e.x, e.y])
        u = np.array([o.x - e.x, o.y - e.y])
        self.L = np.linalg.norm(u) / FT
        self.u = u / np.linalg.norm(u)
        self.v = np.array([-self.u[1], self.u[0]])

    def st(self, p):
        d = np.array([p.x, p.y]) - self.o
        return d @ self.u / FT, d @ self.v / FT

    def pt(self, s, t):
        return Point(*(self.o + (s * self.u + t * self.v) * FT))


def runway_info(icao, tm):
    rw = gpd.read_file(vec(icao, "Runways")).to_crs(tm)
    ends = gpd.read_file(vec(icao, "Runway_Ends")).to_crs(tm)
    info = {}
    for _, r in rw.iterrows():
        e2 = ends[ends.rwy_id == r.rwy_id].reset_index(drop=True)
        a, b = e2.iloc[0], e2.iloc[1]
        info[r.rwy_id] = dict(W=r.width_ft, L=r.length_ft, poly=r.geometry, a=a, b=b,
                              fA=RFrame(a.geometry, b.geometry), fB=RFrame(b.geometry, a.geometry),
                              instrument=any(x in ("PIR", "NPI") or y for x, y in
                                             ((a.marking, a.ils_type), (b.marking, b.ils_type))),
                              edge=r.edge_light)
    return info, rw


# ---------------------------------------------------------------- 1. PAPI
def refine_papi(icao, tm, info, nv, log):
    gsi_path = vec(icao, "Glideslope_Indicators")
    gsi = gpd.read_file(gsi_path)
    papi = nv[nv.navigationaid == "papi"] if nv is not None else nv
    if papi is None or len(papi) == 0:
        log.append(f"{icao}: no OSM PAPI nodes - PAPI left nominal")
        return
    gs_tm = gsi.to_crs(tm)
    out = gsi.copy()
    papi = papi.to_crs(tm)
    for _, p in papi.iterrows():
        best = None
        for rid, R in info.items():
            for end, fr, other in ((R["a"], R["fA"], R["b"]), (R["b"], R["fB"], R["a"])):
                v = (end.vgsi or "").upper()
                if not v.startswith("P"):
                    continue
                disp = end.disp_thr_ft or 0
                s, t = fr.st(p.geometry)
                s -= disp
                side_ok = (t > 0) == v.endswith("L")
                if 0 < s < 3000 and abs(t) < 600 and side_ok and (best is None or s < best[2]):
                    best = (rid, end.end_id, s, t, fr, disp, v)
        if best is None:
            log.append(f"{icao}: OSM papi {p.osm_id} not matched to a PAPI runway end")
            continue
        rid, eid, s, t, fr, disp, v = best
        W = info[rid]["W"]
        side = 1 if v.endswith("L") else -1
        idx = out.index[(out.end_id == eid) & (out.vgsi == v)]
        old = gs_tm.loc[idx[0]].station_ft
        for k, i in enumerate(sorted(idx, key=lambda j: out.loc[j, "unit"])):
            q = fr.pt(disp + s, side * (W / 2 + 50 + 30 * k))
            out.loc[i, "geometry"] = gpd.GeoSeries([q], crs=tm).to_crs(4326).iloc[0]
            out.loc[i, "station_ft"] = round(s, 1)
            out.loc[i, "method"] = "OSM_STATION+FAA_STD_LAYOUT"
            out.loc[i, "src"] = OSM_SRC.format(p.osm_id) + "; lateral layout AC 150/5340-30J"
            out.loc[i, "verified"] = 0
            out.loc[i, "notes"] = (f"Station from OSM-mapped PAPI ({s:.0f} ft past threshold; nominal TCH/tan(GPA) "
                                   f"gave {old:.0f} ft). OSM node lateral {abs(t):.0f} ft from CL. Units keep std "
                                   "spacing (inboard 50 ft from edge, 30 ft apart) - confirm boxes on imagery.")
        log.append(f"{icao} RWY {eid} {v}: station {old:.0f} -> {s:.0f} ft (OSM {p.osm_id})")
    save(out, gsi_path, "Point")


# ---------------------------------------------------------------- 2. KSTL edge lights
def edge_colors(R, s):
    L, instr = R["L"], R["instrument"]
    cz = min(2000, L / 2) if instr else 0
    dA, dB = R["a"].disp_thr_ft or 0, R["b"].disp_thr_ft or 0

    def col(rem, in_disp):
        if in_disp:
            return "RED"
        if cz and rem <= cz:
            return "YELLOW"
        return "WHITE"
    return col(L - s, s < dA), col(s, (L - s) < dB)


def refine_edges(icao, tm, info, nv, log):
    rl_path = vec(icao, "Runway_Lighting")
    rl = gpd.read_file(rl_path)
    rwe = nv[nv.navigationaid == "rwe"].copy() if nv is not None else None
    if rwe is None or len(rwe) == 0:
        log.append(f"{icao}: no OSM runway edge lights - edge lights stay generated")
        return
    rwe_tm = rwe.to_crs(tm)
    keep = rl[rl.light_type != "EDGE"].copy()
    old_edges = rl[rl.light_type == "EDGE"]
    tmpl = old_edges.iloc[0]
    new_rows, used = [], set()
    all_polys = {k: v["poly"] for k, v in info.items()}
    for rid, R in info.items():
        fA, W, L = R["fA"], R["W"], R["L"]
        for side in (1, -1):
            pts = []
            for i, p in rwe_tm.iterrows():
                if i in used:
                    continue
                s, t = fA.st(p.geometry)
                lat = side * t - W / 2
                if -2 <= s <= L + 2 and -3 <= lat <= 45:  # 45: lights on an old/wider edge line (12R/30L)
                    pts.append((s, lat, i))
            pts.sort()
            for _, _, i in pts:
                used.add(i)
            med = float(np.median([p[1] for p in pts])) if pts else 10.0
            stations = [(s, lat, rwe.loc[i, "osm_id"]) for s, lat, i in pts]
            # gap fill
            anchors = [(0.0, None, None)] + stations + [(float(L), None, None)]
            fills = []
            for (s0, _, _), (s1, _, _) in zip(anchors, anchors[1:]):
                if s1 - s0 > 250:
                    n = math.ceil((s1 - s0) / 200)
                    for k in range(1, n):
                        fills.append((s0 + (s1 - s0) * k / n, med, None))
            for s, lat, oid in stations + fills:
                q = fA.pt(s, side * (W / 2 + lat))
                ca, cb = edge_colors(R, s)
                inset = any(q.within(g) for o, g in all_polys.items())
                row = tmpl.to_dict()
                row.update({"rwy_id": rid, "light_type": "EDGE", "fixture": "INSET" if inset else "ELEVATED",
                            "dir_a": R["a"].end_id, "color_a": ca, "dir_b": R["b"].end_id, "color_b": cb,
                            "station_ft": round(s, 1), "verified": 0,
                            "method": "OSM" if oid else "FAA_STD_GAPFILL",
                            "src": OSM_SRC.format(oid) if oid else "Generated (gap fill between OSM fixtures)",
                            "notes": (f"OSM-mapped fixture, {lat:.1f} ft outside pavement edge." if oid else
                                      f"Gap > 250 ft between OSM fixtures; filled at <= 200 ft spacing, "
                                      f"{med:.1f} ft outside edge (median of OSM on this side)."),
                            "geometry": gpd.GeoSeries([q], crs=tm).to_crs(4326).iloc[0]})
                new_rows.append(row)
            if med > 20:  # edge-light line is outboard of the marked edge: keep threshold/end groups in line
                shift = med - 10.0
                for j, lr in keep.iterrows():
                    if lr.rwy_id != rid or lr.light_type not in ("THRESHOLD", "THRESHOLD_END", "END"):
                        continue
                    q = gpd.GeoSeries([lr.geometry], crs=4326).to_crs(tm).iloc[0]
                    ss, tt = fA.st(q)
                    if side * tt >= W / 2 + 5:
                        nq = fA.pt(ss, tt + side * shift)
                        keep.loc[j, "geometry"] = gpd.GeoSeries([nq], crs=tm).to_crs(4326).iloc[0]
                        keep.loc[j, "notes"] = (str(lr.notes) + f" Shifted {shift:.0f} ft outboard to stay in line with "
                                                "OSM-mapped edge lights.").strip()
                log.append(f"{icao} {rid}: edge-light line {med:.0f} ft outside marked edge -> outboard threshold/end "
                           f"lights on that side shifted {shift:.0f} ft")
            log.append(f"{icao} {rid} side {'L' if side > 0 else 'R'} (of {R['a'].end_id}): "
                       f"{len(stations)} OSM + {len(fills)} gap-fill, median offset {med:.1f} ft")
    unused = len(rwe) - len(used)
    log.append(f"{icao}: edge lights {len(old_edges)} generated -> {len(new_rows)} "
               f"({len(used)} OSM, {unused} OSM rwe not near a runway edge - ignored)")
    out = pd.concat([keep, gpd.GeoDataFrame(new_rows, crs=4326)], ignore_index=True)
    save(gpd.GeoDataFrame(out, geometry="geometry", crs=4326), rl_path, "Point")


# ---------------------------------------------------------------- 3. taxiway lights
def seed_taxiway_lights(icao, tm, info, nv, tw, log):
    path = vec(icao, "Taxiway_Lighting")
    base = gpd.read_file(path)
    txe = nv[nv.navigationaid == "txe"] if nv is not None else None
    if txe is None or len(txe) == 0:
        log.append(f"{icao}: no OSM taxiway lights")
        return
    t_tm = txe.to_crs(tm)
    rw_union = unary_union([R["poly"] for R in info.values()])
    twr = tw[tw.ref != ""].to_crs(tm) if tw is not None else None
    rows = []
    for (i, p), q in zip(txe.iterrows(), t_tm.geometry):
        ref = ""
        if twr is not None and len(twr):
            d = twr.distance(q)
            if d.min() < 80 * FT:
                ref = twr.loc[d.idxmin(), "ref"]
        rows.append({"twy_id": ref, "light_type": "EDGE", "color": "BLUE",
                     "fixture": "INSET" if q.within(rw_union) else "ELEVATED",
                     "src": OSM_SRC.format(p.osm_id), "src_date": "", "method": "OSM", "verified": 0,
                     "notes": "OSM navigationaid=txe. Coverage may be incomplete - check imagery.",
                     "geometry": p.geometry})
    cols = list(base.columns)
    out = gpd.GeoDataFrame(rows, crs=4326)[cols]
    save(out, path, "Point")
    log.append(f"{icao}: Taxiway_Lighting seeded with {len(out)} OSM edge lights "
               f"({(out.twy_id != '').mean():.0%} tagged with a taxiway ref, {(out.fixture == 'INSET').sum()} on runway pavement)")


# ---------------------------------------------------------------- 4. draft taxiway polygons
def rebuild_drafts(icao, tm, info, tw, log):
    if tw is None or len(tw) == 0:
        return
    t = tw[tw.aeroway == "taxiway"].to_crs(tm)
    main = info[MAIN_RWY[icao]]["poly"].centroid
    main_line = LineString([info[MAIN_RWY[icao]]["a"].geometry, info[MAIN_RWY[icao]]["b"].geometry])
    bufs = []
    for _, r in t.iterrows():
        d_main = r.geometry.distance(main_line) / FT
        w = TWY_WIDTH_FT[icao](d_main)
        bufs.append((r.geometry.buffer(w * FT / 2, 8), w))
    surf = unary_union([b for b, _ in bufs])
    rw = unary_union([R["poly"] for R in info.values()])
    ap = read(OSM / icao / f"{icao}_OSM_Aprons.gpkg")
    cut = rw if ap is None or len(ap) == 0 else unary_union([rw, ap.to_crs(tm).union_all()])
    clean = surf.difference(cut)
    parts = [g for g in getattr(clean, "geoms", [clean]) if g.geom_type == "Polygon" and g.area > 5]
    widths = sorted({w for _, w in bufs})
    out = gpd.GeoDataFrame({"width_rule_ft": [", ".join(map(str, widths))] * len(parts),
                            "method": ["OSM_BUFFERED_CLIPPED"] * len(parts), "verified": [0] * len(parts),
                            "notes": ["Dissolved OSM taxiway centrelines buffered to imagery-measured width; runway "
                                      "pavement and OSM aprons removed. Junction fillets are approximate."] * len(parts)},
                           geometry=parts, crs=tm).to_crs(4326)
    path = OSM / icao / f"{icao}_OSM_Taxiway_Draft_Polygons.gpkg"
    before = read(path)
    save(out, path, "Polygon")
    log.append(f"{icao}: draft taxiway surface rebuilt - {len(parts)} polygons, {clean.area / 4046.86:.0f} acres "
               f"(was {before.to_crs(tm).union_all().area / 4046.86:.0f} acres incl. runway/apron overlap), widths {widths} ft")


def main():
    log = []
    for icao in ("KSTL", "KSUS", "1H0"):
        rw = gpd.read_file(vec(icao, "Runways"))
        tm = local_tm(rw)
        info, _ = runway_info(icao, tm)
        nv = read(OSM / icao / f"{icao}_OSM_Navaid_Points.gpkg")
        tw = read(OSM / icao / f"{icao}_OSM_Taxiway_Centerlines.gpkg")
        refine_papi(icao, tm, info, nv, log)
        if icao == "KSTL":
            refine_edges(icao, tm, info, nv, log)
            seed_taxiway_lights(icao, tm, info, nv, tw, log)
        rebuild_drafts(icao, tm, info, tw, log)
    print("\n".join(log))
    (Path(__file__).resolve().parent / "osm_refinement_log.txt").write_text("\n".join(log) + "\n")


if __name__ == "__main__":
    main()
