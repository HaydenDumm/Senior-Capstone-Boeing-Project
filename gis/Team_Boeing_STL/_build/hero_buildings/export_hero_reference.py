"""Export a reference pack for remodelling one hero building by hand in Blender.

Run with QGIS Python:  python-qgis export_hero_reference.py <ICAO> <osm_id> <slug>
Writes _working/hero_reference/<ICAO>/<slug>/:
  reference.json  the building frame (the hero pipeline's: origin at the footprint's minimum-rectangle centre on the
                  floor, +X along the long side; "placement" = [x, y, floor z, heading] in scene metres), its footprint
                  in that frame, and neighbouring buildings within 400 m (footprint in the frame, lidar height)
  lidar.npy       2017 lidar last-return surface, 1 m, inside the footprint grown 12 m: x, y, height above floor
  naip.png        NAIP 2022 crop, north up, 1 m, the footprint grown 150 m (reference for tracing only)
  jet_bridges.json  OSM aeroway=jet_bridge lines starting within 8 m of the footprint, in the frame, gate end first
"""
import csv
import json
import math
import sys
from pathlib import Path

import numpy as np
import shapely
from osgeo import gdal, ogr
from pyproj import Transformer

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from airfield import ROOT  # noqa: E402

gdal.UseExceptions()
ogr.UseExceptions()
icao, osm_id, slug = sys.argv[1:4]
meta = json.loads((ROOT / "_working/terrain" / icao / f"{icao}_terrain_metadata.json").read_text(encoding="utf-8"))
ox, oy, oz = meta["origin_easting"], meta["origin_northing"], meta["origin_elevation"]
to_utm = Transformer.from_crs(4326, 32615, always_xy=True)
heights = {r["osm_id"]:r for r in csv.DictReader((ROOT / "_working/lidar" / f"{icao}_building_heights.csv").open(encoding="utf-8"))}

ds = ogr.Open(str(ROOT / "St_Louis/OSM/Buildings" / f"{icao}_OSM_Buildings.gpkg"))
footprints = {}
for feature in ds.GetLayer():
    geom = shapely.from_wkb(bytes(feature.GetGeometryRef().ExportToWkb()))
    if geom.geom_type == "MultiPolygon":
        geom = max(geom.geoms, key=lambda g: g.area)   # the stored layer is MultiPolygon; keep the main part
    footprints[feature.GetField("osm_id")] = (shapely.transform(geom, lambda xy: np.column_stack(to_utm.transform(xy[:,0], xy[:,1]))),
                                              feature.GetField("name"), feature.GetField("height_m"))
target = footprints[osm_id][0]

# Frame: minimum rotated rectangle, +X along its long side.
rect = np.asarray(shapely.minimum_rotated_rectangle(target).exterior.coords)[:4]
edges = np.roll(rect, -1, axis=0)-rect
long_edge = edges[np.argmax(np.linalg.norm(edges, axis=1))]
heading = math.atan2(long_edge[1], long_edge[0])
if abs(heading) > math.pi/2:   # keep +X pointing roughly east so headings stay in -90..90 degrees
    heading -= math.copysign(math.pi, heading)
centre = rect.mean(axis=0)
cos, sin = math.cos(-heading), math.sin(-heading)


def local(geom):
    return shapely.transform(geom, lambda xy: np.column_stack(((xy[:,0]-centre[0])*cos-(xy[:,1]-centre[1])*sin,
                                                               (xy[:,0]-centre[0])*sin+(xy[:,1]-centre[1])*cos)))


def grid(path, bounds):
    warped = gdal.Warp("", str(path), format="MEM", outputBounds=bounds, xRes=1.0, yRes=1.0)
    values = warped.ReadAsArray().astype(float)
    values[values < -1000] = np.nan
    return values


x0, y0, x1, y1 = target.buffer(15).bounds
dtm = grid(ROOT / "_working/lidar" / f"{icao}_DTM_1m.tif", (x0, y0, x1, y1))
dsm = grid(ROOT / "_working/lidar" / f"{icao}_DSM_1m.tif", (x0, y0, x1, y1))
xx, yy = np.meshgrid(x0+0.5+np.arange(dtm.shape[1]), y1-0.5-np.arange(dtm.shape[0]))
ring = shapely.contains_xy(target.buffer(15).difference(target.buffer(3)), xx, yy)
floor = float(np.nanmedian(dtm[ring]))                           # apron level around the building (NAVD88)
near = shapely.contains_xy(target.buffer(12), xx, yy) & np.isfinite(dsm)
px, py = xx[near]-centre[0], yy[near]-centre[1]
points = np.column_stack((px*cos-py*sin, px*sin+py*cos, dsm[near]-floor)).astype(np.float32)

