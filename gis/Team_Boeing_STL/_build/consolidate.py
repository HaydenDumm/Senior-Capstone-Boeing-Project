"""Consolidate each airfield's vector layers into five layers (one geometry type each, EPSG:4326).

  <ICAO>_Surfaces       Polygon     every paved / runway surface, no overlaps; surface_class =
                                    RUNWAY | STOPWAY | TAXIWAY | APRON | RUNWAY_SHOULDER | TAXIWAY_SHOULDER
                                    (was Runways, Runway_Overruns_Stopways, Airfield_Surfaces)
  <ICAO>_Marking_Lines  LineString  painted lines, typed by mark_type (was Marking_Lines + Runway_Centerlines)
  <ICAO>_Marking_Areas  Polygon     painted areas: threshold bars, TDZ, aiming point, numbers... (was Runway_Markings)
  <ICAO>_Lights         Point       every light, light_group = RUNWAY | APPROACH | TAXIWAY | PAPI_VASI | FLOODLIGHT | BEACON
                                    (was Runway_Lighting, Approach_Lighting, Taxiway_Lighting, Glideslope_Indicators,
                                    Apron_Floodlights, Rotating_Beacon)
  <ICAO>_Points         Point       reference points, point_type = ARP | RUNWAY_END | THRESHOLD | DESIGNATION | NAVAID | SIGN
                                    (was Airport_Reference_Point, Runway_Ends, Runway_Thresholds, Runway_Designations,
                                    Navaids, Airfield_Signs)
Empty placeholder layers (Airfield_Boundary, Arresting_Gear, ...) are dropped.

usage: python3 consolidate.py <Vectors root: .../Airfields_Boeing> <out root> [--icao KSTL KSUS 1H0]
"""
import os, sys, argparse
import pandas as pd, geopandas as gpd, shapely
from shapely.ops import unary_union

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from surf_common import P, polys, tm_of


def rd(d, icao, name):
    p = f"{d}/{icao}/Vectors/{icao}_{name}.gpkg"
    if not os.path.exists(p):
        return None
    g = gpd.read_file(p)
    return g if len(g) else None


def stack(parts, first):
    parts = [p for p in parts if p is not None and len(p)]
    if not parts:
        return None
    g = gpd.GeoDataFrame(pd.concat(parts, ignore_index=True), geometry="geometry", crs=4326)
    cols = [c for c in first if c in g.columns and c != "geometry"] + [c for c in g.columns if c not in first and c != "geometry"]
    for c in cols:
        if g[c].dtype == object:
            g[c] = g[c].astype("string")
    return g[cols + ["geometry"]]


def write(g, out, icao, name, gtype):
    os.makedirs(f"{out}/{icao}/Vectors", exist_ok=True)
    p = f"{out}/{icao}/Vectors/{icao}_{name}.gpkg"
    if os.path.exists(p):
        os.remove(p)
    g.to_file(p, layer=f"{icao}_{name}", driver="GPKG", geometry_type=gtype)
    return len(g)


def surfaces(d, icao):
    rw = rd(d, icao, "Runways")
    tm = tm_of(rw)
    r = rw.to_crs(tm).copy()
    r["_len"] = r["length_ft"].astype(float)
    r = r.sort_values("_len", ascending=False)
    acc, rows = None, []
    for _, x in r.iterrows():
        g = P(x.geometry)
        notes = str(x.get("notes") or "")
        if acc is not None and g.intersects(acc):
            crossed = [o for o, og in seen if P(og).intersection(g).area > 1]
            g = P(g.difference(acc))
            notes = (notes + f" Crossing area with {', '.join(crossed)} belongs to that (longer) runway.").strip()
        seen = (seen if acc is not None else []) + [(x.rwy_id, x.geometry)]
        acc = P(x.geometry) if acc is None else P(acc.union(x.geometry))
        d0 = x.drop(labels=["_len"]).to_dict()
        d0.update(surface_class="RUNWAY", ref=x.rwy_id, movement_area="Y", notes=notes[:250])
        for q in polys(g):
            dd = dict(d0); dd["geometry"] = q; rows.append(dd)
    runs = gpd.GeoDataFrame(rows, geometry="geometry", crs=tm).to_crs(4326).drop(columns=["rwy_id"])
    ov = rd(d, icao, "Runway_Overruns_Stopways")
    if ov is not None:
        ov = ov.copy(); ov["surface_class"] = "STOPWAY"
    af = rd(d, icao, "Airfield_Surfaces")
    return stack([runs, ov, af], ["surface_class", "ref", "surface", "width_ft", "length_ft", "movement_area",
                                  "src", "src_date", "method", "verified", "notes"])


