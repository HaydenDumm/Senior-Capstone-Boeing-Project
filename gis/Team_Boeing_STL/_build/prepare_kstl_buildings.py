"""Export local building footprints and terrain samples using QGIS Python."""
import json
from pathlib import Path

import numpy as np
from osgeo import ogr, osr
from shapely import contains_xy
from shapely.geometry import shape

ogr.UseExceptions()
osr.UseExceptions()
ROOT = Path(__file__).resolve().parent.parent
WORKING = ROOT / "_working/terrain/KSTL"
SOURCE = ROOT / "_working/OSM/KSTL/KSTL_OSM_Aero_Buildings.gpkg"
meta = json.loads((WORKING / "KSTL_terrain_metadata.json").read_text(encoding="utf-8"))
with np.load(WORKING / "KSTL_terrain_data.npz") as data:
    heights = data["height"]
gt = meta["geotransform"]

def elevation(x, y):
    col = (np.asarray(x)-gt[0])/gt[1]-0.5
    row = (np.asarray(y)-gt[3])/gt[5]-0.5
    if np.any((col < 0) | (col > 999) | (row < 0) | (row > 999)):
        raise RuntimeError("Building extends outside terrain")
    c = np.minimum(col.astype(int), 998)
    r = np.minimum(row.astype(int), 998)
    u, v = col-c, row-r
    return (1-v)*((1-u)*heights[r,c]+u*heights[r,c+1])+v*((1-u)*heights[r+1,c]+u*heights[r+1,c+1])

source = ogr.Open(str(SOURCE), 0)
layer = source.GetLayer()
crs_from = layer.GetSpatialRef().Clone()
crs_to = osr.SpatialReference()
crs_to.ImportFromEPSG(32615)
for crs in (crs_from, crs_to):
    crs.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
transform = osr.CoordinateTransformation(crs_from, crs_to)
buildings = []
for feature in layer:
    geom = feature.GetGeometryRef().Clone()
    geom.Transform(transform)
    if geom.GetGeometryName() != "POLYGON" or geom.GetGeometryCount() != 1 or not geom.IsValid():
        raise RuntimeError(f"Unsupported or invalid footprint: {feature.GetFID()}")
    points = np.asarray(geom.GetGeometryRef(0).GetPoints())[:, :2]
    if np.array_equal(points[0], points[-1]):
        points = points[:-1]
    polygon = shape(json.loads(geom.ExportToJson()))
    # Sample the outline densely and the interior to account for sloping ground.
    samples = []
    for start, end in zip(points, np.roll(points, -1, axis=0)):
        steps = max(1, int(np.ceil(np.linalg.norm(end-start)/10)))
        samples.extend(start+(end-start)*t for t in np.arange(steps)/steps)
    x0, y0, x1, y1 = polygon.bounds
    xx, yy = np.meshgrid(np.arange(x0, x1+1, 10), np.arange(y0, y1+1, 10))
    inside = contains_xy(polygon, xx, yy)
    samples.extend(np.column_stack((xx[inside], yy[inside])))
    samples = np.asarray(samples)
    ground = elevation(samples[:,0], samples[:,1])
    kind = feature.GetField("aeroway")
    raw_height = feature.GetField("height") or ""
    if raw_height:
        raise RuntimeError("Height tag needs explicit unit parsing before import")
    height = 12.0 if kind == "hangar" else 15.0
    local = points - [meta["origin_easting"], meta["origin_northing"]]
    buildings.append({
        "name": feature.GetField("name") or f"{kind.title()} {feature.GetFID():02d}",
        "kind": kind, "osm_id": feature.GetField("osm_id"),
        "source_fid": feature.GetFID(), "verified": int(feature.GetField("verified") or 0),
        "footprint_xy": local.tolist(), "footprint_area_m2": polygon.area,
        "centroid_xy": [polygon.centroid.x-meta["origin_easting"], polygon.centroid.y-meta["origin_northing"]],
        "height_metres": height, "height_is_placeholder": True,
        "floor_z": float(ground.max()-meta["origin_elevation"]+0.2),
        "foundation_bottom_z": float(ground.min()-meta["origin_elevation"]-0.5),
        "ground_min_metres": float(ground.min()), "ground_max_metres": float(ground.max()),
    })
assert len(buildings) == layer.GetFeatureCount() == 13
(WORKING / "KSTL_buildings.json").write_text(json.dumps({
    "source": str(SOURCE.relative_to(ROOT)), "attribution": "OpenStreetMap contributors (ODbL)",
    "crs": "EPSG:32615", "buildings": buildings,
}, indent=2), encoding="utf-8")
print("Exported", len(buildings), "footprints; no surveyed heights available.")
for b in buildings:
    print(b["name"], b["osm_id"], "height", b["height_metres"], "ground relief", round(b["ground_max_metres"]-b["ground_min_metres"],2))
