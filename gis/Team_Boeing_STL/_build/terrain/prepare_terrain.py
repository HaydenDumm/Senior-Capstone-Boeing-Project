"""Crop the USGS DEM to 10 x 10 km around an airfield and export the terrain every later step uses.

Run with QGIS Python:  python-qgis prepare_terrain.py <ICAO>
Writes _working/terrain/<ICAO>/:
  <ICAO>_DEM_UTM15N_10m.tif       10 m DEM in UTM 15N (also shown in the QGIS project)
  <ICAO>_terrain_data.npz         the same heights as an array
  <ICAO>_terrain_metadata.json    origin, bounds and draped FAA runway outlines
  <ICAO>_mesh_triangles.npz       20 m Blender terrain mesh, two triangles per grid square
  <ICAO>_lidar_delta.npz          how far the 2017 lidar ground moved the DEM (lidar_ground.py), on the 10 m grid
The DEM GeoTIFF stays the USGS DEM; the heights, mesh and runway outlines use it with the lidar ground blended in.
"""
import json
import sys
from pathlib import Path

import numpy as np
from osgeo import gdal, osr

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from airfield import ROOT, parse_args  # noqa: E402
from lidar_ground import blend, lidar_delta  # noqa: E402

gdal.UseExceptions()
osr.UseExceptions()
args, field = parse_args(__doc__)
field.work.mkdir(parents=True, exist_ok=True)
# The 1/3 arc-second tile is stored once in St_Louis/Elevation and covers all three airfields.
sources = sorted({p.name: p for p in (ROOT / "St_Louis/Elevation").glob("USGS*.tif")}.values())
if not sources:
    raise RuntimeError("No USGS elevation GeoTIFF in St_Louis/Elevation (download link: top-level README)")
airport = field.adip()
geographic = osr.SpatialReference()
geographic.ImportFromEPSG(4326)
projected = osr.SpatialReference()
projected.ImportFromEPSG(32615)
for crs in (geographic, projected):
    crs.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
transform = osr.CoordinateTransformation(geographic, projected)
east, north, _ = transform.TransformPoint(airport["arpLongitude"], airport["arpLatitude"])
origin_east, origin_north = round(east / 10) * 10, round(north / 10) * 10
bounds = [origin_east - 5000, origin_north - 5000, origin_east + 5000, origin_north + 5000]
dem_path = field.working("DEM_UTM15N_10m.tif")
dem = gdal.Warp(
    str(dem_path), [str(p) for p in sources], format="GTiff",
    dstSRS="EPSG:32615", outputBounds=bounds, xRes=10, yRes=10,
    resampleAlg="bilinear", outputType=gdal.GDT_Float32, dstNodata=-999999,
    creationOptions=["COMPRESS=LZW", "TILED=YES"],
)
if dem is None:
    raise RuntimeError("DEM reprojection failed")
height = dem.ReadAsArray()
if not np.all(np.isfinite(height) & (height != -999999)):
    raise RuntimeError("The selected DEM tiles do not cover the full 10 km crop")
assert height.shape == (1000, 1000), height.shape
geotransform = dem.GetGeoTransform()
vertical_origin = float(round(float(height[500, 500]) / 10) * 10)
# The 2012 DEM is metres off around the airfield (KSTL runway ends up to 16 m from the FAA survey); the 2017 lidar
# ground replaces it inside the lidar coverage, fading back to the DEM outside (lidar_ground.py). The origin above is
# taken before this, so re-running keeps every scene's origin. The change is saved for warp_to_lidar_blender.py.
lidar = lidar_delta(ROOT, field.icao, geotransform, height.shape)
delta = blend(height.astype(np.float64), lidar) if lidar is not None else np.zeros(height.shape)
height = (height + delta).astype(np.float32)
np.savez_compressed(field.working("lidar_delta.npz"), delta=delta.astype(np.float32), geotransform=np.array(geotransform),
                    origin=np.array([origin_east, origin_north, vertical_origin]))