def marking_lines(d, icao):
    ml = rd(d, icao, "Marking_Lines")
    rc = rd(d, icao, "Runway_Centerlines")
    add = []
    have = set(ml.loc[ml.mark_type == "RWY_CENTERLINE", "feature_ref"])
    rws = rd(d, icao, "Runways")
    for _, x in (rc.iterrows() if rc is not None else []):
        if x.rwy_id not in have:
            surf = rws.loc[rws.rwy_id == x.rwy_id, "surface"].iloc[0]
            add.append(dict(mark_type="RWY_CENTERLINE", feature_ref=x.rwy_id, color="NONE", width_in=0, style="NOT_PAINTED",
                            left_side="", faa_ref="", src=x.src, src_date=x.src_date, method=x.method, verified=x.verified,
                            notes=f"{surf} runway: no paint. FAA centreline kept for reference (from Runway_Centerlines).",
                            geometry=x.geometry))
    return stack([ml, gpd.GeoDataFrame(add, geometry="geometry", crs=4326) if add else None], list(ml.columns))


def marking_areas(d, icao):
    m = rd(d, icao, "Runway_Markings")
    if m is None:
        return None
    m = m.rename(columns={"rwy_id": "ref"})
    return stack([m], ["mark_type", "ref", "end_id", "color"])


def lights(d, icao):
    parts = []
    for name, grp, ren, colfix in [
        ("Runway_Lighting", "RUNWAY", {"rwy_id": "ref", "color_a": "color"}, None),
        ("Approach_Lighting", "APPROACH", {"rwy_id": "ref", "element": "light_type"}, None),
        ("Taxiway_Lighting", "TAXIWAY", {"twy_id": "ref"}, None),
        ("Glideslope_Indicators", "PAPI_VASI", {"rwy_id": "ref", "unit": "light_type"}, "RED/WHITE"),
        ("Apron_Floodlights", "FLOODLIGHT", {}, "WHITE"),
        ("Rotating_Beacon", "BEACON", {}, "WHITE/GREEN"),
    ]:
        g = rd(d, icao, name)
        if g is None:
            continue
        g = g.rename(columns=ren).copy()
        g.insert(0, "light_group", grp)
        if colfix and "color" not in g.columns:
            g["color"] = colfix
        g["src_layer"] = name
        parts.append(g)
    return stack(parts, ["light_group", "light_type", "ref", "end_id", "color", "fixture", "rotation_deg", "station_ft"])


def points(d, icao):
    parts = []
    for name, typ, ren in [
        ("Airport_Reference_Point", "ARP", {"icao": "ref"}),
        ("Runway_Ends", "RUNWAY_END", {"rwy_id": "ref"}),
        ("Runway_Thresholds", "THRESHOLD", {"rwy_id": "ref"}),
        ("Runway_Designations", "DESIGNATION", {"rwy_id": "ref"}),
        ("Navaids", "NAVAID", {"navaid_id": "ref"}),
        ("Airfield_Signs", "SIGN", {}),
    ]:
        g = rd(d, icao, name)
        if g is None:
            continue
        g = g.rename(columns=ren).copy()
        g.insert(0, "point_type", typ)
        g["src_layer"] = name
        parts.append(g)
    return stack(parts, ["point_type", "ref", "end_id", "elev_ft", "text", "rotation_deg"])


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("src"); ap.add_argument("out")
    ap.add_argument("--icao", nargs="*", default=["KSTL", "KSUS", "1H0"])
    a = ap.parse_args()
    for icao in a.icao:
        n = {}
        n["Surfaces"] = write(surfaces(a.src, icao), a.out, icao, "Surfaces", "Polygon")
        n["Marking_Lines"] = write(marking_lines(a.src, icao), a.out, icao, "Marking_Lines", "LineString")
        ma = marking_areas(a.src, icao)
        if ma is not None:
            n["Marking_Areas"] = write(ma, a.out, icao, "Marking_Areas", "Polygon")
        n["Lights"] = write(lights(a.src, icao), a.out, icao, "Lights", "Point")
        n["Points"] = write(points(a.src, icao), a.out, icao, "Points", "Point")
        print(icao, n)
