"""Find every tree in an airfield's 15 NM region from canopy-height data, and give each a native species.

Run with QGIS Python after fetch_region_data.py and prepare_region_terrain.py:  python-qgis prepare_region_trees.py <ICAO>
Positions and heights (no tree is invented):
  - Meta & WRI global canopy height 2024 (~1.2 m Web Mercator pixels, CC BY 4.0) over the whole circle;
  - the 2017 USGS 3DEP lidar (1 m, surface minus ground) over the airfield where it exists, which replaces the
    canopy map there. OSM building footprints are masked out of the lidar (its surface includes roofs).
  A tree is a local maximum of the canopy (smoothed 1 px) at least MIN_HEIGHT tall and the highest point within
  CROWN_GAP; canopy narrower than ~3 m (poles, wires, cranes) is opened away first. Trees on water are dropped.
Species, from USGS NLCD 2021 (30 m) at the tree, its distance to water (ESA WorldCover water) and its height, as
weighted draws (seeded, so reruns agree) among five Missouri natives (vegetation assets, build_vegetation_assets_blender.py):
  white oak, sugar maple, eastern red cedar, American sycamore, flowering dogwood.
  Deciduous forest: oak and maple, dogwood in the understorey; evergreen: red cedar; mixed: cedar, oak, maple;
  woody and emergent wetlands and anything within 60 m of water: sycamore first (floodplain); developed land: yard
  and street trees (maple, oak, dogwood, cedar); fields and grassland: fencerow cedar and oak. Dogwood only under
  9 m, cedar rarely over 16 m, sycamore rarely under 10 m.
Ground heights come from the scene's 10 km terrain (terrain_mesh.py) or the outer ring (region_mesh.py).
Writes _working/region/<ICAO>/<ICAO>_trees.npz: x, y, z (Blender metres, ground), height (m), species (0-4),
heading (radians), source (0 canopy map, 1 lidar).
"""
import json
import math
import sys
from pathlib import Path

import numpy as np
import shapely
from osgeo import gdal, ogr, osr
from scipy import ndimage

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from airfield import ROOT, parse_args  # noqa: E402
from region_mesh import RegionMesh, region_folder  # noqa: E402
from terrain_mesh import TerrainMesh  # noqa: E402

gdal.UseExceptions()
ogr.UseExceptions()
SPECIES = ("white_oak", "sugar_maple", "eastern_red_cedar", "american_sycamore", "flowering_dogwood")
MIN_HEIGHT = 4.0      # m
CROWN_GAP = 8.0       # m: no two trees' tops closer than this (about one crown across)
RIPARIAN = 60.0       # m from water
BAND = 2048           # canopy rows per pass
# NLCD class -> weights for (oak, maple, cedar, sycamore, dogwood)
WEIGHTS = {41: (0.50, 0.35, 0.02, 0.05, 0.08), 42: (0.15, 0.0, 0.85, 0.0, 0.0), 43: (0.40, 0.25, 0.35, 0.0, 0.0),
           90: (0.10, 0.30, 0.0, 0.60, 0.0), 95: (0.05, 0.25, 0.0, 0.70, 0.0),
           21: (0.30, 0.40, 0.10, 0.05, 0.15), 22: (0.30, 0.40, 0.10, 0.05, 0.15), 23: (0.30, 0.45, 0.10, 0.05, 0.10),
           24: (0.25, 0.50, 0.10, 0.05, 0.10)}
DEFAULT = (0.40, 0.15, 0.40, 0.0, 0.05)   # fields, pasture, grassland, shrub, barren: fencerows
args, field = parse_args(__doc__)
folder = region_folder(field.icao)
region = json.loads((folder / f"{field.icao}_region.json").read_text(encoding="utf-8"))
x0, y0, x1, y1 = region["bounds_utm"]
cx, cy, radius = *region["centre_utm"], region["radius_m"]
ox, oy = region["origin_easting"], region["origin_northing"]
utm = osr.SpatialReference()
utm.ImportFromEPSG(32615)
utm.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)


def grid(path):
    ds = gdal.Open(str(path))
    return ds.ReadAsArray(), ds.GetGeoTransform()


def sample(array, gt, x, y):
    col = np.clip(((x-gt[0])/gt[1]).astype(int), 0, array.shape[1]-1)
    row = np.clip(((y-gt[3])/gt[5]).astype(int), 0, array.shape[0]-1)
    return array[row, col]


