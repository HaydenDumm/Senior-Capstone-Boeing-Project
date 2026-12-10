"""Export the team's airfield GIS layers in Boeing's image-generator (IG) layout, names and attribute values.

Run with QGIS Python:  python-qgis export_boeing_ig.py [ICAO ...]      (default: KSTL KSUS 1H0)

Reads the team delivery, St_Louis/Data/Culture/Airfields_Boeing/<ICAO>/Vectors/*.gpkg, and the exported models
(St_Louis/Data/Culture/Airfields_Boeing/<ICAO>/Models/*.glb + <ICAO>_models.csv). Writes Boeing_Conversion/, laid out like Boeing's
Demo_airfield (new_orleans_nas_KNBG):

  Data/Culture/Airfields_Boeing/<name>_<ICAO>/Vectors/<name>_<icao>_<layer>.shp   (WGS 84, lower-case file names)
      airfield_surfaces       Surfaces TAXIWAY/APRON/TAXIWAY_SHOULDER/RUNWAY_SHOULDER/STOPWAY -> code 'taxiway',
                              type = surface = 'concrete' (layer 10) or 'asphalt' (layer 8). CONC/ASPH as given;
                              PAVED or blank -> the commoner of concrete/asphalt in our NAIP land cover (as the
                              Blender scene does). RUNWAY polygons go to RWY/BCD_Runways instead.
      airfield_markings       Marking_Lines -> code 'markings', type = function, wid = dynwid (m), layer:
                              TWY_CENTERLINE, TAXILANE_CENTERLINE -> taxi_centerlines (12)
                              TWY_EDGE, TWY_EDGE_DASHED            -> taxi_edgelines   (13)
                              HOLD_RUNWAY (4-line)                 -> holdline         (14), wid = whole 4-line band
                              Runway lines are left to BCD_Runways (the IG paints runways from it); lines with no
                              Boeing type go to _not_in_boeing_schema/.
      airfield_taxi_edgelights Lights TAXIWAY/EDGE -> red/green/blue from colour, alpha 0, elevation 0,
                              animateIdx -1, appearIdx 2.
      cultural_models         one point per exported model: aoo (deg clockwise from north; 0 = model +X east),
                              code 'F15E_Feature', model (file), name, path %DVC_INTL_STLMO-NOLA%\\...\\Models\\
      flatten_tan             airfield boundary at field elevation; only where the runway ends lie within 3 m
                              of each other (a single flatten would bury or float a sloping field such as KSTL).
      beacons                 Rotating_Beacon, when the team has mapped one.
  Data/Culture/Airfields_Boeing/<name>_<ICAO>/Models/   the .glb models (Boeing's are OpenFlight .flt)
  RWY/BCD_Runways.shp       one DAFIF-style polygon per runway, all airfields (Runways + Runway_Ends + PAPIs).
  _not_in_boeing_schema/<ICAO>/   team features Boeing's layers have no type for, under the team's names.
  export_report.json        counts, every mapping used, and what was left out.
"""
import csv
import json
import math
import shutil
import sys
from collections import Counter, defaultdict
from pathlib import Path

import numpy as np
import shapely
from osgeo import gdal, ogr, osr
from shapely import wkb
from shapely.geometry import LineString, Point

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from airfield import ADIP_KEYS, ROOT, Airfield  # noqa: E402

gdal.UseExceptions()
FT, IN = 0.3048, 0.0254
OUT = ROOT / "Boeing_Conversion"
# DAFIF airport identifiers, from Boeing's own BCD_ArrestingGear.shp. Unknown for KSUS / 1H0.
DAFIF_ID = {"KSTL": "US57035"}
DAFIF_SURFACE = {"CONC": "CON", "ASPH": "ASP", "TURF": "TRF"}
SURFACE_CLASSES = ("APRON", "TAXIWAY", "STOPWAY", "TAXIWAY_SHOULDER", "RUNWAY_SHOULDER")
SURFACE_LAYER = {"asphalt": 8, "concrete": 10}
MARKING = {"TWY_CENTERLINE": "taxi_centerlines", "TAXILANE_CENTERLINE": "taxi_centerlines",
           "TWY_EDGE": "taxi_edgelines", "TWY_EDGE_DASHED": "taxi_edgelines", "HOLD_RUNWAY": "holdline"}
