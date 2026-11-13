"""Encode the largest grown pieces (new surface minus old) for an imagery overlay check in the browser.
usage: growth_preview.py OLD.gpkg NEW.gpkg N"""
import sys, json, hashlib, warnings
warnings.filterwarnings("ignore")
import geopandas as gpd
sys.path.insert(0, "/home/claude/src")
from surf_common import P, polys, tm_of, enc
a = gpd.read_file(sys.argv[1]); b = gpd.read_file(sys.argv[2]); n = int(sys.argv[3])
tm = tm_of(a[a.surface_class == "RUNWAY"]); a = a.to_crs(tm); b = b.to_crs(tm)
g = P(b.union_all().difference(a.union_all()))
ps = sorted(polys(g), key=lambda q: -q.area)
print("pieces", len(ps), "area", round(g.area))
gs = gpd.GeoSeries([q.simplify(2) for q in ps[:n]], crs=tm).to_crs(4326)
for q, q0 in zip(gs, ps[:n]):
    c = q.centroid; print(round(q0.area), round(c.x, 5), round(c.y, 5))
out = [[enc(list(q.exterior.coords))] + [enc(list(r.coords)) for r in q.interiors] for q in gs]
s = json.dumps(out, separators=(",", ":")); print(len(s), hashlib.sha256(s.encode()).hexdigest()[:12]); print(s)