def rasterize(geoms, gt, shape):
    target = gdal.GetDriverByName("MEM").Create("", shape[1], shape[0], 1, gdal.GDT_Byte)
    target.SetGeoTransform(gt)
    target.SetProjection(utm.ExportToWkt())
    memory = ogr.GetDriverByName("MEM").CreateDataSource("")
    layer = memory.CreateLayer("m", utm, ogr.wkbUnknown)
    for geom in geoms:
        feature = ogr.Feature(layer.GetLayerDefn())
        feature.SetGeometry(ogr.CreateGeometryFromWkb(shapely.to_wkb(geom)))
        layer.CreateFeature(feature)
    gdal.RasterizeLayer(target, [1], layer, burn_values=[1], options=["ALL_TOUCHED=TRUE"])
    return target.ReadAsArray().astype(bool)


def tops(chm, pixel):
    """Row, column and height of each tree top in a canopy-height array (metres) with `pixel`-metre cells."""
    canopy = chm >= MIN_HEIGHT
    canopy = ndimage.binary_opening(canopy, structure=np.ones((3, 3), bool))   # drop poles and wires
    smooth = ndimage.gaussian_filter(np.where(canopy, chm, 0).astype(np.float32), 1.0)
    size = max(3, int(round(CROWN_GAP/pixel)) | 1)
    peak = (smooth == ndimage.maximum_filter(smooth, size=size)) & canopy & (smooth >= MIN_HEIGHT)
    rows, cols = np.nonzero(peak)
    return rows, cols, chm[rows, cols].astype(np.float32)


# ---- Water (WorldCover) and the lidar's extent
worldcover, wc_gt = grid(folder / f"{field.icao}_worldcover_10m.tif")
water = worldcover == 80
water_distance = ndimage.distance_transform_edt(~water)*10.0
nlcd, nlcd_gt = grid(folder / f"{field.icao}_nlcd_30m.tif")
lidar_dsm = ROOT / "_working/lidar" / f"{field.icao}_DSM_1m.tif"
lidar_box = None
xs, ys, hs, src = [], [], [], []
if lidar_dsm.exists():
    dsm_ds = gdal.Open(str(lidar_dsm))
    dsm, gt = dsm_ds.ReadAsArray().astype(np.float32), dsm_ds.GetGeoTransform()
    dtm_ds = gdal.Open(str(ROOT / "_working/lidar" / f"{field.icao}_DTM_1m.tif"))
    dtm = dtm_ds.ReadAsArray().astype(np.float32)
    nodata = dtm_ds.GetRasterBand(1).GetNoDataValue()
    chm = np.where((dtm != nodata) & (dsm > -1000), dsm-dtm, 0)
    feet = []
    for name in ("Aero_Buildings", "Surrounding_Buildings"):
        path = field.osm / f"{field.icao}_OSM_{name}.gpkg"
        if not path.exists():
            continue
        ds = ogr.Open(str(path))
        lyr = ds.GetLayer()
        to_utm = osr.CoordinateTransformation(lyr.GetSpatialRef(), utm)
        for feature in lyr:
            g = feature.GetGeometryRef().Clone()
            g.Transform(to_utm)
            feet.append(shapely.from_wkb(bytes(g.ExportToWkb())).buffer(1.5))
        ds = None
    chm[rasterize(feet, gt, chm.shape)] = 0
    rows, cols, heights = tops(chm, gt[1])
    lx, ly = gt[0]+(cols+0.5)*gt[1], gt[3]+(rows+0.5)*gt[5]
    valid = dtm != nodata
    lidar_box = (gt[0], gt[3]+gt[5]*chm.shape[0], gt[0]+gt[1]*chm.shape[1], gt[3])
    xs.append(lx); ys.append(ly); hs.append(heights); src.append(np.ones(len(lx), np.uint8))
    print(f"Lidar: {len(lx)} trees over {chm.shape[1]} x {chm.shape[0]} m ({len(feet)} building footprints masked)", flush=True)
    del dsm, dtm, chm, valid

