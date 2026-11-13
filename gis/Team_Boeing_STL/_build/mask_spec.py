"""Zone + grid spec for the browser pavement classifier. usage: mask_spec.py ICAO -> prints JSON, writes /home/claude/qa/<ICAO>_grid.json"""
import sys, json, math
import geopandas as gpd
from surf_common import *
from shapely.ops import unary_union
sys.path.insert(0, '/home/claude/src')

def enc(c):
    out, px, py = [], 0, 0
    for x, y in c:
        ix, iy = round(x * 1e6), round(y * 1e6)
        for v in (iy - py, ix - px):
            v = ~(v << 1) if v < 0 else v << 1
            while v >= 0x20:
                out.append(chr((0x20 | (v & 0x1f)) + 63)); v >>= 5
            out.append(chr(v + 63))
        px, py = ix, iy
    return "".join(out)

icao = sys.argv[1]; CELL = {"KSTL": 3.0}.get(sys.argv[1], 2.0)
a = Airport('/mnt/user-data/uploads/Team_Boeing_STL', icao, '/mnt/user-data/outputs/gis_steps/step2')
R = {'KSTL': 40, 'KSUS': 30, '1H0': 25}[icao]
base = a.base()
tsh = rd('/mnt/user-data/outputs/gis_steps/step2/KSTL_Taxiway_Shoulders.gpkg', a.tm) if icao == 'KSTL' else None
b2 = P(base.union(tsh.union_all())) if tsh is not None else base
pockets = P(b2.buffer(R, join_style=1).buffer(-R, join_style=1).difference(b2))
band = P(unary_union([a.drafts, a.aprons]).buffer(14, join_style=1))
z = P(unary_union([pockets, band]).difference(base).difference(a.buildings)).buffer(3).simplify(3.0)
g = gpd.GeoSeries([z], crs=a.tm).to_crs(4326).iloc[0]
b = g.bounds
lat0 = b[3] + 1e-5; lon0 = b[0] - 1e-5
dlat = CELL / 111320; dlon = CELL / (111320 * math.cos(math.radians((b[1] + b[3]) / 2)))
nx = math.ceil((b[2] - lon0) / dlon) + 1; ny = math.ceil((lat0 - b[1]) / dlat) + 1
rings = []
for p in polys(g):
    rings.append(enc(p.exterior.coords))
    rings += [enc(i.coords) for i in p.interiors]
spec = dict(icao=icao, lon0=lon0, lat0=lat0, dlon=dlon, dlat=dlat, nx=nx, ny=ny, z=18, rings=rings)
json.dump(spec, open(f'/home/claude/qa/{icao}_grid.json', 'w'))
print(json.dumps(spec, separators=(',', ':')))
print(icao, nx, ny, len(rings), file=sys.stderr)
