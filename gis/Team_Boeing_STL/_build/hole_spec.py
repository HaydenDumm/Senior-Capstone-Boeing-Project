"""Holes in the union of <ICAO>_Surfaces as encoded rings for the browser hole check. usage: hole_spec.py ICAO SURF_DIR OUT_JSON"""
import sys, json
sys.path.insert(0, "/home/claude/cons")
import geopandas as gpd
from shapely.geometry import Polygon
from surf_common import P, polys, tm_of, enc
icao, D, out = sys.argv[1], sys.argv[2], sys.argv[3]
s = gpd.read_file(f"{D}/{icao}_Surfaces.gpkg")
tm = tm_of(s[s.surface_class == "RUNWAY"])
u = P(s.to_crs(tm).geometry.union_all())
holes = [Polygon(r) for p in polys(u) for r in p.interiors]
holes = [h for h in holes if h.area >= 1]
g = gpd.GeoSeries([h.simplify(1.0) for h in holes], crs=tm).to_crs(4326)
spec = dict(icao=icao, holes=[enc(list(h.exterior.coords)) for h in g], area=[round(h.area) for h in holes])
json.dump(spec, open(out, "w"), separators=(",", ":"))
print(icao, len(holes), round(sum(h.area for h in holes)), len(json.dumps(spec)))