MARKING_LAYER = {"yellowChevron": 11, "taxi_centerlines": 12, "taxi_edgelines": 13, "holdline": 14}
RGB = {"BLUE": (0, 0, 255), "GREEN": (0, 255, 0), "YELLOW": (255, 255, 0), "RED": (255, 0, 0),
       "WHITE": (255, 255, 255)}

WGS84 = osr.SpatialReference()
WGS84.ImportFromEPSG(4326)
WGS84.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
S, R, I = ogr.OFTString, ogr.OFTReal, ogr.OFTInteger
EMPTY = Counter()        # team features without geometry (skipped)


# ---------------------------------------------------------------- reading and writing
def read(icao, layer):
    """[(attributes, shapely geometry in lon/lat)] of a team layer; empty geometries skipped, polygons repaired."""
    path = Airfield(icao).vectors / f"{icao}_{layer}.gpkg"
    if not path.exists():
        return []
    ds = ogr.Open(str(path))
    lyr = ds.GetLayer()
    src = lyr.GetSpatialRef()
    ct = None
    if src and not src.IsSame(WGS84):
        src.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
        ct = osr.CoordinateTransformation(src, WGS84)
    out = []
    for f in lyr:
        g = f.GetGeometryRef()
        if g is None or g.IsEmpty():
            EMPTY[f"{icao} {layer}"] += 1
            continue
        g = g.Clone()
        if ct:
            g.Transform(ct)
        geom = shapely.force_2d(wkb.loads(bytes(g.ExportToWkb())))
        if geom.geom_type.endswith("Polygon") and not geom.is_valid:
            geom = shapely.make_valid(geom)
        out.append(({k: f.GetField(k) for k in f.keys()}, geom))
    return out


def parts(geom, kind):
    """Single Polygons or LineStrings of a geometry (shapefiles here hold one part per feature, like Boeing's)."""
    return [g for g in shapely.get_parts(geom) if g.geom_type == kind and not g.is_empty] if geom.geom_type != kind \
        else [geom]


def write(path, geom_type, fields, rows):
    """Write a WGS 84 shapefile. fields: [(name, ogr type, width, precision)]; rows: [(dict, shapely geometry)]."""
    path.parent.mkdir(parents=True, exist_ok=True)
    driver = ogr.GetDriverByName("ESRI Shapefile")
    if path.exists():
        driver.DeleteDataSource(str(path))
    ds = driver.CreateDataSource(str(path))
    lyr = ds.CreateLayer(path.stem, WGS84, geom_type, options=["ENCODING=UTF-8"])
    for name, kind, width, prec in fields:
        fd = ogr.FieldDefn(name, kind)
        if width:
            fd.SetWidth(width)
        if prec:
            fd.SetPrecision(prec)
        lyr.CreateField(fd)
    for attrs, geom in rows:
        f = ogr.Feature(lyr.GetLayerDefn())
        for name, *_ in fields:
            v = attrs.get(name)
            if v is not None:
                f.SetField(name, v)
        f.SetGeometry(ogr.CreateGeometryFromWkb(shapely.to_wkb(geom)))
        lyr.CreateFeature(f)
    ds = None
    return len(rows)


def widths(fields, rows):
    """Widen string fields to the longest value (Boeing's widths fit their data, not always ours)."""
    out = []
    for name, kind, width, prec in fields:
        if kind == S:
            width = max(width or 1, *(len(str(a.get(name) or "")) for a, _ in rows)) if rows else width
        out.append((name, kind, min(width, 254) if width else width, prec))
    return out


# ---------------------------------------------------------------- geometry helpers
class Local:
    """Flat metres around a point (enough for distances inside one airfield)."""

    def __init__(self, lon, lat):
        self.lon0, self.lat0 = lon, lat
        self.kx, self.ky = 111320*math.cos(math.radians(lat)), 110540

    def xy(self, lon, lat):
        return (lon-self.lon0)*self.kx, (lat-self.lat0)*self.ky


def dms(value, lat):
    """DAFIF degrees-minutes-seconds: N29503552 / W090005503 (hundredths of a second)."""
    hemi = ("N" if value >= 0 else "S") if lat else ("E" if value >= 0 else "W")
    cs = round(abs(value)*360000)
    d, cs = divmod(cs, 360000)
    m, cs = divmod(cs, 6000)
    return f"{hemi}{d:0{2 if lat else 3}d}{m:02d}{cs:04d}"


