"""Spec for the browser fill pass: zone = pockets enclosed by the airfield surfaces (closing by 100 m minus the
surfaces), inside the OSM aerodrome boundary, minus OSM buildings; holes = surfaces. The browser marks every
cell that is not vegetation. usage: fill_spec.py ICAO SURF_DIR"""
import sys, json, math
import geopandas as gpd
from shapely.ops import unary_union
from surf_common import *
icao, D = sys.argv[1], sys.argv[2]
a = Airport('/mnt/user-data/uploads/Team_Boeing_STL', icao, D)
S = [a.rw_paved, a.ov]
g = rd(f"{D}/{icao}_Airfield_Surfaces.gpkg", a.tm)
S.append(g.geometry.union_all())
surf = P(unary_union(S))
outer = P(surf.buffer(100, join_style=1).buffer(-100, join_style=1))
bd = rd(f"/mnt/user-data/uploads/Team_Boeing_STL/_working/OSM/{icao}/{icao}_OSM_Aerodrome_Boundary.gpkg", a.tm)
if bd is not None:
    outer = P(outer.intersection(P(bd.geometry.union_all()).buffer(20)))
outer = P(outer.buffer(2).difference(a.buildings)).simplify(4)
holes = P(surf.buffer(0.5)).simplify(4)
CELL = 3.0 if icao == "KSTL" else 2.0
def rings(g):
    g = gpd.GeoSeries([g], crs=a.tm).to_crs(4326).iloc[0]
    out = []
    for p in polys(g):
        out.append(enc(p.exterior.coords)); out += [enc(i.coords) for i in p.interiors]
    return out, g.bounds
ro, b = rings(outer)
rh, _ = rings(holes)
lat0 = b[3] + 1e-5; lon0 = b[0] - 1e-5
dlat = CELL / 111320; dlon = CELL / (111320 * math.cos(math.radians((b[1] + b[3]) / 2)))
nx = math.ceil((b[2] - lon0) / dlon) + 1; ny = math.ceil((lat0 - b[1]) / dlat) + 1
spec = dict(icao=icao, lon0=lon0, lat0=lat0, dlon=dlon, dlat=dlat, nx=nx, ny=ny, z=18, rings=ro, holes=rh, minCells=12)
json.dump(spec, open(f'/home/claude/qa/{icao}_fill_grid.json', 'w'))
print(json.dumps(spec, separators=(',', ':')))
print(icao, nx, ny, len(ro), len(rh), round((outer.area - outer.intersection(holes).area) / 1e6, 2), 'km2', file=sys.stderr)
