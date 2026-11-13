"""Shared loaders for step 3 (surfaces)."""
import os, math
import geopandas as gpd
import shapely
from shapely.ops import unary_union
from shapely.geometry import Polygon

FT = 0.3048


def P(g):
    g = shapely.set_precision(shapely.make_valid(g), 0.01)
    if g.geom_type == "GeometryCollection":
        g = unary_union([x for x in g.geoms if x.geom_type in ("Polygon", "MultiPolygon")])
    return g


def polys(g):
    if g is None or g.is_empty:
        return []
    if g.geom_type == "Polygon":
        return [g]
    return [p for p in getattr(g, "geoms", []) if p.geom_type == "Polygon"]


def tm_of(g):
    c = g.to_crs(4326).union_all().centroid
    return f"+proj=tmerc +lat_0={c.y} +lon_0={c.x} +k=1 +ellps=WGS84 +units=m +no_defs"


def rd(path, tm=None):
    if not os.path.exists(path):
        return None
    d = gpd.read_file(path)
    if not len(d):
        return None
    return d.to_crs(tm) if tm else d


class Airport:
    def __init__(self, root, icao, step2=None):
        self.icao = icao
        A = f"{root}/St_Louis/Data/Culture/Airfields_Boeing/{icao}/Vectors"
        W = f"{root}/_working/OSM/{icao}"
        self.A, self.W = A, W
        rw = gpd.read_file(f"{A}/{icao}_Runways.gpkg")
        self.tm = tm_of(rw)
        tm = self.tm
        self.rw = rw.to_crs(tm)
        self.rw_paved = P(self.rw[self.rw.surface != "TURF"].geometry.union_all())
        self.rw_turf = self.rw[self.rw.surface == "TURF"]
        ov = rd(f"{A}/{icao}_Runway_Overruns_Stopways.gpkg", tm)
        self.ov = P(ov.geometry.union_all()) if ov is not None else Polygon()
        sh = rd(f"{step2 or A}/{icao}_Runway_Shoulders.gpkg", tm)
        self.rsh = P(sh.geometry.union_all()) if sh is not None else Polygon()
        self.drafts = P(gpd.read_file(f"{W}/{icao}_OSM_Taxiway_Draft_Polygons.gpkg").to_crs(tm).geometry.union_all())
        ap = rd(f"{W}/{icao}_OSM_Aprons.gpkg", tm)
        self.aprons_gdf = ap
        self.aprons = P(ap.geometry.union_all()) if ap is not None else Polygon()
        cl = gpd.read_file(f"{W}/{icao}_OSM_Taxiway_Centerlines.gpkg").to_crs(tm)
        self.cl_all = cl
        self.cl = cl[cl.aeroway == "taxiway"]
        b = rd(f"{W}/{icao}_OSM_Aero_Buildings.gpkg", tm)
        self.buildings = P(b[b.geom_type.isin(["Polygon", "MultiPolygon"])].geometry.union_all()) if b is not None else Polygon()

    def base(self):
        return P(unary_union([self.rw_paved, self.ov, self.rsh, self.drafts, self.aprons]))


def enc(c):
    """Google polyline encoding (lat, lon order, 1e-6 precision) for compact browser transfer."""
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
