"""Give back to grass the surface pieces that sit on grass: candidate pieces are coverage lying > 3 m inside what the
imagery-grown v4 build mapped as grass; the browser sampled each piece (1.5 m grid) and those >= 60 % grass are
carved back to the v4 grass line. Runways, stopways and the buffered taxiway pavement never move.
usage: carve_grass.py SURF.gpkg PIECES.gpkg GREEN_PCT.json V4.gpkg HARD_TAXIWAY.gpkg OUT.gpkg"""
import os, sys, os, json, warnings
warnings.filterwarnings("ignore")
import geopandas as gpd
from shapely.ops import unary_union
sys.path.insert(0, "/home/claude/src")
from surf_common import P, polys, tm_of
src, pcs_p, pct_p, v4_p, hard_p, dst = sys.argv[1:7]
s = gpd.read_file(src); tm = tm_of(s[s.surface_class == "RUNWAY"]); s = s.to_crs(tm).reset_index(drop=True)
pcs = gpd.read_file(pcs_p).to_crs(tm); pct = json.load(open(pct_p))
v4 = P(gpd.read_file(v4_p).to_crs(tm).union_all()); G4 = P(v4.envelope.buffer(300).difference(v4))
hb = gpd.read_file(hard_p).to_crs(tm)
HARD = P(unary_union(list(s[s.surface_class.isin(["RUNWAY", "STOPWAY"])].geometry) + list(hb[hb.surface_class == "TAXIWAY"].geometry)))
flag = [g for g, (n, gr, pv) in zip(pcs.geometry, pct) if gr >= 60]
R = P(G4.intersection(P(unary_union([g.buffer(4) for g in flag]))))
R = P(R.buffer(2, join_style="round").buffer(-2, join_style="round"))
R = P(R.buffer(-1.5, join_style="round").buffer(1.5, join_style="round")).difference(HARD.buffer(0.05))
gpd.GeoDataFrame(geometry=[R], crs=tm).to_file(dst.replace(".gpkg", "_R.gpkg"), driver="GPKG")
geoms = []
for _, r in s.iterrows():
    g = r.geometry
    if r.surface_class not in ("RUNWAY", "STOPWAY"):
        g = P(P(g).difference(R))
        g = P(g.buffer(-0.5, join_style="mitre").buffer(0.5, join_style="mitre")) if not g.is_empty else g
        g = P(g.intersection(r.geometry.buffer(0.01)))
    geoms.append(g)
s["geometry"] = geoms
rows = []
for _, r in s.iterrows():
    for q in polys(P(r.geometry)):
        if q.area >= 1:
            d = r.to_dict(); d["geometry"] = q; rows.append(d)
o = gpd.GeoDataFrame(rows, geometry="geometry", crs=tm)
if os.path.exists(dst):
    os.remove(dst)
o.to_crs(4326).to_file(dst, layer=os.environ.get("ICAO", "KSTL") + "_Surfaces", driver="GPKG", geometry_type="Polygon")
print(f"flagged {len(flag)} pieces | carved {R.area:.0f} m2 region | features {len(o)}")