def ft5(value):
    return None if value in (None, "") or float(value) <= 0 else f"{round(float(value)):05d}"


def num(value, digits=1):
    return None if value in (None, "") else f"{float(value):.{digits}f}"


class LandCover:
    """Concrete or asphalt under a lon/lat polygon, by our NAIP land cover (classify_landcover.py: 6 asphalt, 7 concrete)."""

    def __init__(self, icao):
        path = ROOT / "_working/landcover" / f"{icao}_landcover_2m.tif"
        self.ds = gdal.Open(str(path)) if path.exists() else None
        if self.ds:
            self.lc, self.gt = self.ds.ReadAsArray(), self.ds.GetGeoTransform()
            srs = osr.SpatialReference(wkt=self.ds.GetProjection())
            srs.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
            self.ct = osr.CoordinateTransformation(WGS84, srs)

    def __call__(self, poly):
        if not self.ds:
            return None
        xy = np.array(self.ct.TransformPoints(np.asarray(poly.exterior.coords)[:, :2].tolist()))[:, :2]
        holes = [np.array(self.ct.TransformPoints(np.asarray(h.coords)[:, :2].tolist()))[:, :2] for h in poly.interiors]
        p = shapely.Polygon(xy, holes)
        x0, y0, x1, y1 = p.bounds
        xs, ys = np.meshgrid(np.arange(x0, x1, 4.0), np.arange(y0, y1, 4.0))
        xs, ys = xs.ravel(), ys.ravel()
        inside = shapely.contains_xy(p, xs, ys)
        if inside.any():
            xs, ys = xs[inside], ys[inside]
        else:
            xs, ys = shapely.get_coordinates(p.representative_point()).T
        c = ((xs-self.gt[0])/self.gt[1]).astype(int)
        r = ((ys-self.gt[3])/self.gt[5]).astype(int)
        ok = (r >= 0) & (r < self.lc.shape[0]) & (c >= 0) & (c < self.lc.shape[1])
        v = self.lc[r[ok], c[ok]]
        return "concrete" if np.sum(v == 7) >= np.sum(v == 6) else "asphalt"


