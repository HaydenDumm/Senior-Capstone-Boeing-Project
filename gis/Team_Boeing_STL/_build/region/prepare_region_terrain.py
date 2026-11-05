"""Build the outer terrain mesh of an airfield's 15 NM region: from the edge of the 10 km scene out to the circle.

Run with QGIS Python after prepare_terrain.py and fetch_region_data.py:  python-qgis prepare_region_terrain.py <ICAO>
Heights: the same USGS 1/3 arc-second tile as the 10 km scene, warped to a 10 m UTM grid over the region (bilinear).
Points get sparser away from the scene: 50 m within 5 km of its edge, 100 m within 12 km, 200 m beyond, plus a
point every 100 m on the circle. They are triangulated (Delaunay) together with the 10 km mesh's own edge vertices,
at its exact heights, and the triangles inside the 10 km square are dropped, so the two meshes share their seam:
no crack, no overlap. Writes _working/region/<ICAO>/<ICAO>_dem_10m.tif and <ICAO>_region_mesh.npz (vertices in
Blender metres, float32; triangles, int32).
"""
import json
import sys
from pathlib import Path

import numpy as np
from osgeo import gdal
from scipy.ndimage import map_coordinates
from scipy.spatial import Delaunay

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from airfield import ROOT, parse_args  # noqa: E402
from region_mesh import region_folder  # noqa: E402

gdal.UseExceptions()
ZONES = ((5000.0, 50.0), (12000.0, 100.0), (float("inf"), 200.0))   # (distance from the scene's edge, spacing)
EDGE_STEP = 100.0
args, field = parse_args(__doc__)
folder = region_folder(field.icao)
region = json.loads((folder / f"{field.icao}_region.json").read_text(encoding="utf-8"))
meta = json.loads(field.working("terrain_metadata.json").read_text(encoding="utf-8"))
ox, oy, oz = meta["origin_easting"], meta["origin_northing"], meta["origin_elevation"]
x0, y0, x1, y1 = region["bounds_utm"]
dem_path = folder / f"{field.icao}_dem_10m.tif"
sources = [str(p) for p in sorted((ROOT / "St_Louis/Elevation").glob("USGS*.tif"))]
gdal.Warp(str(dem_path), sources, dstSRS="EPSG:32615", outputBounds=(x0, y0, x1, y1), xRes=10, yRes=10,
          resampleAlg="bilinear", outputType=gdal.GDT_Float32, dstNodata=-999999,
          creationOptions=["COMPRESS=LZW", "TILED=YES"])
dem = gdal.Open(str(dem_path)).ReadAsArray()
rows, cols = np.mgrid[0:dem.shape[0], 0:dem.shape[1]]
in_circle = np.hypot(x0+(cols+0.5)*10-region["centre_utm"][0], y1-(rows+0.5)*10-region["centre_utm"][1]) <= region["radius_m"]+50
assert np.all(dem[in_circle] > -1000), "The USGS tiles do not cover the whole circle"
dem = np.where(dem > -1000, dem, np.median(dem[in_circle]))   # the square's corners beyond the circle are never used
del rows, cols, in_circle


def height(lx, ly):
    """DEM height (bilinear, cell centres) at Blender-local points, relative to the scene origin."""
    col = (np.asarray(lx)+ox-x0)/10-0.5
    row = (y1-(np.asarray(ly)+oy))/10-0.5
    return map_coordinates(dem, [row, col], order=1, mode="nearest")-oz


# The 10 km scene's edge: its mesh vertices on the border of its grid, at their own heights.
with np.load(field.working("mesh_triangles.npz")) as data:
    core = data["vertices"].astype(np.float64)
n = int(round(np.sqrt(len(core))))
grid = core.reshape(n, n, 3)
edge = np.concatenate((grid[0, :], grid[-1, :], grid[1:-1, 0], grid[1:-1, -1]))
cx0, cx1, cy0, cy1 = grid[..., 0].min(), grid[..., 0].max(), grid[..., 1].min(), grid[..., 1].max()
cx, cy = region["centre_local"]
radius = region["radius_m"]

# Ring points by zone, on grids aligned to the scene origin (each coarser grid is a subset of the finer one).
points = []
for k, (reach, step) in enumerate(ZONES):
    inner = ZONES[k-1][0] if k else 0.0
    xs = np.arange(np.floor((cx-radius)/step)*step, cx+radius+step, step)
    ys = np.arange(np.floor((cy-radius)/step)*step, cy+radius+step, step)
    gx, gy = np.meshgrid(xs, ys)
    gx, gy = gx.ravel(), gy.ravel()
    gap = np.maximum(np.maximum(cx0-gx, gx-cx1), np.maximum(cy0-gy, gy-cy1))   # distance outside the scene square
    keep = (gap > max(inner, 30.0)) & (gap <= reach) & (np.hypot(gx-cx, gy-cy) < radius-EDGE_STEP/2)
    points.append(np.column_stack((gx[keep], gy[keep])))
    print(f"  zone to {reach/1000:.0f} km at {step:.0f} m: {np.count_nonzero(keep)} points", flush=True)
angles = np.linspace(0, 2*np.pi, int(2*np.pi*radius/EDGE_STEP), endpoint=False)
points.append(np.column_stack((cx+radius*np.cos(angles), cy+radius*np.sin(angles))))
ring = np.concatenate(points)
xy = np.concatenate((edge[:, :2], ring))
z = np.concatenate((edge[:, 2], height(ring[:, 0], ring[:, 1])))
tri = Delaunay(xy)
simplices = tri.simplices
centroid = xy[simplices].mean(axis=1)
inside = (centroid[:, 0] > cx0) & (centroid[:, 0] < cx1) & (centroid[:, 1] > cy0) & (centroid[:, 1] < cy1)
simplices = simplices[~inside]
# Counter-clockwise from above, so every face points up.
a, b, c = (xy[simplices[:, i]] for i in range(3))
flip = ((b[:, 0]-a[:, 0])*(c[:, 1]-a[:, 1])-(b[:, 1]-a[:, 1])*(c[:, 0]-a[:, 0])) < 0
simplices[flip] = simplices[flip][:, ::-1]
# The seam: every 20 m step of the scene's edge must be an edge of the ring mesh.
edges = {tuple(sorted(e)) for t in simplices for e in ((t[0], t[1]), (t[1], t[2]), (t[2], t[0]))}
border = len(edge)
seam = np.argsort(np.arctan2(edge[:, 1]-(cy0+cy1)/2, edge[:, 0]-(cx0+cx1)/2))
missing = sum((min(i, j), max(i, j)) not in edges for i, j in zip(seam, np.roll(seam, -1)))
assert missing == 0, f"{missing} seam edges missing"
vertices = np.column_stack((xy, z)).astype(np.float32)
np.savez_compressed(folder / f"{field.icao}_region_mesh.npz", vertices=vertices, triangles=simplices.astype(np.int32))
print(f"Region mesh: {len(vertices)} vertices, {len(simplices)} triangles; seam {border} vertices shared with the "
      f"10 km scene; heights {z.min()+oz:.0f}-{z.max()+oz:.0f} m", flush=True)
