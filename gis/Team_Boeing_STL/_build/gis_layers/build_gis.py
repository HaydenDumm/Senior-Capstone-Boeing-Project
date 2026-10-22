"""
Team Boeing - St. Louis gaming area GIS builder.

Builds the Boeing-spec folder tree and per-airfield GeoPackages (one layer per
file, single geometry type, EPSG:4326) for KSTL, KSUS and 1H0.

Data sources
  * FAA ADIP public API (getAirportDetails, NASR cycle effective 2026-10-01):
    surveyed runway pavement polygons, runway ends, displaced thresholds,
    elevations, lighting/approach flags, ILS antenna positions.
  * FAA AC 150/5340-30J (lighting), AC 150/5340-1M (markings),
    FAA Order JO 6850.2C (approach lighting) for generated layouts.

Generated (FAA_STD_NOMINAL) features follow the standard's pattern from the
surveyed threshold positions; they are NOT surveyed fixture positions and are
written with verified=0 so they get checked against imagery.
"""
import json, math, sys
from pathlib import Path

import geopandas as gpd
import pandas as pd
from pyproj import Transformer
from shapely import wkt
from shapely.geometry import Point, LineString, Polygon, box
from shapely.ops import transform, unary_union

FT = 0.3048
NM = 1852.0
SRC_DIR = Path(__file__).parent
ARGS = [a for a in sys.argv[1:] if not a.startswith("--")]
FORCE = "--force" in sys.argv
# default: _build/ lives inside Team_Boeing_STL/, so write next to it
OUT = Path(ARGS[0]) if ARGS else SRC_DIR.parent.parent

PROJECT = "Team_Boeing_STL"
GAMING = "St_Louis"

AIRFIELDS = {  # folder name -> (ADIP locId, fidelity)
    "KSTL": ("STL", "HIGH"),
    "KSUS": ("SUS", "MEDIUM"),
    "1H0": ("1H0", "MEDIUM"),
}

ADIP = json.loads((SRC_DIR / "adip.json").read_text())
ADIP_SRC = "FAA ADIP getAirportDetails"

to_utm = to_wgs = None  # set per airfield by set_local_tm()


def set_local_tm(lon, lat):
    """Local Transverse Mercator (k=1) centred on the airfield: scale error < 1e-6 within the field,
    so feet laid out in the plane are true ground feet."""
    global to_utm, to_wgs
    tm = f"+proj=tmerc +lat_0={lat} +lon_0={lon} +k=1 +x_0=0 +y_0=0 +ellps=WGS84 +units=m +no_defs"
    to_utm = Transformer.from_crs("EPSG:4326", tm, always_xy=True).transform
    to_wgs = Transformer.from_crs(tm, "EPSG:4326", always_xy=True).transform

# --------------------------------------------------------------------------
# Schemas: field -> dtype ('str' | 'int' | 'float')
COMMON = {"src": "str", "src_date": "str", "method": "str", "verified": "int", "notes": "str"}

