"""Surface coverage checker.

Usage: python3 check_coverage.py <Team_Boeing_STL dir> [--vectors <dir with <ICAO>_Surfaces.gpkg>] [--qa <dir for the report>]
                                 [--icao KSTL KSUS 1H0]

For each airport it checks <ICAO>_Surfaces, the single surface layer the sim reads (runways, stopways, taxiways,
aprons, shoulders):
  1. schema: EPSG:4326, one geometry type (Polygon), valid geometry, no empty features
  2. overlaps between layers and within a layer (should be ~0: one surface per point)
  3. slivers / cracks: unfilled holes in the union smaller than 50 m^2 or narrower than 1 m, and enclosed
     cracks < 1 m wide between surfaces (holes < 0.25 m2 or < 5 cm mean width = coordinate noise, counted
     as micro_holes)
  4. grass islands: interior rings of the union >= 50 m^2 (expected; counted)
Writes <qa>/coverage_report.jsonl. Exit code 1 if any overlap > 1 m^2 or any sliver is found.
"""
import os, sys, argparse, math, json
import numpy as np, geopandas as gpd, pandas as pd, shapely, pyogrio
from shapely.ops import unary_union
from shapely.geometry import Polygon, shape
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from surf_common import P, polys, tm_of

LAYERS = ["Surfaces"]


def check(root, vec, qa, icao):
    A = f"{root}/St_Louis/Data/Culture/Airfields_Boeing/{icao}/Vectors"
    rep = {"icao": icao, "layers": {}, "problems": []}
    gdfs = {}
    for name in LAYERS:
        p = f"{vec}/{icao}_{name}.gpkg"
        if not os.path.exists(p):
            p = f"{A}/{icao}_{name}.gpkg"
        if not os.path.exists(p):
            continue
        info = pyogrio.read_info(p)
        d = gpd.read_file(p)
        r = dict(features=len(d), geometry=info["geometry_type"], epsg=d.crs.to_epsg() if d.crs else None,
                 invalid=int((~d.is_valid).sum()) if len(d) else 0, empty=int(d.is_empty.sum()) if len(d) else 0)
        if len(d) and (r["epsg"] != 4326 or r["geometry"] != "Polygon" or r["invalid"] or r["empty"]):
            rep["problems"].append(f"{name}: schema {r}")
        rep["layers"][name] = r
        if len(d):
            gdfs[name] = d
    tm = tm_of(gdfs["Surfaces"][gdfs["Surfaces"].surface_class == "RUNWAY"])
    G = {k: v.to_crs(tm) for k, v in gdfs.items()}
    # overlaps
    ov = []
    names = list(G)
    U = {k: P(v.geometry.union_all()) for k, v in G.items()}
    for i, a in enumerate(names):
        # within-layer overlap
        s = sum(G[a].area) - U[a].area
        if s > 1:
            ov.append((a, a, round(s, 1)))
        for b in names[i + 1:]:
            x = U[a].intersection(U[b]).area
            if x > 1:
                ov.append((a, b, round(x, 1)))
    rep["overlaps_m2"] = ov
    if ov:
        rep["problems"].append(f"overlaps: {ov}")
    allu = P(unary_union(list(U.values())))
    holes = [Polygon(r) for p in polys(allu) for r in p.interiors]
    small = [h for h in holes if h.area < 50 or h.buffer(-0.5).is_empty]
    isl = [h for h in holes if h not in small]
    # < 0.25 m2 (half a metre square) is coordinate noise from reprojection / overlay, below any sim raster cell
    # ... and so is a hairline ring (mean width 2*area/perimeter < 5 cm) along a shared edge
    sliv = [h for h in small if h.area >= 0.25 and 2 * h.area / h.length >= 0.05]
    rep["micro_holes"] = len(small) - len(sliv)
    # cracks between touching surfaces that are not closed rings
    crack = P(allu.buffer(0.5, join_style=1).buffer(-0.5, join_style=1).difference(allu))
    # a crack is enclosed by surfaces (>= 60 % of its outline touches pavement); notches open to grass are fine
    # mean width (2*area/perimeter) < 5 cm = a shallow wobble in a long straight edge, not a crack
    crack_parts = [c for c in polys(crack) if c.area > 0.5 and 2 * c.area / c.length >= 0.05
                   and c.boundary.intersection(allu.buffer(0.05)).length >= 0.6 * c.length]
    rep["paved_m2"] = round(allu.area)
    rep["slivers"] = len(sliv) + len(crack_parts)
    rep["sliver_m2"] = round(sum(h.area for h in sliv) + sum(c.area for c in crack_parts), 1)
    rep["grass_islands"] = len(isl)
    if rep["slivers"]:
        rep["problems"].append(f"{rep['slivers']} sliver gaps ({rep['sliver_m2']} m2)")
    nv = sum(len(q.exterior.coords) + sum(len(r.coords) for r in q.interiors) for g in U.values() for q in polys(g))
    rep["vertices"] = nv
    return rep


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("root"); ap.add_argument("--vectors"); ap.add_argument("--qa", default="_working/QA")
    ap.add_argument("--icao", nargs="*", default=["KSTL", "KSUS", "1H0"])
    a = ap.parse_args()
    bad = False
    lines = []
    for i in a.icao:
        r = check(a.root, a.vectors or "", a.qa, i)
        bad |= bool(r["problems"])
        lines.append(json.dumps(r))
        print(f"{i}: paved {r['paved_m2']:,} m2 | overlaps {len(r['overlaps_m2'])} | slivers {r['slivers']} ({r['sliver_m2']} m2) | "
              f"grass islands {r['grass_islands']} | vertices {r['vertices']:,}"
              )
        for p in r["problems"]:
            print("   PROBLEM:", p)
    os.makedirs(a.qa, exist_ok=True)
    open(f"{a.qa}/coverage_report.jsonl", "w").write("\n".join(lines) + "\n")
    sys.exit(1 if bad else 0)
