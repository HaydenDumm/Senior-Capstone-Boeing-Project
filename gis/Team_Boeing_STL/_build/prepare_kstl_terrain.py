"""Run with QGIS's Python (GDAL + NumPy) before build_kstl_terrain_blender.py."""
import json
from pathlib import Path

import numpy as np
from osgeo import gdal, osr

gdal.UseExceptions()
osr.UseExceptions()
ROOT = Path(__file__).resolve().parent.parent
ELEVATION = ROOT / "St_Louis/Data/Culture/Airfields_Boeing/KSTL/Elevation"
OUT = ROOT / "_working/terrain/KSTL"
OUT.mkdir(parents=True, exist_ok=True)
sources = sorted(ELEVATION.glob("USGS*.tif"))
if not sources:
    raise RuntimeError(f"No USGS elevation GeoTIFF found in {ELEVATION}")
airport = json.loads((ROOT / "_build/adip.json").read_text(encoding="utf-8"))["STL"]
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
dem_path = OUT / "KSTL_DEM_UTM15N_10m.tif"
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

metadata = {
    "airport": "KSTL", "crs": "EPSG:32615", "horizontal_units": "metres",
    "vertical_units": "metres", "vertical_datum": "NAVD88 (USGS 1/3 arc-second DEM specification)",
    "source_files": [str(p.relative_to(ROOT)) for p in sources],
    "crop_bounds_utm": bounds, "geotransform": list(geotransform),
    "origin_easting": origin_east, "origin_northing": origin_north,
    "origin_elevation": vertical_origin, "dem_spacing_metres": 10,
    "mesh_spacing_metres": 20, "mesh_sampling": "every second DEM cell centre",
    "elevation_min_metres": float(height.min()), "elevation_max_metres": float(height.max()),
    "runways": runways,
}
np.savez_compressed(OUT / "KSTL_terrain_data.npz", height=height)
(OUT / "KSTL_terrain_metadata.json").write_text(json.dumps(metadata, indent=2), encoding="utf-8")
dem.FlushCache()
dem = None
print(json.dumps({k:v for k,v in metadata.items() if k != "runways"}, indent=2))
print("Runway references:", [r["name"] for r in runways])