SCHEMAS = {
    # ---- surfaces
    "Runways": ("Polygon", {"rwy_id": "str", "length_ft": "int", "width_ft": "int", "surface": "str",
                            "treatment": "str", "condition": "str", "pcn": "str", "edge_light": "str",
                            "config": "str", "fidelity": "str"}),
    "Runway_Centerlines": ("LineString", {"rwy_id": "str", "length_ft": "int", "true_hdg": "float"}),
    "Runway_Ends": ("Point", {"rwy_id": "str", "end_id": "str", "elev_ft": "float", "true_hdg": "float",
                              "tdz_elev_ft": "float", "marking": "str", "marking_cond": "str", "als": "str",
                              "vgsi": "str", "vgsi_angle": "float", "tch_ft": "float", "cl_lights": "str",
                              "tdz_lights": "str", "reil": "str", "rvr": "str", "ils_type": "str",
                              "disp_thr_ft": "int", "tora_ft": "int", "toda_ft": "int", "asda_ft": "int",
                              "lda_ft": "int", "rh_traffic": "str"}),
    "Runway_Thresholds": ("Point", {"rwy_id": "str", "end_id": "str", "displaced": "int",
                                    "disp_thr_ft": "int", "elev_ft": "float"}),
    "Runway_Shoulders": ("Polygon", {"rwy_id": "str", "side": "str", "width_ft": "float", "surface": "str"}),
    "Runway_Overruns_Stopways": ("Polygon", {"rwy_id": "str", "end_id": "str", "kind": "str",
                                             "length_ft": "float", "width_ft": "float", "surface": "str"}),
    "Taxiways": ("Polygon", {"twy_id": "str", "width_ft": "float", "surface": "str", "movement_area": "int"}),
    "Ramps_Aprons": ("Polygon", {"name": "str", "surface": "str", "movement_area": "int"}),
    "Airfield_Boundary": ("Polygon", {"name": "str"}),
    # ---- markings
    "Runway_Markings": ("Polygon", {"rwy_id": "str", "end_id": "str", "mark_type": "str", "color": "str",
                                    "length_ft": "float", "width_ft": "float", "faa_ref": "str"}),
    "Runway_Designations": ("Point", {"rwy_id": "str", "end_id": "str", "text": "str", "height_ft": "float",
                                      "rotation_deg": "float", "faa_ref": "str"}),
    "Taxiway_Markings": ("LineString", {"twy_id": "str", "mark_type": "str", "color": "str", "width_in": "float",
                                        "style": "str", "faa_ref": "str"}),
    # ---- lighting
    "Runway_Lighting": ("Point", {"rwy_id": "str", "light_type": "str", "intensity": "str", "fixture": "str",
                                  "dir_a": "str", "color_a": "str", "dir_b": "str", "color_b": "str",
                                  "station_ft": "float", "faa_ref": "str"}),
    "Approach_Lighting": ("Point", {"rwy_id": "str", "end_id": "str", "als_type": "str", "element": "str",
                                    "station_ft": "float", "lateral_ft": "float", "n_lights": "int",
                                    "color": "str", "flashing": "int", "fixture": "str", "rotation_deg": "float",
                                    "faa_ref": "str"}),
    "Glideslope_Indicators": ("Point", {"rwy_id": "str", "end_id": "str", "vgsi": "str", "unit": "int",
                                        "angle_deg": "float", "tch_ft": "float", "station_ft": "float",
                                        "rotation_deg": "float", "faa_ref": "str"}),
    "Taxiway_Lighting": ("Point", {"twy_id": "str", "light_type": "str", "color": "str", "fixture": "str"}),
    "Rotating_Beacon": ("Point", {"lens_color": "str", "flash_seq": "str", "schedule": "str",
                                  "mount": "str", "height_ft": "float"}),
    "Apron_Floodlights": ("Point", {"apron": "str", "pole_height_ft": "float", "n_heads": "int"}),
    # ---- signs / other
    "Airfield_Signs": ("Point", {"sign_type": "str", "legend": "str", "size": "int", "lighted": "int",
                                 "rotation_deg": "float", "faces": "int"}),
    "Arresting_Gear": ("LineString", {"rwy_id": "str", "gear_type": "str", "dist_from_thr_ft": "float"}),
    "Navaids": ("Point", {"navaid_id": "str", "kind": "str", "rwy_end": "str", "elev_ft": "float",
                          "freq": "str"}),
    "Airport_Reference_Point": ("Point", {"loc_id": "str", "icao": "str", "name": "str", "elev_ft": "float",
                                          "beacon": "str", "mag_var": "str", "nasr_effective": "str"}),
}

# Layers only produced where the fidelity calls for them
HIGH_ONLY = {"Apron_Floodlights", "Arresting_Gear"}

GROUPS = {
    "Surfaces": ["Runways", "Runway_Centerlines", "Runway_Ends", "Runway_Thresholds", "Runway_Shoulders",
                 "Runway_Overruns_Stopways", "Taxiways", "Ramps_Aprons", "Airfield_Boundary"],
    "Markings": ["Runway_Markings", "Runway_Designations", "Taxiway_Markings"],
    "Lighting": ["Runway_Lighting", "Approach_Lighting", "Glideslope_Indicators", "Taxiway_Lighting",
                 "Rotating_Beacon", "Apron_Floodlights"],
    "Signs_Other": ["Airfield_Signs", "Arresting_Gear", "Navaids", "Airport_Reference_Point"],
}

DTYPES = {"str": "object", "int": "Int64", "float": "float64"}


def write_layer(path: Path, layer: str, geom_type: str, rows: list):
    fields = {**SCHEMAS[layer][1], **COMMON}
    df = pd.DataFrame(rows, columns=list(fields) + ["geometry"]) if rows else \
        pd.DataFrame({k: pd.Series(dtype=DTYPES[v]) for k, v in fields.items()})
    for k, v in fields.items():
        if v == "int":
            df[k] = pd.array(df[k], dtype="Int32")
        elif v == "float":
            df[k] = pd.to_numeric(df[k], errors="coerce").astype("float64")
        else:
            df[k] = df[k].astype("object")
    geoms = [r["geometry"] for r in rows] if rows else []
    gdf = gpd.GeoDataFrame(df.drop(columns=["geometry"], errors="ignore"), geometry=geoms, crs="EPSG:4326")
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists() and not FORCE:
        print(f"SKIP (exists, use --force to overwrite and lose edits): {path.name}")
        return
    if path.exists():
        path.unlink()
    gdf.to_file(path, layer=path.stem, driver="GPKG", engine="pyogrio", geometry_type=geom_type)


