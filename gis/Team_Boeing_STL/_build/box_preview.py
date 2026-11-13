"""Encode the surface union clipped to a box around (lon, lat) for an imagery overlay in the browser.
usage: box_preview.py SURF.gpkg lon lat half_m [simplify]"""
import sys, json, hashlib, warnings
warnings.filterwarnings("ignore")
import geopandas as gpd
from shapely.geometry import box, Point
sys.path.insert(0, "/home/claude/src")
from surf_common import P, polys, tm_of, enc
f, lon, lat, half = sys.argv[1], float(sys.argv[2]), float(sys.argv[3]), float(sys.argv[4])
tol = float(sys.argv[5]) if len(sys.argv) > 5 else 0.5
s = gpd.read_file(f); tm = tm_of(s[s.surface_class == "RUNWAY"])
c = gpd.GeoSeries([Point(lon, lat)], crs=4326).to_crs(tm)[0]
u = P(s.to_crs(tm).union_all()).intersection(box(c.x - half, c.y - half, c.x + half, c.y + half))
g = gpd.GeoSeries([q.simplify(tol) for q in polys(P(u))], crs=tm).to_crs(4326)
out = [[enc(list(q.exterior.coords))] + [enc(list(r.coords)) for r in q.interiors] for q in g]
t = json.dumps(out, separators=(",", ":")); print(len(t), hashlib.sha256(t.encode()).hexdigest()[:12]); print(t)