# ---------------------------------------------------------------- one airfield
def airfield(icao, bcd_rows, report):
    adip = json.loads((ROOT / "_build/adip.json").read_text(encoding="utf-8"))[ADIP_KEYS[icao]]
    name = adip["name"].lower().replace(".", "").replace("-", " ").split()
    prefix = "_".join(name)                      # st_louis_lambert_intl
    folder = OUT / "Data/Culture/Airfields_Boeing" / f"{prefix}_{icao}"
    vectors = folder / "Vectors"
    base = f"{prefix}_{icao.lower()}"            # st_louis_lambert_intl_kstl
    ident = DAFIF_ID.get(icao)
    rep = report[icao] = {"folder": str(folder.relative_to(OUT)), "files": {}, "mappings": defaultdict(Counter),
                          "left_out": Counter(), "notes": []}
    unmapped = OUT / "_not_in_boeing_schema" / icao

    # ---- airfield_surfaces
    landcover = LandCover(icao)
    rows = []
    for a, g in read(icao, "Surfaces"):
        cls = (a.get("surface_class") or "").upper()
        if cls not in SURFACE_CLASSES:
            if cls != "RUNWAY":
                rep["left_out"][f"Surfaces {cls}"] += 1
            continue
        code = (a.get("surface") or "").upper()
        for poly in parts(g, "Polygon"):
            if poly.area < 1e-10:
                continue
            kind = "concrete" if code.startswith("CONC") else "asphalt" if code.startswith("ASPH") else landcover(poly)
            if kind is None:
                rep["left_out"][f"Surfaces {cls} {code or 'blank'} (no land cover to decide)"] += 1
                continue
            how = code if code in ("CONC", "ASPH") else f"{code or 'blank'} -> NAIP land cover"
            rep["mappings"]["airfield_surfaces"][f"{cls} {how} -> taxiway/{kind}/layer {SURFACE_LAYER[kind]}"] += 1
            rows.append(({"ARPT_IDENT": ident, "icao": icao, "code": "taxiway", "type": kind, "surface": kind,
                          "layer": SURFACE_LAYER[kind]}, poly))
    fields = [("ARPT_IDENT", S, 7, 0), ("icao", S, 4, 0), ("code", S, 7, 0), ("type", S, 8, 0),
              ("surface", S, 8, 0), ("layer", I, 2, 0)]
    rep["files"]["airfield_surfaces"] = write(vectors / f"{base}_airfield_surfaces.shp", ogr.wkbPolygon, fields, rows)

    # ---- airfield_markings
    rows, other = [], []
    for a, g in read(icao, "Marking_Lines"):
        mark, style = a.get("mark_type") or "", a.get("style") or ""
        width_in = float(a.get("width_in") or 0)
        function = MARKING.get(mark)
        if function == "taxi_centerlines" and not width_in and not style:
            width_in, style = 6.0, "SOLID (width and style blank: FAA standard 6 in assumed)"
        if mark == "HOLD_RUNWAY" and style != "HOLD_4LINE":
            function = None
        if function is None or width_in <= 0 or style == "NOT_PAINTED":
            if not mark.startswith("RWY_"):            # runway paint comes from BCD_Runways
                other.append((a, g))
                rep["left_out"][f"Marking_Lines {mark} {style} (no Boeing marking type)"] += 1
            continue
        wid = round(width_in*IN*(7 if function == "holdline" else 1), 2)   # 4 lines + 3 equal gaps
        rep["mappings"]["airfield_markings"][f"{mark} {style} {width_in:g} in -> {function} wid {wid}"] += 1
        for line in parts(g, "LineString"):
            rows.append(({"code": "markings", "dynwid": wid, "function": function,
                          "layer": MARKING_LAYER[function], "type": function, "wid": wid}, line))
    fields = [("code", S, 8, 0), ("dynwid", R, 4, 2), ("function", S, 28, 0), ("layer", I, 2, 0),
              ("type", S, 28, 0), ("wid", R, 4, 2)]
    rep["files"]["airfield_markings"] = write(vectors / f"{base}_airfield_markings.shp", ogr.wkbLineString, fields,
                                              rows)
    if other:
        keys = [k for k in other[0][0] if k not in ("src", "src_date", "method", "verified")]
        fl = widths([(k[:10], S, 20, 0) for k in keys], [({k[:10]: str(a[k]) for k in keys}, g) for a, g in other])
        write(unmapped / f"{icao}_Marking_Lines_unmapped.shp", ogr.wkbLineString, fl,
              [({k[:10]: (None if a[k] is None else str(a[k])) for k in keys}, line)
               for a, g in other for line in parts(g, "LineString")])

    # ---- airfield_taxi_edgelights
    rows = []
    for a, g in read(icao, "Lights"):
        if a.get("light_group") == "TAXIWAY" and a.get("light_type") == "EDGE":
            r, gr, b = RGB.get((a.get("color") or "BLUE").upper(), RGB["BLUE"])
            rows.append(({"alpha": 0, "animateIdx": -1, "appearIdx": 2, "blue": b, "elevation": 0.0, "green": gr,
                          "icao": icao, "red": r}, g))
            rep["mappings"]["airfield_taxi_edgelights"][f"TAXIWAY EDGE {a.get('color')} -> rgb {r},{gr},{b}"] += 1
        elif a.get("light_group") == "TAXIWAY":
            rep["left_out"][f"Lights TAXIWAY {a.get('light_type')}"] += 1
    fields = [("alpha", I, 1, 0), ("animateIdx", I, 2, 0), ("appearIdx", I, 1, 0), ("blue", I, 3, 0),
              ("elevation", R, 3, 1), ("green", I, 3, 0), ("icao", S, 4, 0), ("red", I, 3, 0)]
    rep["files"]["airfield_taxi_edgelights"] = write(vectors / f"{base}_airfield_taxi_edgelights.shp", ogr.wkbPoint,
                                                     fields, rows)

    # ---- cultural_models (+ copy the models)
    models = Airfield(icao).models
    path = f"%DVC_INTL_STLMO-NOLA%\\Data\\Culture\\Airfields_Boeing\\{prefix}_{icao}\\Models\\"
    rows = []
    (folder / "Models").mkdir(parents=True, exist_ok=True)
    with open(models / f"{icao}_models.csv", newline="", encoding="utf-8") as fh:
        for m in csv.DictReader(fh):
            shutil.copy2(models / m["file"], folder / "Models" / m["file"])
            aoo = round((float(m["heading_deg"])-90) % 360, 1)    # our heading_deg is the bearing of model +X
            rows.append(({"aoo": aoo, "code": "F15E_Feature", "icao": icao, "model": m["file"],
                          "name": m["building"], "path": path},
                         Point(float(m["longitude"]), float(m["latitude"]))))
    fields = widths([("aoo", R, 5, 1), ("code", S, 12, 0), ("icao", S, 4, 0), ("model", S, 42, 0),
                     ("name", S, 38, 0), ("path", S, 80, 0)], rows)
    rep["files"]["cultural_models"] = write(vectors / f"{base}_cultural_models.shp", ogr.wkbPoint, fields, rows)

    # ---- runway ends, ARP
    arp_rows = read(icao, "Airport_Reference_Point")
    arp = arp_rows[0][1] if arp_rows else Point(adip["arpLongitude"], adip["arpLatitude"])
    field_elev_m = float(adip["elevation"])*FT
    ends = {a["end_id"]: (a, g) for a, g in read(icao, "Runway_Ends")}
    end_elevs = [float(a["elev_ft"])*FT for a, _ in ends.values() if a.get("elev_ft") is not None]

    # ---- flatten_tan
    spread = (max(end_elevs)-min(end_elevs)) if end_elevs else 0
    boundary = read(icao, "Airfield_Boundary")
    if boundary and spread <= 3.0:
        a, g = boundary[0]
        rows = [({"aoo": 0, "code": "footprint_integrate_all_airport", "elevation": round(field_elev_m, 1),
                  "feather": "yes", "featherDis": 50, "lat": round(arp.y, 6), "long": round(arp.x, 6),
                  "name": a.get("name") or adip["name"], "tan": 0, "unit": "m"}, poly)
                for poly in parts(g, "Polygon")]
        fields = widths([("aoo", I, 1, 0), ("code", S, 31, 0), ("elevation", R, 6, 1), ("feather", S, 3, 0),
                         ("featherDis", I, 2, 0), ("lat", R, 9, 6), ("long", R, 10, 6), ("name", S, 19, 0),
                         ("tan", I, 1, 0), ("unit", S, 1, 0)], rows)
        rep["files"]["flatten_tan"] = write(vectors / f"{base}_flatten_tan.shp", ogr.wkbPolygon, fields, rows)
    else:
        rep["notes"].append(f"flatten_tan not written: runway ends span {spread:.1f} m of elevation, so one flat "
                            f"elevation would bury or lift runways; keep the IG's terrain (or our DEM) here.")

    # ---- beacons
    beacons = read(icao, "Rotating_Beacon")
    if beacons:
        rows = [({"aoo": 0, "arpt_ident": ident, "beacon": "y", "code": "F15E_Feature", "cycle": None,
                  "cycle_date": None, "elevation": round(float(a.get("height_ft") or 0)*FT, 1), "icao": icao,
                  "model": None, "name": f"{icao} rotating beacon", "opr_agy": None,
                  "path": "%DVC_Cultural_Models%\\Cultural_Models_Boeing\\Models\\"}, g) for a, g in beacons]
        fields = widths([("aoo", I, 1, 0), ("arpt_ident", S, 7, 0), ("beacon", S, 1, 0), ("code", S, 12, 0),
                         ("cycle", S, 8, 0), ("cycle_date", S, 8, 0), ("elevation", R, 6, 1), ("icao", S, 4, 0),
                         ("model", S, 33, 0), ("name", S, 29, 0), ("opr_agy", S, 2, 0), ("path", S, 52, 0)], rows)
        rep["files"]["beacons"] = write(vectors / f"{base}_beacons.shp", ogr.wkbPoint, fields, rows)
    else:
        rep["notes"].append("beacons not written: the team's Rotating_Beacon layer has no feature yet "
                            f"(ADIP beacon: {adip.get('beaconLensColor')}).")

    # ---- BCD_Runways rows
    local = Local(arp.x, arp.y)
    papis = defaultdict(list)
    for a, g in read(icao, "Lights"):
        if a.get("light_group") == "PAPI_VASI" and a.get("end_id"):
            papis[a["end_id"]].append((a, g))
    def west(v):                                                 # magnetic = true + west variation
        return float(v[:-1])*(1 if v[-1] == "W" else -1)
    if adip.get("magneticVariation"):
        var = west(adip["magneticVariation"])
    else:                                                        # 1H0: none published; use the nearby airfields'
        near = [west(a["magneticVariation"]) for a in json.loads((ROOT / "_build/adip.json").read_text(
            encoding="utf-8")).values() if a.get("magneticVariation")]
        var = sum(near)/len(near) if near else 0.0
        rep["notes"].append(f"No magnetic variation in ADIP for {icao}; used {var:+.0f} deg (west +) from the "
                            f"nearby airfields for HIGH_HDG / LOW_HDG.")
    cycle = (adip.get("effectiveDate") or "")[:7].replace("-", "")
    for a, g in read(icao, "Runways"):
        low_id, high_id = a["rwy_id"].split("/")
        width_m = float(a["width_ft"])*FT
        rec = {"ARPT_IDENT": ident, "CLD_RWY": None, "COORD_PRCN": "0", "CYCLE_DATE": cycle,
               "ELEVATION": num(field_elev_m, 2), "EXCLUDE_FR": None, "HIGH_IDENT": high_id.lstrip("0"),
               "LOW_IDENT": low_id.lstrip("0"), "LENGTH": ft5(a.get("length_ft")), "RWY_WIDTH": ft5(a["width_ft"]),
               "SURFACE": DAFIF_SURFACE.get((a.get("surface") or "").upper()), "airfield": adip["name"],
               "icao": icao, "priority": "1", "edge_width": "0", "GSI_MIRROR": "0", "IGNORE_RRB": None}
        pcn = (a.get("pcn") or "").replace(" ", "").split("/")
        if len(pcn) == 5 and pcn[0].isdigit():                  # FAA now publishes PCR; PCN ~ PCR / 10
            rec["PCN"] = f"{round(int(pcn[0])/10):03d}{''.join(pcn[1:])}"
        gaps, any_papi = [], False
        for tag, end_id in (("HE", high_id), ("LE", low_id)):
            if end_id not in ends:
                rep["notes"].append(f"Runway {a['rwy_id']}: no Runway_Ends point for {end_id}.")
                continue
            e, pt = ends[end_id]
            hdg = float(e["true_hdg"])
            rec[f"{tag}WGS_DLAT"], rec[f"{tag}WGS_DLON"] = f"{pt.y:.6f}", f"{pt.x:.6f}"
            rec[f"{tag}_WGS_LAT"], rec[f"{tag}WGS_LON"] = dms(pt.y, True), dms(pt.x, False)
            rec[f"{tag}TRUE_HDG"] = num(hdg)
            rec[f"{'HIGH' if tag == 'HE' else 'LOW'}_HDG"] = num((hdg+var) % 360)
            rec[f"{tag}_ELEV"] = num(float(e["elev_ft"])*FT, 2)
            rec[f"{tag}_TDZE"] = num(float(e["tdz_elev_ft"])*FT) if e.get("tdz_elev_ft") is not None else None
            rec[f"{tag}_DT"] = ft5(e.get("disp_thr_ft"))
            rec[f"{tag}_DT_ELEV"] = "U"
            rec[f"{tag}_SLOPE"] = "0.0"
            for ours, theirs in (("tora_ft", "TORA"), ("toda_ft", "TODA"), ("asda_ft", "ASDA")):
                rec[f"{tag}_{theirs}"] = ft5(e.get(ours))
            rec[f"{tag}LAND_DIS"] = ft5(e.get("lda_ft"))
            # Glide-slope indicator (PAPI): Y metres down the runway from the landing threshold, X metres from the
            # runway edge to the inner box (negative = left of the landing direction). Inferred from Boeing's demo
            # (X -15 / DST_FM_EDG 15.24 m = the FAA 50 ft PAPI setback; Y ~290 m).
            boxes = papis.get(end_id, [])
            if boxes:
                any_papi = True
                ex, ey = local.xy(pt.x, pt.y)
                ux, uy = math.sin(math.radians(hdg)), math.cos(math.radians(hdg))
                thr = float(e.get("disp_thr_ft") or 0)*FT
                offs = []
                for _, bp in boxes:
                    bx, by = local.xy(bp.x, bp.y)
                    dx, dy = bx-ex, by-ey
                    offs.append((dx*ux+dy*uy-thr, dx*uy-dy*ux))      # along, lateral (+ right)
                along = sum(o[0] for o in offs)/len(offs)
                inner = min(offs, key=lambda o: abs(o[1]))[1]
                x = math.copysign(abs(inner)-width_m/2, inner)
                gaps.append(abs(x))
                rec[f"GSI_{tag}_X"], rec[f"GSI_{tag}_Y"] = f"{x:.0f}", f"{along:.1f}"
                rec[f"GSI_{tag}_PIT"] = f"{float(e.get('vgsi_angle') or 3):.2f}"
            rep["lighting_todo"] = rep.get("lighting_todo", [])
            rep["lighting_todo"].append({"runway": a["rwy_id"], "end": end_id, "field": f"{tag[0]}LGT_SYS_1..10",
                                         "edge_lights": a.get("edge_light"), "approach": e.get("als"),
                                         "vgsi": e.get("vgsi"), "centerline": e.get("cl_lights"),
                                         "tdz": e.get("tdz_lights"), "reil": e.get("reil")})
        rec["GSI_IGNORE"] = "0" if any_papi else "1"
        rec["DST_FM_EDG"] = f"{sum(gaps)/len(gaps):.2f}" if gaps else None
        for poly in parts(g, "Polygon"):
            bcd_rows.append((rec, poly))
            rep["mappings"]["BCD_Runways"][f"{a['rwy_id']} {a.get('surface')} -> SURFACE {rec['SURFACE']}"] += 1
    if not ident:
        rep["notes"].append(f"ARPT_IDENT (DAFIF id) unknown for {icao}; left blank. KSTL's US57035 comes from "
                            f"Boeing's BCD_ArrestingGear.shp.")
    rep["mappings"] = {k: dict(v) for k, v in rep["mappings"].items()}
    rep["left_out"] = dict(rep["left_out"])