# --------------------------------------------------------------------------
# Runway frame helpers (all math in a local Transverse Mercator plane, metres)
class Frame:
    """Origin at a point on the runway, s along runway toward far end (ft), t to the LEFT of a pilot
    travelling +s (ft)."""

    def __init__(self, origin_xy, toward_xy):
        ox, oy = origin_xy
        dx, dy = toward_xy[0] - ox, toward_xy[1] - oy
        n = math.hypot(dx, dy)
        self.o = (ox, oy)
        self.u = (dx / n, dy / n)
        self.v = (-self.u[1], self.u[0])

    def pt(self, s_ft, t_ft=0.0):
        s, t = s_ft * FT, t_ft * FT
        return (self.o[0] + s * self.u[0] + t * self.v[0], self.o[1] + s * self.u[1] + t * self.v[1])

    def rect(self, s0, s1, t0, t1):
        return Polygon([self.pt(s0, t0), self.pt(s1, t0), self.pt(s1, t1), self.pt(s0, t1)])

    @property
    def bearing(self):  # grid bearing of +s in UTM (deg, clockwise from grid north)
        return math.degrees(math.atan2(self.u[0], self.u[1])) % 360


def w(g):
    """UTM shapely geometry -> WGS84"""
    return transform(to_wgs, g)


def xy(lon, lat):
    return to_utm(lon, lat)


def wkt_poly(s):
    g = wkt.loads(s.split(";", 1)[1])
    return Polygon([(x, y) for x, y, *_ in g.exterior.coords])


def num(x):
    return None if x is None else x


# Standards tables -----------------------------------------------------------
THR_STRIPES = {60: 4, 75: 6, 100: 8, 150: 12, 200: 16}             # AC 150/5340-1M
AIM_WIDTH = {60: 12, 75: 15, 100: 20, 150: 30, 200: 30}
AIM_GAUGE_HALF = {60: 18, 75: 18, 100: 24, 150: 36, 200: 36}       # half of inner-edge spacing
CL_WIDTH_IN = {"PIR": 36, "NPI": 18, "BSC": 12}
# Calibrated 2026-10-06 against OSM-mapped KSTL fixtures (rwe median 10.7 ft from edge; rwt ~6 ft outside
# threshold) - both within AC 150/5340-30J limits (2-10 ft).
EDGE_OFF_FT = 10
THR_SETBACK_FT = 6
REF_MARK = "AC 150/5340-1M"
REF_LGT = "AC 150/5340-30J"
REF_ALS = "FAA Order JO 6850.2C"


def nominal(note=""):
    return {"src": "Generated", "src_date": "", "method": "FAA_STD_NOMINAL", "verified": 0, "notes": note}


