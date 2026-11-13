"""
Typed marking LINES (advisor feedback, Nov 2026): one LineString layer per airfield,
    St_Louis/Data/Culture/Airfields_Boeing/<ICAO>/Vectors/<ICAO>_Marking_Lines.gpkg

mark_type values
  RWY_CENTERLINE        white, dashed 120/80 ft, 36/18/12 in (precision/non-precision/visual)  - FAA geometry
  RWY_EDGE              white side stripe, solid, 36 in (>=100 ft wide) else 18 in; precision rwys - FAA geometry
  RWY_END               physical end of runway pavement, full width (geometric boundary)          - FAA geometry
  RWY_THRESHOLD         landing threshold where displaced (painted 10 ft white threshold bar)    - FAA geometry
  TWY_CENTERLINE        yellow 6 in solid (taxilanes: TAXILANE_CENTERLINE), runway pavement cut out - OSM
  HOLD_RUNWAY           runway holding position (4 yellow lines, dashed side toward runway)      - OSM / generated
  HOLD_LAHSO            land-and-hold-short line across a runway                                  - OSM
  HOLD_ILS              ILS critical-area holding position ("ladder")                            - OSM
  HOLD_INTERMEDIATE     taxiway/taxiway intermediate holding position (single dashed line)       - OSM
  NON_MOVEMENT_BOUNDARY 1 solid + 1 dashed yellow line, solid side toward the non-movement area   - OSM

Orientation convention (field `left_side`): walking the line from its first to last vertex, `left_side`
names what lies on your left - RUNWAY for holds (so the dashed lines go on the left), MOVEMENT for the
non-movement boundary (dashed side). Hold-line length = taxiway width at that spot (first pass); extend to
the full paved width once the taxiway/apron surfaces exist (step 3).

    python3 build_marking_lines.py <Team_Boeing_STL dir> [--out <dir>]
"""
import math, sys
from pathlib import Path
import numpy as np
import pandas as pd
import geopandas as gpd
from shapely.geometry import LineString, Point, MultiLineString
from shapely.ops import unary_union, nearest_points

FT = 0.3048
args = [a for a in sys.argv[1:] if not a.startswith("--")]
ROOT = Path(args[0])
OUT = Path(sys.argv[sys.argv.index("--out") + 1]) if "--out" in sys.argv else ROOT
AF = ROOT / "St_Louis" / "Data" / "Culture" / "Airfields_Boeing"
OSM = ROOT / "_working" / "OSM"
REF = "AC 150/5340-1M"

# taxiway widths measured on imagery 2026-10-06 (same rule as the draft taxiway surfaces)
TWY_W = {"KSTL": lambda d: 75, "KSUS": lambda d: 50 if d < 700 else 35, "1H0": lambda d: 35}
MAIN = {"KSTL": "12R/30L", "KSUS": "08R/26L", "1H0": "16/34"}
# fallback runway-hold distance from runway CL (ft) when OSM gives no runway holds for that runway
HOLD_DIST_DEFAULT = {"08R/26L": 250, "08L/26R": 200}
CL_W_IN = {"PIR": 36, "NPI": 18, "BSC": 12}
FIELDS = ["mark_type", "feature_ref", "color", "width_in", "style", "left_side", "faa_ref",
          "src", "src_date", "method", "verified", "notes"]


def tm_of(gdf):
    c = gdf.union_all().centroid
    return f"+proj=tmerc +lat_0={c.y} +lon_0={c.x} +k=1 +ellps=WGS84 +units=m +no_defs"


def explode_lines(g):
    if g.is_empty:
        return []
    if g.geom_type == "LineString":
        return [g]
    return [p for p in getattr(g, "geoms", []) if p.geom_type == "LineString" and not p.is_empty]


def perp_line(center, direction, half_len_m):
    ux, uy = direction
    n = math.hypot(ux, uy)
    vx, vy = -uy / n, ux / n
    return LineString([(center.x - vx * half_len_m, center.y - vy * half_len_m),
                       (center.x + vx * half_len_m, center.y + vy * half_len_m)])


def tangent_at(line, pt):
    d = line.project(pt)
    a = line.interpolate(max(0, d - 2))
    b = line.interpolate(min(line.length, d + 2))
    return (b.x - a.x, b.y - a.y)