out = ROOT / "_working/hero_reference" / icao / slug
out.mkdir(parents=True, exist_ok=True)
np.save(out / "lidar.npy", points)
neighbours = []
for other_id, (geom, name, h) in footprints.items():
    if other_id == osm_id or geom.distance(target) > 400:
        continue
    lidar = heights.get(other_id, {})
    height = float(lidar["height_m"]) if lidar.get("status") == "ok" else float(h or 8)
    neighbours.append({"osm_id":other_id, "name":name or "", "height":round(height, 1),
                       "footprint":np.round(np.asarray(local(geom).exterior.coords)[:-1], 2).tolist()})

# Aerial crop, north up, for tracing.
bx0, by0, bx1, by1 = target.buffer(150).bounds
crop = gdal.Warp("", str(sorted((ROOT / "St_Louis/Imagery").glob(f"{icao}_NAIP_*_1m.tif"))[-1]), format="MEM",
                 outputBounds=(bx0, by0, bx1, by1), xRes=1.0, yRes=1.0)
gdal.Translate(str(out / "naip.png"), crop, format="PNG")
for extra in out.glob("*.aux.xml"):
    extra.unlink()
target_local = local(target)
info = {"icao":icao, "osm_id":osm_id, "slug":slug, "name":footprints[osm_id][1] or slug,
        "placement":[float(centre[0]-ox), float(centre[1]-oy), round(floor-oz, 3), heading],
        "heading_degrees":round(math.degrees(heading), 2), "floor_navd88":round(floor, 2),
        "length":round(float(np.ptp(np.asarray(target_local.exterior.coords)[:,0])), 1),
        "width":round(float(np.ptp(np.asarray(target_local.exterior.coords)[:,1])), 1),
        "footprint":np.round(np.asarray(target_local.exterior.coords)[:-1], 2).tolist(),
        "lidar_p50":round(float(np.median(points[shapely.contains_xy(target_local, points[:,0], points[:,1]), 2])), 1),
        "lidar_p95":round(float(np.percentile(points[shapely.contains_xy(target_local, points[:,0], points[:,1]), 2], 95)), 1),
        "naip":{"file":"naip.png", "centre_offset":[float((bx0+bx1)/2-centre[0]), float((by0+by1)/2-centre[1])],
                "size":[float(bx1-bx0), float(by1-by0)], "source":"USDA NAIP 2022 (public domain), reference only"},
        "neighbours":neighbours}
(out / "reference.json").write_text(json.dumps(info), encoding="utf-8")

# Jet bridges (OSM aeroway=jet_bridge lines) starting within 8 m of the footprint, in the frame, gate end first
bridges = []
lines = ogr.Open(str(ROOT / "_working/OSM" / icao / f"{icao}_OSM_Other_Lines.gpkg"))
for feature in lines.GetLayer():
    if feature.GetField("aeroway") != "jet_bridge":
        continue
    line = local(shapely.transform(shapely.from_wkb(bytes(feature.GetGeometryRef().ExportToWkb())),
                                   lambda xy: np.column_stack(to_utm.transform(xy[:,0], xy[:,1]))))
    coords = np.asarray(line.coords)
    if shapely.Point(coords[-1]).distance(target_local) < shapely.Point(coords[0]).distance(target_local):
        coords = coords[::-1]
    if shapely.Point(coords[0]).distance(target_local) < 8:
        bridges.append({"ref":feature.GetField("ref") or "", "osm_id":feature.GetField("osm_id"),
                        "path":np.round(coords, 2).tolist()})
(out / "jet_bridges.json").write_text(json.dumps(bridges), encoding="utf-8")
print(f"{info['name']}: {info['length']} x {info['width']} m, heading {info['heading_degrees']} deg, floor "
      f"{info['floor_navd88']} m, roof p50 {info['lidar_p50']} m / p95 {info['lidar_p95']} m, {len(points)} lidar points, "
      f"{len(neighbours)} neighbours, {len(bridges)} jet bridges -> {out}")