def build_airfield(icao, loc, fidelity, vec_dir: Path, catalog: list):
    a = ADIP[loc]
    set_local_tm(a["arpLongitude"], a["arpLatitude"])
    eff = a["effectiveDate"][:10]
    surveyed = {"src": ADIP_SRC, "src_date": eff, "method": "SURVEYED", "verified": 1, "notes": ""}
    L = {k: [] for k in SCHEMAS}

    L["Airport_Reference_Point"].append({
        "loc_id": loc, "icao": a.get("icaoId") or "", "name": a["name"], "elev_ft": a["elevation"],
        "beacon": a.get("beaconLensColor", ""), "mag_var": a.get("magneticVariation", ""),
        "nasr_effective": eff, **surveyed,
        "notes": "ARP position from NASR (ESTIMATED determination method for KSTL)" if loc == "STL" else "",
        "geometry": Point(a["arpLongitude"], a["arpLatitude"])})

    rw_polys = {r["runwayIdentifier"]: wkt_poly(r["surface"]) for r in a["runways"]}
    rw_utm = {k: transform(to_utm, v) for k, v in rw_polys.items()}

    for r in a["runways"]:
        rid = r["runwayIdentifier"]
        base, recip = r["ends"]
        b_xy, r_xy = xy(base["longitude"], base["latitude"]), xy(recip["longitude"], recip["latitude"])
        Lft = r["length"]
        W = r["width"]
        paved = r["surfaceType"] not in ("TURF", "GRAVEL", "DIRT", "WATER")
        lighted = bool(r.get("edgeLightIntensity"))
        instrument = any(e.get("markingType") in ("PIR", "NPI") or e.get("ilsType") for e in (base, recip))
        hdg = base.get("trueHeading")

        # configuration
        cfg = []
        for oid, op in rw_utm.items():
            if oid == rid:
                continue
            if op.intersects(rw_utm[rid]):
                cfg.append("INTERSECTING")
            ob = [x for x in a["runways"] if x["runwayIdentifier"] == oid][0]["ends"][0].get("trueHeading")
            if hdg is not None and ob is not None and min(abs(hdg - ob) % 180, 180 - abs(hdg - ob) % 180) < 5:
                cfg.append("PARALLEL")
        config = ";".join(sorted(set(cfg))) or "SINGLE"

        L["Runways"].append({"rwy_id": rid, "length_ft": Lft, "width_ft": W, "surface": r["surfaceType"],
                             "treatment": r.get("surfaceTreatment", ""), "condition": r.get("surfaceCondition", ""),
                             "pcn": r.get("pcn", ""), "edge_light": r.get("edgeLightIntensity", "") or "NONE",
                             "config": config, "fidelity": fidelity, **surveyed,
                             "geometry": rw_polys[rid]})
        L["Runway_Centerlines"].append({"rwy_id": rid, "length_ft": Lft, "true_hdg": hdg, **surveyed,
                                        "geometry": LineString([(base["longitude"], base["latitude"]),
                                                                (recip["longitude"], recip["latitude"])])})

        # Per-end features ---------------------------------------------------
        geo_len_ft = math.dist(b_xy, r_xy) / FT
        ends = [(base, b_xy, r_xy), (recip, r_xy, b_xy)]
        thr_s = {}  # end_id -> landing threshold distance from that end (ft)
        for e, e_xy, far_xy in ends:
            eid = e["runwayEndId"]
            disp = e.get("displacedThresholdLength") or 0
            thr_s[eid] = disp
            L["Runway_Ends"].append({
                "rwy_id": rid, "end_id": eid, "elev_ft": e.get("elevation"), "true_hdg": e.get("trueHeading"),
                "tdz_elev_ft": e.get("tdzElevation"), "marking": e.get("markingType", ""),
                "marking_cond": e.get("markingCondition", ""), "als": e.get("approachLightingSystem", ""),
                "vgsi": e.get("vgsi", ""), "vgsi_angle": e.get("visualGlidePathAngle"),
                "tch_ft": e.get("thresholdHeight"), "cl_lights": e.get("centerlineLightFlag", ""),
                "tdz_lights": e.get("touchdownLightFlag", ""), "reil": e.get("reilFlag", ""),
                "rvr": e.get("rvr", ""), "ils_type": e.get("ilsType", ""), "disp_thr_ft": disp,
                "tora_ft": e.get("tora"), "toda_ft": e.get("toda"), "asda_ft": e.get("asda"),
                "lda_ft": e.get("lda"), "rh_traffic": e.get("rightHandTrafficFlag", ""), **surveyed,
                "geometry": Point(e["longitude"], e["latitude"])})
            if disp:
                thr_pt = Point(e["displacedThresholdLongitude"], e["displacedThresholdLatitude"])
                thr_elev = e.get("displacedThresholdElevation")
            else:
                thr_pt = Point(e["longitude"], e["latitude"])
                thr_elev = e.get("elevation")
            L["Runway_Thresholds"].append({"rwy_id": rid, "end_id": eid, "displaced": int(bool(disp)),
                                           "disp_thr_ft": disp, "elev_ft": thr_elev, **surveyed, "geometry": thr_pt})
            for key, kind in (("gs", "ILS_GLIDESLOPE"), ("loc", "ILS_LOCALIZER")):
                ils = e.get("ils") or {}
                if ils.get(key):
                    c = ils[key]
                    L["Navaids"].append({"navaid_id": ils["id"], "kind": kind, "rwy_end": eid, "elev_ft": c[2],
                                         "freq": "", **surveyed,
                                         "notes": f"CAT {ils.get('cat', '')}; antenna/shelter site for 3D model",
                                         "geometry": Point(c[0], c[1])})

        if not paved:
            continue  # turf: no markings / no lights in NASR

        fA = Frame(b_xy, r_xy)  # s from base end toward recip end
        idA, idB = base["runwayEndId"], recip["runwayEndId"]

        def frame_for(e_id):
            return fA if e_id == idA else Frame(r_xy, b_xy)

        # ---------------- RUNWAY LIGHTING (AC 150/5340-30J) -----------------
        if lighted:
            inten = {"HIGH": "HIRL", "MED": "MIRL", "LOW": "LIRL"}.get(r["edgeLightIntensity"], r["edgeLightIntensity"])
            off = W / 2 + EDGE_OFF_FT  # AC: 2-10 ft outside full-strength pavement edge
            n = math.ceil(Lft / 200)
            sp = Lft / n
            cz = min(2000, Lft / 2) if instrument else 0
            dA, dB = thr_s[idA], thr_s[idB]
            for k in range(1, n):
                s = k * sp

                def col(dist_remaining, in_disp):
                    if in_disp:
                        return "RED"
                    if cz and dist_remaining <= cz:
                        return "YELLOW"
                    return "WHITE"

                # direction A travels +s (landing on idA); displaced area of A is s < dA
                ca = col(Lft - s, s < dA)
                cb = col(s, (Lft - s) < dB)
                for side in (1, -1):
                    p = fA.pt(s, side * off)
                    inset = any(Point(p).within(g) for oid, g in rw_utm.items() if oid != rid)
                    L["Runway_Lighting"].append({
                        "rwy_id": rid, "light_type": "EDGE", "intensity": inten,
                        "fixture": "INSET" if inset else "ELEVATED", "dir_a": idA, "color_a": ca, "dir_b": idB,
                        "color_b": cb, "station_ft": round(s, 1), "faa_ref": REF_LGT + " 2.3.1",
                        **nominal(f"200 ft max spacing, evenly spaced; {EDGE_OFF_FT} ft outside pavement edge. "
                                  "Lights inside another runway set INSET. Verify vs imagery."),
                        "geometry": w(Point(p))})

            # threshold & end lights per end
            for e, _, _ in ends:
                eid = e["runwayEndId"]
                fr = frame_for(eid)
                disp = thr_s[eid]
                als = e.get("approachLightingSystem", "") or ""
                instr = e.get("markingType") in ("PIR", "NPI") or bool(e.get("ilsType"))
                if als.startswith("ALSF"):
                    lats = [x * 5 for x in range(-int((W / 2 + 45) // 5), int((W / 2 + 45) // 5) + 1)]
                    ref = REF_ALS + " (ALSF-2 threshold bar, 5 ft centres, ~45 ft beyond edges)"
                elif als.startswith("MALS") or als.startswith("SSALR") or als.startswith("ODALS"):
                    half = W / 2 + 10
                    lats = [-half + 10 * i for i in range(int(round(2 * half / 10)) + 1)]
                    ref = REF_ALS + " (MALSR threshold bar, 10 ft centres)"
                else:
                    g = 4 if instr else 3
                    lats = []
                    for side in (1, -1):
                        lats += [side * (off - 10 * i) for i in range(g)]
                    ref = REF_LGT + f" 2.3.2 (two groups of {g})"
                split = disp == 0  # bidirectional split lens doubles as end lights
                for t in lats:
                    s_thr = disp if disp else -THR_SETBACK_FT  # lights sit just outside a non-displaced threshold
                    p = fr.pt(s_thr, t)
                    on_pvmt = abs(t) <= W / 2
                    if split and on_pvmt:
                        ctype, colr = "THRESHOLD_END", "GREEN/RED"
                    elif split and not als:
                        ctype, colr = "THRESHOLD_END", "GREEN/RED"
                    else:
                        ctype, colr = "THRESHOLD", "GREEN"
                    L["Runway_Lighting"].append({
                        "rwy_id": rid, "light_type": ctype, "intensity": inten,
                        "fixture": "INSET" if on_pvmt else "ELEVATED", "dir_a": eid, "color_a": colr.split("/")[0],
                        "dir_b": "", "color_b": colr.split("/")[1] if "/" in colr else "",
                        "station_ft": float(s_thr), "faa_ref": ref,
                        **nominal("color_a = seen on approach to this end; color_b = seen by aircraft rolling "
                                  "toward this end (runway end function)."),
                        "geometry": w(Point(p))})
                if disp:  # separate red end lights at the physical end
                    g = 4 if instr else 3
                    for side in (1, -1):
                        for i in range(g):
                            p = fr.pt(-THR_SETBACK_FT, side * (off - 10 * i))
                            L["Runway_Lighting"].append({
                                "rwy_id": rid, "light_type": "END", "intensity": inten,
                                "fixture": "INSET" if abs(off - 10 * i) <= W / 2 else "ELEVATED",
                                "dir_a": "", "color_a": "", "dir_b": eid, "color_b": "RED",
                                "station_ft": -THR_SETBACK_FT, "faa_ref": REF_LGT + " 2.3.2",
                                **nominal("Runway end lights at physical end (threshold displaced)."),
                                "geometry": w(Point(p))})

                # REIL
                if e.get("reilFlag") == "Y":
                    for side in (1, -1):
                        p = fr.pt(disp, side * (W / 2 + 40))
                        L["Runway_Lighting"].append({
                            "rwy_id": rid, "light_type": "REIL", "intensity": "", "fixture": "ELEVATED",
                            "dir_a": eid, "color_a": "WHITE_FLASH", "dir_b": "", "color_b": "",
                            "station_ft": float(disp), "faa_ref": REF_LGT + " ch.4 (REIL)",
                            **nominal("Nominal 40 ft from edge, in line with threshold."),
                            "geometry": w(Point(p))})

                # TDZ lights
                if e.get("touchdownLightFlag") == "Y":
                    extent = 3000 if Lft >= 6000 else Lft / 2
                    s = 100
                    while s <= extent + 0.1:
                        for side in (1, -1):
                            for i in range(3):
                                p = fr.pt(disp + s, side * (36 + 5 * i))
                                L["Runway_Lighting"].append({
                                    "rwy_id": rid, "light_type": "TDZ", "intensity": "", "fixture": "INSET",
                                    "dir_a": eid, "color_a": "WHITE", "dir_b": "", "color_b": "",
                                    "station_ft": float(s), "faa_ref": REF_LGT + " 3.3.2",
                                    **nominal("Bars every 100 ft from 100 ft to 3000 ft; 3 lights, inner light "
                                              "36 ft from CL at 5 ft spacing (nominal gauge)."),
                                    "geometry": w(Point(p))})
                        s += 100

            # centreline lights
            if any(e.get("centerlineLightFlag") == "Y" for e in (base, recip)):
                n = round(Lft / 50)
                sp = Lft / n
                for k in range(1, n):
                    s = k * sp

                    def clcol(rem, idx):
                        if rem <= 1000:
                            return "RED"
                        if rem <= 3000:
                            return "RED" if idx % 2 else "WHITE"
                        return "WHITE"

                    L["Runway_Lighting"].append({
                        "rwy_id": rid, "light_type": "CENTERLINE", "intensity": "", "fixture": "INSET",
                        "dir_a": idA, "color_a": clcol(Lft - s, k), "dir_b": idB, "color_b": clcol(s, k),
                        "station_ft": round(s, 1), "faa_ref": REF_LGT + " 3.3.1",
                        **nominal("50 ft spacing; colour coded last 3000/1000 ft per direction."),
                        "geometry": w(Point(fA.pt(s, 0)))})

        # ---------------- APPROACH LIGHTING (Order JO 6850.2C) --------------
        for e, _, _ in ends:
            als = (e.get("approachLightingSystem") or "").upper()
            if not als:
                continue
            eid = e["runwayEndId"]
            fr = frame_for(eid)
            disp = thr_s[eid]
            rot = (fr.bearing) % 360
            items = []  # (element, d_ft, lateral_ft, n, color, flash)
            if als.startswith("ALSF"):
                for d in range(100, 2401, 100):
                    items.append(("CENTERLINE_BAR", d, 0, 5, "WHITE", 0))
                for side in (1, -1):
                    items.append(("CROSSBAR_500", 500, side * 20, 4, "WHITE", 0))
                    items.append(("CROSSBAR_1000", 1000, side * 32.5, 8, "WHITE", 0))
                    for d in range(100, 901, 100):
                        items.append(("SIDE_ROW_BAR", d, side * 41, 3, "RED", 0))
                for d in range(1000, 2401, 100):
                    items.append(("SEQ_FLASHER", d, 0, 1, "WHITE", 1))
            elif als.startswith("MALS"):
                for d in range(200, 1401, 200):
                    items.append(("CENTERLINE_BAR", d, 0, 5, "WHITE", 0))
                for side in (1, -1):
                    items.append(("CROSSBAR_1000", 1000, side * 28, 5, "WHITE", 0))
                if als == "MALSR":
                    for d in range(1600, 2401, 200):
                        items.append(("SEQ_FLASHER", d, 0, 1, "WHITE", 1))
            else:
                L["Approach_Lighting"].append({
                    "rwy_id": rid, "end_id": eid, "als_type": als, "element": "UNMODELLED", "station_ft": 0,
                    "lateral_ft": 0, "n_lights": 0, "color": "", "flashing": 0, "fixture": "", "rotation_deg": rot,
                    "faa_ref": REF_ALS, **nominal(f"ALS type {als} has no generator; digitize from imagery."),
                    "geometry": w(Point(fr.pt(disp)))})
            for el, d, lat, nl, colr, fl in items:
                s_rel = disp - d  # negative = before the physical end
                p = fr.pt(s_rel, lat)
                on_pvmt = s_rel >= 0
                L["Approach_Lighting"].append({
                    "rwy_id": rid, "end_id": eid, "als_type": als, "element": el, "station_ft": float(d),
                    "lateral_ft": float(lat), "n_lights": nl, "color": colr, "flashing": fl,
                    "fixture": "INSET" if on_pvmt else "ELEVATED", "rotation_deg": round(rot, 2),
                    "faa_ref": REF_ALS,
                    **nominal("Station = distance before landing threshold. One point per light bar/flasher; "
                              "bar lateral centres are nominal. Verify vs imagery."),
                    "geometry": w(Point(p))})

        # ---------------- VGSI -----------------------------------------------
        for e, _, _ in ends:
            v = (e.get("vgsi") or "").upper()
            if not v:
                continue
            eid = e["runwayEndId"]
            fr = frame_for(eid)
            disp = thr_s[eid]
            ang = e.get("visualGlidePathAngle") or 3.0
            tch = e.get("thresholdHeight") or 50
            d = tch / math.tan(math.radians(ang))
            side = 1 if v.endswith("L") else -1
            rot = fr.bearing
            if v.startswith("P"):
                nunits = int(v[1]) if v[1].isdigit() else 4
                for i in range(nunits):
                    p = fr.pt(disp + d, side * (W / 2 + 50 + 30 * i))
                    L["Glideslope_Indicators"].append({
                        "rwy_id": rid, "end_id": eid, "vgsi": v, "unit": i + 1, "angle_deg": ang, "tch_ft": tch,
                        "station_ft": round(d, 1), "rotation_deg": round((rot + 180) % 360, 2),
                        "faa_ref": REF_LGT + " PAPI siting",
                        **nominal("Unit 1 = inboard, 50 ft from edge, 30 ft spacing. Distance = TCH/tan(GPA) "
                                  "(ignores MEHT and slope corrections) - VERIFY ON IMAGERY."),
                        "geometry": w(Point(p))})
            else:
                p = fr.pt(disp + d, side * (W / 2 + 50))
                L["Glideslope_Indicators"].append({
                    "rwy_id": rid, "end_id": eid, "vgsi": v, "unit": 0, "angle_deg": ang, "tch_ft": tch,
                    "station_ft": round(d, 1), "rotation_deg": round((rot + 180) % 360, 2), "faa_ref": "",
                    **nominal("VASI placeholder at nominal reference point only - digitize the light boxes "
                              "from imagery."),
                    "geometry": w(Point(p))})

        # ---------------- MARKINGS (AC 150/5340-1M) -------------------------
        def mk(end_id, mtype, poly, length, width, color="WHITE", note=""):
            L["Runway_Markings"].append({"rwy_id": rid, "end_id": end_id, "mark_type": mtype, "color": color,
                                         "length_ft": length, "width_ft": width, "faa_ref": REF_MARK,
                                         **nominal(note), "geometry": w(poly)})

        best = "PIR" if any(e.get("markingType") == "PIR" for e in (base, recip)) else \
            "NPI" if any(e.get("markingType") == "NPI" for e in (base, recip)) else "BSC"
        dist_thr = Lft - thr_s[idA] - thr_s[idB]
        cl_start = {}
        for e, _, _ in ends:
            eid = e["runwayEndId"]
            mtype = e.get("markingType") or "BSC"
            fr = frame_for(eid)
            disp = thr_s[eid]
            lda = e.get("lda") or Lft - disp
            # threshold stripes (PIR / NPI)
            desig_start = disp + 20
            if mtype in ("PIR", "NPI"):
                nstr = THR_STRIPES.get(W, max(4, int(W // 12.5)))
                for side in (1, -1):
                    for k in range(nstr // 2):
                        t0 = 5.75 + 11.5 * k
                        mk(eid, "THRESHOLD_STRIPE", fr.rect(disp + 20, disp + 170, side * t0, side * (t0 + 5.75)),
                           150, 5.75)
                desig_start = disp + 190
            if disp:
                mk(eid, "THRESHOLD_BAR", fr.rect(disp - 10, disp, -W / 2, W / 2), W, 10,
                   note="Displaced threshold bar. Arrows/arrowheads in displaced area NOT generated - digitize.")
            # designation
            text = eid.lstrip("0")
            h = 63 if any(ch in "69" for ch in text) else 60
            L["Runway_Designations"].append({
                "rwy_id": rid, "end_id": eid, "text": text, "height_ft": h,
                "rotation_deg": round(fr.bearing, 2), "faa_ref": REF_MARK,
                **nominal("Point = centre of the first 60 ft block after the threshold stripes. On L/C/R "
                          "runways that block is the letter; the numerals follow further from the threshold. "
                          "Rotation = grid bearing of landing direction in the local plane (~true)."),
                "geometry": w(Point(fr.pt(desig_start + 30)))})
            cl_start[eid] = desig_start + 60 + 40
            # aiming point
            if mtype == "PIR" or (mtype == "NPI" and Lft >= 4000):
                a0, alen = (1020, 150) if lda >= 4200 else (400, 100)
                aw = AIM_WIDTH.get(W, 30 if W > 150 else 15)
                gh = AIM_GAUGE_HALF.get(W, 36)
                for side in (1, -1):
                    mk(eid, "AIMING_POINT", fr.rect(disp + a0, disp + a0 + alen, side * gh, side * (gh + aw)),
                       alen, aw)
            # TDZ markings (precision only): groups at 500(3),1500(2),2000(2),2500(1),3000(1)
            if mtype == "PIR":
                limit = dist_thr / 2 - 900
                for d, nb in ((500, 3), (1500, 2), (2000, 2), (2500, 1), (3000, 1)):
                    if d + 75 > limit:
                        continue
                    for side in (1, -1):
                        for k in range(nb):
                            t0 = 36 + k * (6 + 5)
                            mk(eid, "TDZ_BAR", fr.rect(disp + d, disp + d + 75, side * t0, side * (t0 + 6)), 75, 6,
                               note="75x6 ft bars, 5 ft apart, inner edge 36 ft from CL; omitted within 900 ft "
                                    "of runway midpoint.")
        # centreline stripes between designation blocks
        cw = CL_WIDTH_IN[best] / 12.0
        s0 = cl_start[idA]
        s1 = Lft - cl_start[idB]
        span = s1 - s0
        nstripes = max(1, int((span + 80) // 200))
        gap = (span - 120 * nstripes) / max(1, nstripes - 1) if nstripes > 1 else 0
        for k in range(nstripes):
            a0 = s0 + k * (120 + gap)
            mk("", "CENTERLINE_STRIPE", fA.rect(a0, a0 + 120, -cw / 2, cw / 2), 120, round(cw, 2),
               note=f"120 ft stripes; gaps fitted to {gap:.1f} ft (std 80 ft) to fill the runway evenly.")
        # side stripes (precision runways)
        if best == "PIR":
            sw = 3.0 if W >= 100 else 1.5
            for side in (1, -1):
                t0 = side * (W / 2 - sw)
                mk("", "SIDE_STRIPE", fA.rect(0, Lft, t0, side * W / 2), Lft, sw,
                   note="Continuous; break at intersecting runways/taxiways when digitizing those.")

        catalog.append((icao, rid, round(geo_len_ft), Lft))

    # Clip runway markings: keep inside own pavement, and interrupt a secondary runway's markings
    # where it crosses a more important runway (AC 150/5340-1M: markings of the primary runway continue).
    def rank(rr):
        m = [e.get("markingType") for e in rr["ends"]]
        return (2 if "PIR" in m else 1 if "NPI" in m else 0, rr["length"])
    ranks = {rr["runwayIdentifier"]: rank(rr) for rr in a["runways"]}
    clipped = []
    for m in L["Runway_Markings"]:
        rid_m = m["rwy_id"]
        g = transform(to_utm, m["geometry"]).intersection(rw_utm[rid_m])
        for oid, og in rw_utm.items():
            if oid != rid_m and ranks[oid] > ranks[rid_m] and og.intersects(g):
                g = g.difference(og)
                m["notes"] = (m["notes"] + f" Interrupted at RWY {oid}.").strip()
        parts = [g] if g.geom_type == "Polygon" else [p for p in getattr(g, "geoms", []) if p.geom_type == "Polygon"]
        for p in parts:
            if p.area < 0.05:
                continue
            mm = dict(m)
            mm["geometry"] = w(p)
            clipped.append(mm)
    L["Runway_Markings"] = clipped

    # write all layers for this airfield
    written = {}
    for layer, (gtype, _) in SCHEMAS.items():
        if layer in HIGH_ONLY and fidelity != "HIGH":
            continue
        rows = L[layer]
        for r_ in rows:
            r_.pop("rid", None)
        fn = vec_dir / f"{icao}_{layer}.gpkg"
        write_layer(fn, layer, gtype, rows)
        written[layer] = len(rows)
    return written


def main():
    root = OUT / PROJECT
    data = root / GAMING / "Data"
    culture = data / "Culture"
    af_root = culture / "Airfields_Boeing"
    for icao in AIRFIELDS:
        for sub in ("Models", "Textures", "Vectors", "Elevation"):
            (af_root / icao / sub).mkdir(parents=True, exist_ok=True)
            (af_root / icao / sub / ".gitkeep").touch()
    for sub in ("Buildings", "Roads/Arterials", "Roads/MajorHighways", "Roads/MinorHighways",
                "Roads/Residential", "Waterbodies"):
        (culture / "OSM" / sub).mkdir(parents=True, exist_ok=True)
        (culture / "OSM" / sub / ".gitkeep").touch()
    (root / f"{GAMING}_Imagery" / "Data" / "Imagery").mkdir(parents=True, exist_ok=True)
    (root / f"{GAMING}_Imagery" / "Data" / "Imagery" / ".gitkeep").touch()

    catalog, summary = [], {}
    centers = {}
    for icao, (loc, fid) in AIRFIELDS.items():
        summary[icao] = build_airfield(icao, loc, fid, af_root / icao / "Vectors", catalog)
        # main runway = longest paved
        set_local_tm(ADIP[loc]["arpLongitude"], ADIP[loc]["arpLatitude"])
        rws = [r for r in ADIP[loc]["runways"] if r["surfaceType"] not in ("TURF",)]
        main = max(rws, key=lambda r: r["length"])
        e0, e1 = main["ends"]
        p0, p1 = xy(e0["longitude"], e0["latitude"]), xy(e1["longitude"], e1["latitude"])
        cx, cy = to_wgs((p0[0] + p1[0]) / 2, (p0[1] + p1[1]) / 2)
        centers[icao] = (main["runwayIdentifier"], (cx, cy))

    # gaming area extents: 15 NM around main runway centre of each airfield
    rows = []
    circles = []
    for icao, (rid, c) in centers.items():
        set_local_tm(*c)
        circ = w(Point(0, 0).buffer(15 * NM, 512))
        circles.append(circ)
        rows.append({"name": f"{icao} 15 NM", "airfield": icao, "basis": f"centre of RWY {rid}",
                     "radius_nm": 15.0, "geometry": circ})
    union = unary_union(circles)
    rows.append({"name": "Gaming area (union)", "airfield": "ALL", "basis": "union of 15 NM circles",
                 "radius_nm": None, "geometry": union})
    bx = box(*union.bounds)
    rows.append({"name": "Gaming area (bounding box)", "airfield": "ALL", "basis": "lon/lat bbox of union",
                 "radius_nm": None, "geometry": bx})
    gdf = gpd.GeoDataFrame(pd.DataFrame(rows).drop(columns="geometry"), geometry=[r["geometry"] for r in rows],
                           crs="EPSG:4326")
    gdf["src"] = "Derived from FAA ADIP runway ends"
    gdf["method"] = "COMPUTED"
    ga = data / "Gaming_Area_15NM.gpkg"
    if FORCE or not ga.exists():
        if ga.exists():
            ga.unlink()
        gdf.to_file(ga, layer="Gaming_Area_15NM", driver="GPKG", engine="pyogrio", geometry_type="Polygon")

    (SRC_DIR / "build_summary.json").write_text(json.dumps({"layers": summary, "runway_len_check": catalog,
                                                  "centers": {k: v[0] for k, v in centers.items()}}, indent=1))
    print(json.dumps(summary, indent=1))
    for row in catalog:
        print("len check", row)


if __name__ == "__main__":
    main()
