"""Final clean-up of <ICAO>_Surfaces:
  1. fill every hole that is not a grass island (imagery check: < 70 % grass, or too small to sample) with the
     neighbouring surface class (longest shared edge);
  2. merge pieces of the same surface_class + ref (shoulders: same class) into single polygons.
usage: finalize_surfaces.py IN_DIR OUT_DIR HOLE_DIR [--icao ...]   (HOLE_DIR has <ICAO>_holes.json, <ICAO>_holeres.json)
"""
import sys, os, json, argparse
import numpy as np, pandas as pd, geopandas as gpd, shapely
from shapely.geometry import Polygon
from shapely.ops import unary_union
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from surf_common import P, polys, tm_of

GRASS_MAX = float(os.environ.get("GRASS_MAX", 0.7))
COLS = ["surface_class", "ref", "surface", "width_ft", "length_ft", "movement_area", "src", "src_date", "method",
        "verified", "notes"]


def run(icao, ind, outd, hd):
    s = gpd.read_file(f"{ind}/{icao}_Surfaces.gpkg")
    tm = tm_of(s[s.surface_class == "RUNWAY"])
    s = s.to_crs(tm)
    u = P(s.geometry.union_all())
    holes = [Polygon(r) for p in polys(u) for r in p.interiors]
    holes = [h for h in holes if h.area >= 1]
    res = json.load(open(f"{hd}/{icao}_holeres.json"))
    area = json.load(open(f"{hd}/{icao}_holes.json"))["area"]
    assert len(res) == len(holes) and all(abs(a - round(h.area)) <= 1 for a, h in zip(area, holes)), "hole list changed"
    fill = [h for h, r in zip(holes, res) if r[0] == -1 or r[1] < GRASS_MAX]
    # neighbour class by shared edge
    parts = list(s.geometry); tree = shapely.STRtree(parts)
    add = {}
    for h in fill:
        best, bl = None, 0
        for j in tree.query(h.buffer(0.1)):
            l = h.exterior.intersection(parts[j].buffer(0.1)).length
            if l > bl and s.iloc[j].surface_class != "RUNWAY":
                best, bl = j, l
        if best is None:
            best = int(tree.query(h.buffer(0.1))[0])
        add.setdefault(best, []).append(h)
    s = s.copy()
    for j, hs in add.items():
        s.iloc[j, s.columns.get_loc("geometry")] = P(unary_union([s.geometry.iloc[j]] + hs))
    # merge same class + ref (shoulders by class only)
    s["ref"] = s["ref"].fillna("").astype(str)
    key = s.apply(lambda r: (r.surface_class, "" if r.surface_class.endswith("SHOULDER") else r.ref), axis=1)
    rows = []
    for (cls, ref), g in s.groupby(key):
        geom = P(unary_union(list(g.geometry)))
        base = g.iloc[g.geometry.area.argmax()].to_dict()
        base["ref"] = ref
        meth = sorted(set(str(m) for m in g.method if pd.notna(m)))
        base["method"] = "+".join(meth)[:80]
        if cls.endswith("SHOULDER"):
            base["width_ft"] = None
            base["notes"] = ("Paved shoulder, imagery-measured (taxiway shoulders 10-41 ft, runway shoulders 27-28 ft); "
                             "merged from the per-taxiway/per-runway pieces.")
        elif cls == "TAXIWAY":
            base["notes"] = ("Taxiway pavement incl. fillets and imagery-detected paved areas joined to it"
                             + (f"; designator {ref}." if ref else "; no designator in OSM."))
        elif cls == "APRON":
            base["notes"] = "Apron / ramp pavement (OSM outline + imagery-detected pavement). Non-movement assumed."
        for q in polys(geom):
            if q.area < 1:
                continue
            d = dict(base); d["geometry"] = q; rows.append(d)
    g = gpd.GeoDataFrame(rows, geometry="geometry", crs=tm)
    extra = [c for c in g.columns if c not in COLS and c != "geometry"]
    g = g[COLS + extra + ["geometry"]].to_crs(4326)
    order = {"RUNWAY": 0, "STOPWAY": 1, "TAXIWAY": 2, "APRON": 3, "RUNWAY_SHOULDER": 4, "TAXIWAY_SHOULDER": 5}
    g = g.sort_values(["surface_class", "ref"], key=lambda c: c.map(order) if c.name == "surface_class" else c).reset_index(drop=True)
    os.makedirs(outd, exist_ok=True)
    p = f"{outd}/{icao}_Surfaces.gpkg"
    if os.path.exists(p):
        os.remove(p)
    g.to_file(p, layer=f"{icao}_Surfaces", driver="GPKG", geometry_type="Polygon")
    print(icao, "filled holes", len(fill), round(sum(h.area for h in fill)), "m2 | features", len(s), "->", len(g),
          g.surface_class.value_counts().to_dict())


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("ind"); ap.add_argument("outd"); ap.add_argument("hd")
    ap.add_argument("--icao", nargs="*", default=["KSTL", "KSUS", "1H0"])
    a = ap.parse_args()
    for i in a.icao:
        run(i, a.ind, a.outd, a.hd)