BCD_FIELDS = ["ARPT_IDENT", "CLD_RWY", "COORD_PRCN", "CYCLE_DATE", "DST_FM_EDG", "ELEVATION", "EXCLUDE_FR",
              "GSI_HE_PIT", "GSI_HE_X", "GSI_HE_Y", "GSI_IGNORE", "GSI_LE_PIT", "GSI_LE_X", "GSI_LE_Y", "GSI_MIRROR",
              "HELAND_DIS", "HETRUE_HDG", "HEWGS_DLAT", "HEWGS_DLON", "HEWGS_LON", "HE_ASDA", "HE_DT", "HE_DT_ELEV",
              "HE_ELEV", "HE_SLOPE", "HE_TAKEOFF", "HE_TDZE", "HE_TODA", "HE_TORA", "HE_WGS_LAT", "HIGH_HDG",
              "HIGH_IDENT"] + [f"HLGT_SYS_{i}" for i in range(1, 9)] + \
             ["IGNORE_RRB", "LELAND_DIS", "LENGTH", "LETRUE_HDG", "LEWGS_DLAT", "LEWGS_DLON", "LEWGS_LON", "LE_ASDA",
              "LE_DT", "LE_DT_ELEV", "LE_ELEV", "LE_SLOPE", "LE_TAKEOFF", "LE_TDZE", "LE_TODA", "LE_TORA",
              "LE_WGS_LAT"] + [f"LLGT_SYS_{i}" for i in range(1, 9)] + \
             ["LOW_HDG", "LOW_IDENT", "NO_AIM_BAR", "NO_CENTER", "NO_EDGE", "NO_NUMBER", "NO_RRB", "NO_TBAR",
              "NO_TDZ_BAR", "NO_TIRE", "NO_TSTRIPE", "PCN", "RWY_WIDTH", "SURFACE", "airfield", "edge_width", "icao",
              "priority", "HLGT_SYS10", "HLGT_SYS_9", "LLGT_SYS10", "LLGT_SYS_9"]


def main():
    icaos = sys.argv[1:] or list(ADIP_KEYS)
    report, bcd = {}, []
    for icao in icaos:
        airfield(icao, bcd, report)
    fields = [(n, S, 80, 0) for n in BCD_FIELDS] + [("gamingarea", S, 1, 0)]
    report["features_without_geometry_skipped"] = dict(EMPTY)
    report["BCD_Runways"] = write(OUT / "RWY/BCD_Runways.shp", ogr.wkbPolygon, fields, bcd)
    (OUT / "export_report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    for icao in icaos:
        r = report[icao]
        print(icao, r["folder"], r["files"])
        for k, v in r["left_out"].items():
            print("   left out:", k, v)
        for n in r["notes"]:
            print("   note:", n)
    print("BCD_Runways", report["BCD_Runways"], "| skipped without geometry:", dict(EMPTY))


if __name__ == "__main__":
    main()