# ---- Canopy-height tiles, band by band (whole rows are one block in these files)
for tile in region["chm_tiles"]:
    ds = gdal.Open(str(folder.parent / "chm" / f"{tile}.tif"))
    gt = ds.GetGeoTransform()
    merc = osr.SpatialReference(wkt=ds.GetProjection())
    merc.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    to_utm = osr.CoordinateTransformation(merc, utm)
    back = osr.CoordinateTransformation(utm, merc)
    corners = np.array([back.TransformPoint(x, y)[:2] for x, y in ((x0, y0), (x0, y1), (x1, y0), (x1, y1))])
    c0 = max(0, int((corners[:, 0].min()-gt[0])/gt[1])); c1 = min(ds.RasterXSize, int((corners[:, 0].max()-gt[0])/gt[1])+1)
    r0 = max(0, int((corners[:, 1].max()-gt[3])/gt[5])); r1 = min(ds.RasterYSize, int((corners[:, 1].min()-gt[3])/gt[5])+1)
    scale = math.cos(math.radians(region["lonlat_bounds"][1]/2+region["lonlat_bounds"][3]/2))   # Mercator pixel on the ground
    pad = int(CROWN_GAP/(gt[1]*scale))+4
    found, bad = 0, set()
    for top in range(r0, r1, BAND):
        a, b = max(r0, top-pad), min(r1, top+BAND+pad)
        try:
            chm = ds.GetRasterBand(1).ReadAsArray(c0, a, c1-c0, b-a).astype(np.float32)
        except RuntimeError:   # the published file has a few damaged strips (one row each): read round them
            chm = np.zeros((b-a, c1-c0), np.float32)
            for r in range(a, b):
                try:
                    chm[r-a] = ds.GetRasterBand(1).ReadAsArray(c0, r, c1-c0, 1)[0]
                except RuntimeError:
                    bad.add(r)
        rows, cols, heights = tops(chm, gt[1]*scale)
        keep = (rows+a >= top) & (rows+a < top+BAND)   # each band owns its own rows; the pad only gives context
        rows, cols, heights = rows[keep], cols[keep], heights[keep]
        mx, my = gt[0]+(cols+c0+0.5)*gt[1], gt[3]+(rows+a+0.5)*gt[5]
        pts = np.asarray(to_utm.TransformPoints(np.column_stack((mx, my)).tolist())) if len(mx) else np.zeros((0, 3))
        ux, uy = pts[:, 0], pts[:, 1]
        inside = np.hypot(ux-cx, uy-cy) <= radius
        if lidar_box is not None:
            inside &= ~((ux > lidar_box[0]) & (ux < lidar_box[2]) & (uy > lidar_box[1]) & (uy < lidar_box[3]))
        xs.append(ux[inside]); ys.append(uy[inside]); hs.append(heights[inside]); src.append(np.zeros(int(inside.sum()), np.uint8))
        found += int(inside.sum())
    print(f"Canopy tile {tile}: {found} trees" + (f" ({len(bad)} damaged rows read as no canopy)" if bad else ""), flush=True)
    ds = None
x, y, h, source = (np.concatenate(v) for v in (xs, ys, hs, src))
dry = ~sample(water, wc_gt, x, y)
x, y, h, source = x[dry], y[dry], h[dry], source[dry]

# ---- Species
rng = np.random.default_rng(1927)
cls = sample(nlcd, nlcd_gt, x, y)
w = np.array([WEIGHTS.get(int(c), DEFAULT) for c in range(256)], np.float32)[cls]
riparian = sample(water_distance, wc_gt, x, y) < RIPARIAN
w[riparian, 3] += 0.5
w[h > 9, 4] = 0.0
w[h > 16, 2] *= 0.2
w[h < 10, 3] *= 0.3
w /= w.sum(axis=1, keepdims=True)
species = (rng.random(len(x))[:, None] > np.cumsum(w, axis=1)).sum(axis=1).astype(np.uint8)
heading = rng.random(len(x)).astype(np.float32)*np.float32(2*np.pi)

# ---- Ground heights: the 10 km terrain inside its square, the outer ring outside
lx, ly = x-ox, y-oy
z = np.full(len(x), np.nan, np.float32)
core = TerrainMesh(field)
cx0, cy0, cx1, cy1 = core.domain.bounds
in_core = (lx > cx0) & (lx < cx1) & (ly > cy0) & (ly < cy1)
z[in_core] = core.elevation(lx[in_core], ly[in_core])
ring = RegionMesh(field.icao)
z[~in_core] = ring.elevation(lx[~in_core], ly[~in_core])
ok = np.isfinite(z)
print(f"Dropped {np.count_nonzero(~ok)} trees off both meshes (circle edge)", flush=True)
np.savez_compressed(folder / f"{field.icao}_trees.npz", x=lx[ok].astype(np.float32), y=ly[ok].astype(np.float32),
                    z=z[ok], height=h[ok], species=species[ok], heading=heading[ok], source=source[ok])
counts = np.bincount(species[ok], minlength=len(SPECIES))
print(f"Trees: {np.count_nonzero(ok)} ({np.count_nonzero(source[ok] == 1)} from lidar); "
      + ", ".join(f"{name} {n}" for name, n in zip(SPECIES, counts))
      + f"; heights median {np.median(h[ok]):.1f} m, 95th {np.percentile(h[ok], 95):.1f} m", flush=True)