def orient_left(line, target_pt):
    """reverse the line if needed so target_pt lies to the left of its direction"""
    (x0, y0), (x1, y1) = line.coords[0], line.coords[-1]
    cross = (x1 - x0) * (target_pt.y - y0) - (y1 - y0) * (target_pt.x - x0)
    return line if cross > 0 else LineString(list(line.coords)[::-1])


def build(icao):
    V = AF / icao / "Vectors"
    rw = gpd.read_file(V / f"{icao}_Runways.gpkg")
    tm = tm_of(rw)
    rw = rw.to_crs(tm)
    ends = gpd.read_file(V / f"{icao}_Runway_Ends.gpkg").to_crs(tm)
    thr = gpd.read_file(V / f"{icao}_Runway_Thresholds.gpkg").to_crs(tm)
    tw = gpd.read_file(OSM / icao / f"{icao}_OSM_Taxiway_Centerlines.gpkg").to_crs(tm)
    hp_path = OSM / icao / f"{icao}_OSM_Holding_Positions.gpkg"
    hp = gpd.read_file(hp_path).to_crs(tm) if hp_path.exists() else None
    ap_path = OSM / icao / f"{icao}_OSM_Aprons.gpkg"
    ap = gpd.read_file(ap_path).to_crs(tm).union_all() if ap_path.exists() else None
    paved_rw = rw[~rw.surface.isin(["TURF"])]
    rw_union = paved_rw.union_all()
    all_rw_union = rw.union_all()
    rows, log = [], []

    def add(mtype, ref, geom, color, width_in, style, method, src, note="", left="", verified=0):
        rows.append(dict(mark_type=mtype, feature_ref=ref, color=color, width_in=width_in, style=style,
                         left_side=left, faa_ref=REF, src=src, src_date="", method=method, verified=verified,
                         notes=note, geometry=geom))

    # ---------------- runways (FAA geometry)
    cls = {}
    for _, r in rw.iterrows():
        e = ends[ends.rwy_id == r.rwy_id].reset_index(drop=True)
        a, b = e.iloc[0], e.iloc[1]
        pa, pb = a.geometry, b.geometry
        L = pa.distance(pb)
        u = ((pb.x - pa.x) / L, (pb.y - pa.y) / L)
        W = r.width_ft * FT
        mk = [x for x in (a.marking, b.marking) if x]
        best = "PIR" if "PIR" in mk else "NPI" if "NPI" in mk else ("BSC" if r.surface != "TURF" else None)
        cls[r.rwy_id] = dict(a=a, b=b, L=L, u=u, W=W, poly=r.geometry, best=best,
                             cl=LineString([pa, pb]))
        # physical ends - geometric boundary of runway pavement (painted only where a bar exists)
        for end in (a, b):
            add("RWY_END", f"{r.rwy_id}:{end.end_id}", perp_line(end.geometry, u, W / 2), "", 0, "BOUNDARY",
                "SURVEYED", "FAA ADIP runway end",
                "Physical end of full-strength runway pavement. Painted only where a runway threshold bar "
                "exists (e.g. ends adjoining blast pads) - confirm Boeing's meaning of 'end line'.", verified=1)
            disp = end.disp_thr_ft or 0
            if disp:
                t = thr[thr.end_id == end.end_id].geometry.iloc[0]
                add("RWY_THRESHOLD", f"{r.rwy_id}:{end.end_id}", perp_line(t, u, W / 2), "WHITE", 120, "SOLID",
                    "SURVEYED", "FAA ADIP displaced threshold",
                    f"Displaced landing threshold ({disp} ft from runway end); painted 10 ft threshold bar.",
                    verified=1)
        if best is None:
            continue  # turf - no paint
        # centerline: between the designation blocks (same rule as Runway_Markings polygons)
        def cl_start(end):
            disp = (end.disp_thr_ft or 0) * FT
            return disp + ((190 + 60 + 40) if end.marking in ("PIR", "NPI") else (20 + 60 + 40)) * FT
        s0, s1 = cl_start(a), L - cl_start(b)
        g = LineString([(pa.x + u[0] * s0, pa.y + u[1] * s0), (pa.x + u[0] * s1, pa.y + u[1] * s1)])
        add("RWY_CENTERLINE", r.rwy_id, g, "WHITE", CL_W_IN[best], "DASHED_120_80", "FAA_STD_NOMINAL",
            "Generated from FAA runway ends",
            "Painted extent between designation blocks; stripes 120 ft with ~80 ft gaps (see Runway_Markings).")
        if best == "PIR":
            sw = (3.0 if r.width_ft >= 100 else 1.5) * FT
            v = (-u[1], u[0])
            for side in (1, -1):
                off = side * (W / 2 - sw / 2)
                g = LineString([(pa.x + v[0] * off, pa.y + v[1] * off), (pb.x + v[0] * off, pb.y + v[1] * off)])
                add("RWY_EDGE", r.rwy_id, g, "WHITE", round(sw / FT * 12), "SOLID", "FAA_STD_NOMINAL",
                    "Generated from FAA runway polygon",
                    "Side stripe centred so its outer edge is on the marked runway edge (= shoulder boundary).")

    # interrupt secondary-runway centerlines/edges where they cross a more important runway
    rank = {k: (2 if c["best"] == "PIR" else 1 if c["best"] == "NPI" else 0, c["L"]) for k, c in cls.items()}
    fixed = []
    for r in rows:
        if r["mark_type"] in ("RWY_CENTERLINE", "RWY_EDGE"):
            g = r["geometry"]
            for oid, c in cls.items():
                if oid != r["feature_ref"] and rank[oid] > rank[r["feature_ref"]] and c["poly"].intersects(g):
                    g = g.difference(c["poly"])
                    r["notes"] += f" Interrupted at RWY {oid}."
            for part in explode_lines(g):
                if part.length > 1:
                    fixed.append({**r, "geometry": part})
        else:
            fixed.append(r)
    rows = fixed

    # ---------------- taxiway centerlines (OSM), runway pavement removed
    main_line = cls[MAIN[icao]]["cl"]
    for _, t in tw.iterrows():
        kind = "TAXILANE_CENTERLINE" if t.aeroway == "taxilane" else "TWY_CENTERLINE"
        for part in explode_lines(t.geometry.difference(rw_union)):
            if part.length < 3:
                continue
            add(kind, t.ref or "", part, "YELLOW", 6, "SOLID", "OSM", f"OpenStreetMap (ODbL) {t.osm_id}",
                "Cut at runway pavement. Lead-on/lead-off lines that continue onto runways at exits, and "
                "enhanced centerline dashes near hold lines, not included.")

    # ---------------- holds
    tw_l = tw[tw.aeroway == "taxiway"]

    def nearest_twy(pt, maxd=30):
        d = tw_l.distance(pt)
        if len(d) == 0 or d.min() > maxd:
            return None
        return tw_l.loc[d.idxmin()]

    def hold_line(pt, twy, kind_label):
        on = nearest_points(twy.geometry, pt)[0]
        w = TWY_W[icao](twy.geometry.distance(main_line) / FT) * FT
        return perp_line(on, tangent_at(twy.geometry, on), w / 2)

    def nearest_rwy(pt):
        return min(cls.values(), key=lambda c: c["cl"].distance(pt))

    def across_runway(on, host, prot):
        """Hold painted ON a runway: parallel to the protected runway, spanning the host runway width."""
        if prot is None:
            return perp_line(on, host["u"], host["W"] / 2)
        u, hu = prot["u"], host["u"]
        sin_a = abs(u[0] * hu[1] - u[1] * hu[0])
        half = (host["W"] / 2) / max(sin_a, 0.5)
        g = LineString([(on.x - u[0] * half, on.y - u[1] * half), (on.x + u[0] * half, on.y + u[1] * half)])
        return orient_left(g, nearest_points(prot["cl"], on)[0])

    def parallel_hold(on, twy_geom, c, w):
        """Runway/ILS holds are painted parallel to the protected runway and across the full pavement
        (imagery check 2026-11-05). Length here = taxiway crossing width along the runway direction;
        extended to the real pavement edge once surfaces exist."""
        tx, ty = tangent_at(twy_geom, on)
        n = math.hypot(tx, ty)
        sin_a = abs((tx * c["u"][1] - ty * c["u"][0]) / n)
        if sin_a < 0.5:  # taxiway runs alongside the runway (< 30 deg): paint goes straight across the taxiway
            return perp_line(on, (tx, ty), w / 2)
        half = (w / 2) / sin_a
        u = c["u"]
        return LineString([(on.x - u[0] * half, on.y - u[1] * half), (on.x + u[0] * half, on.y + u[1] * half)])

    osm_runway_holds = []
    type_map = {"runway": "HOLD_RUNWAY", "": "HOLD_RUNWAY", "ILS": "HOLD_ILS", "LAHSO": "HOLD_LAHSO",
                "intermediate": "HOLD_INTERMEDIATE", "movement": "NON_MOVEMENT_BOUNDARY"}
    style_map = {"HOLD_RUNWAY": ("HOLD_4LINE", 12), "HOLD_ILS": ("ILS_LADDER", 12), "HOLD_LAHSO": ("HOLD_4LINE", 12),
                 "HOLD_INTERMEDIATE": ("DASHED_SINGLE", 6), "NON_MOVEMENT_BOUNDARY": ("SOLID_DASHED_PAIR", 6)}
    skipped = 0
    if hp is not None:
        for _, h in hp.iterrows():
            mt = type_map.get(h["holding_position:type"], "HOLD_RUNWAY")
            pt = h.geometry
            src = f"OpenStreetMap (ODbL) {h.osm_id}"
            if mt == "HOLD_RUNWAY" and rw_union.contains(pt):
                # hold point ON a runway = runway-to-runway holding position across that runway,
                # dashed side toward the crossing runway it protects
                host = [k for k, v in cls.items() if v["poly"].contains(pt)][0]
                c = cls[host]
                on = nearest_points(c["cl"], pt)[0]
                others = [v for k, v in cls.items() if k != host]
                prot = min(others, key=lambda v: v["cl"].distance(pt)) if others else None
                g = across_runway(on, c, prot)
                add(mt, host, g, "YELLOW", 12, "HOLD_4LINE", "OSM_POSITION+STD_GEOMETRY", src,
                    "Runway-to-runway holding position painted across this runway; dashed side faces the "
                    "intersecting runway.", "RUNWAY")
                continue
            if mt == "HOLD_LAHSO":
                c = nearest_rwy(pt)
                host = [k for k, v in cls.items() if v is c][0]
                on = nearest_points(c["cl"], pt)[0]
                others = [v for k, v in cls.items() if k != host]
                prot = min(others, key=lambda v: v["cl"].distance(pt)) if others else None
                g = across_runway(on, c, prot)
                add(mt, host, g, "YELLOW", 12, "HOLD_4LINE", "OSM_POSITION+STD_GEOMETRY", src,
                    "LAHSO hold-short line across this runway, parallel to the runway it protects; dashed side "
                    "faces the protected runway.", "RUNWAY")
                continue
            twy = nearest_twy(pt)
            if twy is None:
                skipped += 1
                log.append(f"  skipped OSM hold {h.osm_id} ({mt}): no taxiway centerline within 30 m")
                continue
            g = hold_line(pt, twy, mt)
            left = ""
            if mt in ("HOLD_RUNWAY", "HOLD_ILS"):
                c = nearest_rwy(pt)
                on = nearest_points(twy.geometry, pt)[0]
                w = TWY_W[icao](twy.geometry.distance(main_line) / FT) * FT
                g = parallel_hold(on, twy.geometry, c, w)
            if mt in ("HOLD_RUNWAY", "HOLD_ILS", "HOLD_INTERMEDIATE"):
                c = nearest_rwy(pt)
                g = orient_left(g, nearest_points(c["cl"], pt)[0])
                left = "RUNWAY" if mt != "HOLD_INTERMEDIATE" else ""
                if mt == "HOLD_RUNWAY":
                    osm_runway_holds.append((pt, c))
            elif mt == "NON_MOVEMENT_BOUNDARY" and ap is not None:
                # painted along the apron edge (imagery 2026-11-05): orient with the nearest apron boundary
                on = nearest_points(twy.geometry, pt)[0]
                edge = ap.boundary
                if edge.distance(on) < 40:
                    q = nearest_points(edge, on)[0]
                    seg = None
                    for part in getattr(edge, "geoms", [edge]):
                        if part.distance(q) < 0.5:
                            seg = part
                            break
                    if seg is not None:
                        ex, ey = tangent_at(seg, q)
                        tx, ty = tangent_at(twy.geometry, on)
                        sin_a = abs((tx * ey - ty * ex) / (math.hypot(tx, ty) * math.hypot(ex, ey)))
                        if sin_a >= 0.5:
                            w = TWY_W[icao](twy.geometry.distance(main_line) / FT) * FT
                            half = (w / 2) / sin_a
                            m = math.hypot(ex, ey)
                            g = LineString([(on.x - ex / m * half, on.y - ey / m * half),
                                            (on.x + ex / m * half, on.y + ey / m * half)])
                # dashed side toward the movement area = side NOT inside an apron
                mid = g.interpolate(0.5, normalized=True)
                tx, ty = tangent_at(twy.geometry, mid)
                n = math.hypot(tx, ty)
                probe = Point(mid.x + tx / n * 10, mid.y + ty / n * 10)
                movement_pt = Point(mid.x - tx / n * 10, mid.y - ty / n * 10) if ap.contains(probe) else probe
                g = orient_left(g, movement_pt)
                left = "MOVEMENT"
            st, wi = style_map[mt]
            add(mt, twy.ref or "", g, "YELLOW", wi, st, "OSM_POSITION+STD_GEOMETRY", src,
                (f"Position from OSM; parallel to the protected runway across the taxiway "
                 f"({TWY_W[icao](twy.geometry.distance(main_line) / FT)} ft wide); extended to the pavement edge in "
                 "the surfaces step.") if mt in ("HOLD_RUNWAY", "HOLD_ILS") else
                (f"Position from OSM; drawn across the taxiway ({TWY_W[icao](twy.geometry.distance(main_line) / FT)} ft)."),
                left)

    # ---------------- gap-fill runway holds where a taxiway reaches a runway and OSM has none
    gen = 0
    for rid, c in cls.items():
        if c["best"] is None:
            continue
        near = [p.distance(c["cl"]) / FT for p, cc in osm_runway_holds if cc is c]
        D = float(np.median(near)) if near else HOLD_DIST_DEFAULT.get(rid, 250)
        basis = (f"median of {len(near)} OSM holds on this runway" if near else "AC 150/5300-13B default")
        for _, t in tw_l.iterrows():
            g = t.geometry
            if g.distance(c["cl"]) > D * FT:
                continue
            n = max(2, int(g.length / 0.5))
            pts = [g.interpolate(i / n, normalized=True) for i in range(n + 1)]
            dist = np.array([c["cl"].distance(p) for p in pts]) / FT
            for i in range(n):
                if (dist[i] - D) * (dist[i + 1] - D) <= 0 and dist[i] != dist[i + 1]:
                    p = pts[i]
                    if all_rw_union.contains(p):
                        continue
                    # skip if any OSM hold (any type) or an already generated one is within 45 m
                    if hp is not None and len(hp) and hp.distance(p).min() < 45:
                        continue
                    if any(r["mark_type"] == "HOLD_RUNWAY" and r["geometry"].distance(p) < 45 for r in rows):
                        continue
                    # ignore taxiways running roughly parallel to the runway (no hold there)
                    tx, ty = tangent_at(g, p)
                    ang = abs(math.degrees(math.atan2(tx * c["u"][1] - ty * c["u"][0], tx * c["u"][0] + ty * c["u"][1])))
                    ang = min(ang, 180 - ang)
                    if ang < 20:
                        continue
                    w = TWY_W[icao](g.distance(main_line) / FT) * FT
                    hl = orient_left(parallel_hold(p, g, c, w), nearest_points(c["cl"], p)[0])
                    add("HOLD_RUNWAY", t.ref or "", hl, "YELLOW", 12, "HOLD_4LINE", "FAA_STD_NOMINAL",
                        f"Generated at {D:.0f} ft from RWY {rid} CL ({basis}); taxiway {t.osm_id}",
                        "No OSM hold here - position is nominal. VERIFY ON IMAGERY.", "RUNWAY")
                    gen += 1
        log.append(f"  RWY {rid}: hold distance {D:.0f} ft ({basis})")

    # merge pieces that are one painted line (junction duplicates): same type, near-parallel (<15 deg),
    # laterally within 6 m and touching/close (<12 m). LAHSO absorbs a coincident runway-to-runway hold.
    def direction(g):
        (x0, y0), (x1, y1) = g.coords[0], g.coords[-1]
        n = math.hypot(x1 - x0, y1 - y0)
        return ((x1 - x0) / n, (y1 - y0) / n)

    lahso = [r["geometry"] for r in rows if r["mark_type"] == "HOLD_LAHSO"]
    before = len(rows)
    rows = [r for r in rows if not (r["mark_type"] == "HOLD_RUNWAY" and "Runway-to-runway" in r["notes"]
                                    and any(r["geometry"].distance(l) < 15 for l in lahso))]
    dropped = before - len(rows)
    mergeable = ("HOLD_RUNWAY", "HOLD_ILS", "NON_MOVEMENT_BOUNDARY", "HOLD_LAHSO")
    idx = [i for i, r in enumerate(rows) if r["mark_type"] in mergeable]
    used, merged, nmerged = set(), [], 0
    for i in idx:
        if i in used:
            continue
        group, changed = [i], True
        while changed:
            changed = False
            for j in idx:
                if j in used or j in group or rows[j]["mark_type"] != rows[i]["mark_type"]:
                    continue
                for k in group:
                    gk, gj = rows[k]["geometry"], rows[j]["geometry"]
                    dk, dj = direction(gk), direction(gj)
                    if abs(dk[0] * dj[1] - dk[1] * dj[0]) > math.sin(math.radians(15)):
                        continue
                    ck, cj = gk.centroid, gj.centroid
                    lat = abs(-(cj.x - ck.x) * dk[1] + (cj.y - ck.y) * dk[0])
                    if lat < 6 and gj.distance(gk) < 12:
                        group.append(j)
                        changed = True
                        break
        used.update(group)
        if len(group) == 1:
            merged.append(rows[i])
            continue
        d0 = direction(rows[group[0]]["geometry"])
        dirs = [direction(rows[k]["geometry"]) for k in group]
        dirs = [d if d[0] * d0[0] + d[1] * d0[1] >= 0 else (-d[0], -d[1]) for d in dirs]
        ux, uy = np.mean([d[0] for d in dirs]), np.mean([d[1] for d in dirs])
        n = math.hypot(ux, uy)
        ux, uy = ux / n, uy / n
        o = rows[group[0]]["geometry"].centroid
        pts = [(x - o.x, y - o.y) for k in group for x, y in rows[k]["geometry"].coords]
        s_ = [px * ux + py * uy for px, py in pts]
        t_ = float(np.mean([-px * uy + py * ux for px, py in pts]))
        vx, vy = -uy, ux
        g = LineString([(o.x + ux * min(s_) + vx * t_, o.y + uy * min(s_) + vy * t_),
                        (o.x + ux * max(s_) + vx * t_, o.y + uy * max(s_) + vy * t_)])
        base = dict(rows[group[0]])
        # keep the left-side convention of the first piece
        g0 = rows[group[0]]["geometry"]
        if (g.coords[-1][0] - g.coords[0][0]) * d0[0] + (g.coords[-1][1] - g.coords[0][1]) * d0[1] < 0:
            g = LineString(list(g.coords)[::-1])
        base["geometry"] = g
        base["src"] = "; ".join(sorted({rows[k]["src"] for k in group}))
        base["notes"] = base["notes"] + f" Merged from {len(group)} pieces of one painted line."
        merged.append(base)
        nmerged += len(group) - 1
    rows = [r for i, r in enumerate(rows) if i not in used] + merged
    log.append(f"  merged {nmerged} duplicate pieces at junctions; dropped {dropped} runway holds duplicated by LAHSO")

    out = gpd.GeoDataFrame(pd.DataFrame(rows)[FIELDS], geometry=[r["geometry"] for r in rows], crs=tm).to_crs(4326)
    out["width_in"] = out["width_in"].astype("float64")
    out["verified"] = out["verified"].astype("int32")
    p = OUT / "St_Louis" / "Data" / "Culture" / "Airfields_Boeing" / icao / "Vectors" / f"{icao}_Marking_Lines.gpkg"
    p.parent.mkdir(parents=True, exist_ok=True)
    if p.exists():
        p.unlink()
    out.to_file(p, layer=p.stem, driver="GPKG", engine="pyogrio", geometry_type="LineString")
    log.insert(0, f"{icao}: {len(out)} lines  " + str(out.mark_type.value_counts().to_dict()) +
               f"  | generated runway holds: {gen}, OSM holds skipped: {skipped}")
    return out, log


if __name__ == "__main__":
    for icao in ("KSTL", "KSUS", "1H0"):
        _, log = build(icao)
        print("\n".join(log))