def sample_height(easting, northing):
    col = (easting - geotransform[0]) / 10 - 0.5
    row = (geotransform[3] - northing) / 10 - 0.5
    if not (0 <= col <= 999 and 0 <= row <= 999):
        raise RuntimeError("Runway lies outside the DEM crop")
    c, r = min(int(col), 998), min(int(row), 998)
    u, v = col - c, row - r
    return float((1-v)*((1-u)*height[r,c]+u*height[r,c+1]) + v*((1-u)*height[r+1,c]+u*height[r+1,c+1]))

# Outline references follow the DEM; they are not final runway pavement surfaces.
runways = []
for runway in airport["runways"]:
    # Source is a simple FAA surveyed polygon encoded as EWKT.
    ring = runway["surface"].split("((", 1)[1].split("))", 1)[0]
    corners = [transform.TransformPoint(*map(float, item.split()[:2]))[:2] for item in ring.split(",")]
    points = []
    for start, end in zip(corners, corners[1:]):
        distance = float(np.hypot(end[0]-start[0], end[1]-start[1]))
        steps = max(1, int(np.ceil(distance / 20)))
        for t in np.arange(steps) / steps:
            x, y = start[0] + t*(end[0]-start[0]), start[1] + t*(end[1]-start[1])
            points.append([x-origin_east, y-origin_north, sample_height(x,y)-vertical_origin+1.0])
    runways.append({"name": runway["runwayIdentifier"], "points": points})

# Blender mesh: every second DEM cell centre (20 m), split into triangles that later steps drape onto.
mesh_heights = height[::2, ::2] - vertical_origin
n = mesh_heights.shape[0]
x = geotransform[0] + (np.arange(n)*2 + 0.5)*geotransform[1] - origin_east
y = geotransform[3] + (np.arange(n)*2 + 0.5)*geotransform[5] - origin_north
xx, yy = np.meshgrid(x, y)
vertices = np.column_stack((xx.ravel(), yy.ravel(), mesh_heights.ravel())).astype(np.float32)
index = np.arange(n*n).reshape(n, n)
tl, bl, br, tr = index[:-1,:-1], index[1:,:-1], index[1:,1:], index[:-1,1:]
triangles = np.stack((np.stack((tl,bl,br),-1), np.stack((tl,br,tr),-1)), axis=2).reshape(-1,3).astype(np.int32)

metadata = {
    "airport": field.icao, "crs": "EPSG:32615", "horizontal_units": "metres",
    "vertical_units": "metres", "vertical_datum": "NAVD88 (USGS 1/3 arc-second DEM specification)",
    "lidar_ground": ("2017 USGS lidar ground blended in (lidar_ground.py): change "
                     f"{float(delta.min()):+.2f} to {float(delta.max()):+.2f} m") if lidar is not None else "none",
    "source_files": [str(p.relative_to(ROOT)) for p in sources],
    "crop_bounds_utm": bounds, "geotransform": list(geotransform),
    "origin_easting": origin_east, "origin_northing": origin_north,
    "origin_elevation": vertical_origin, "dem_spacing_metres": 10,
    "mesh_spacing_metres": 20, "mesh_sampling": "every second DEM cell centre",
    "elevation_min_metres": float(height.min()), "elevation_max_metres": float(height.max()),
    "runways": runways,
}
np.savez_compressed(field.working("terrain_data.npz"), height=height)
np.savez_compressed(field.working("mesh_triangles.npz"), vertices=vertices, triangles=triangles)
field.working("terrain_metadata.json").write_text(json.dumps(metadata, indent=2), encoding="utf-8")
dem.FlushCache()
dem = None
print(json.dumps({k:v for k,v in metadata.items() if k != "runways"}, indent=2))
print("Runway references:", [r["name"] for r in runways])
print("Mesh:", len(vertices), "vertices,", len(triangles), "triangles")
