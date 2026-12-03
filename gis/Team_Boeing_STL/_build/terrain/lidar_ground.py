"""The 2017 USGS lidar ground blended into an airfield's 10 m terrain (used by prepare_terrain.py).

The USGS 1/3 arc-second DEM (2012 tile) is several metres off around the airports: at KSTL the terrain under runway
ends was up to 16 m from the FAA-surveyed elevations, while the lidar ground (_working/lidar/<ICAO>_DTM_1m.tif)
matches them within 0.2 m. lidar_delta() gives, on the DEM's own 10 m grid, how far to move the terrain:
  - inside the lidar coverage: lidar ground (averaged per 10 m cell) minus the DEM; cells with no ground returns
    (under buildings, over water) are filled from the ground around them (normalised Gaussian, growing until filled);
    coverage = the lidar cells with ground, closed over 80 m gaps and with holes filled;
  - outside it: the nearest coverage value fading to zero over FEATHER metres, so the terrain eases back to the DEM;
  - smoothed by half a cell, and exactly zero on the crop's border (checked), so the 15 NM ring, which shares the
    10 km mesh's edge vertices, is untouched.
No lidar for the airfield: None (the DEM is used as it is).
Run on its own to inspect: python-qgis lidar_ground.py <ICAO>  (prints the change and the runway-end check)
"""
import sys
from pathlib import Path

import numpy as np
from osgeo import gdal
from scipy import ndimage

FEATHER = 300.0
CELL = 10.0


def lidar_delta(root, icao, geotransform, shape):
    """Metres to add to the DEM grid (geotransform, shape) to reach the lidar ground; None without lidar."""
    dtm = Path(root) / "_working/lidar" / f"{icao}_DTM_1m.tif"
    if not dtm.exists():
        return None
    x0, y1 = geotransform[0], geotransform[3]
    bounds = (x0, y1+geotransform[5]*shape[0], x0+geotransform[1]*shape[1], y1)
    lid = gdal.Warp("", str(dtm), format="MEM", dstSRS="EPSG:32615", outputBounds=bounds, xRes=CELL, yRes=CELL,
                    resampleAlg="average", srcNodata=-9999, dstNodata=np.nan, outputType=gdal.GDT_Float32).ReadAsArray()
    return lid.astype(np.float64)


def blend(dem, lid):
    """The change (lidar - DEM inside coverage, fading out), from a DEM grid and the lidar on the same grid."""
    valid = np.isfinite(lid)
    if not valid.any():
        return np.zeros_like(dem)
    coverage = ndimage.binary_fill_holes(ndimage.binary_closing(valid, structure=np.ones((3, 3)), iterations=4))
    diff = np.where(valid, lid-dem, 0.0)
    weight = valid.astype(np.float64)
    filled = np.where(valid, diff, np.nan)
    sigma = 2.0
    while np.isnan(filled[coverage]).any():           # fill the holes from the ground around them
        num = ndimage.gaussian_filter(diff*weight, sigma)
        den = ndimage.gaussian_filter(weight, sigma)
        guess = np.divide(num, den, out=np.full_like(num, np.nan), where=den > 1e-6)
        filled = np.where(np.isnan(filled) & coverage, guess, filled)
        sigma *= 1.6
    inside = np.where(coverage, filled, 0.0)
    distance, (ri, ci) = ndimage.distance_transform_edt(~coverage, return_indices=True)
    fade = np.clip(1.0-distance*CELL/FEATHER, 0.0, 1.0)
    delta = np.where(coverage, inside, inside[ri, ci]*fade)
    delta = ndimage.gaussian_filter(delta, 0.5)
    border = np.concatenate((delta[0], delta[-1], delta[:, 0], delta[:, -1]))
    if np.abs(border).max() > 1e-3:
        raise RuntimeError(f"The lidar change reaches the crop's edge ({np.abs(border).max():.2f} m): it would move the "
                           "15 NM ring's seam; shorten FEATHER")
    delta[0], delta[-1], delta[:, 0], delta[:, -1] = 0.0, 0.0, 0.0, 0.0
    return delta


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    from airfield import ROOT, parse_args  # noqa: E402
    import json
    from osgeo import ogr, osr
    args, field = parse_args(__doc__)
    ds = gdal.Open(str(field.working("DEM_UTM15N_10m.tif")))
    dem = ds.ReadAsArray().astype(np.float64)
    gt = ds.GetGeoTransform()
    delta = blend(dem, lidar_delta(ROOT, field.icao, gt, dem.shape))
    moved = np.abs(delta) > 0.05
    print(f"{field.icao}: terrain moved on {moved.mean():.1%} of the 10 km square; change min {delta.min():+.2f} m, "
          f"max {delta.max():+.2f} m; within the moved area median {np.median(np.abs(delta[moved])):.2f} m")
    utm = osr.SpatialReference()
    utm.ImportFromEPSG(32615)
    utm.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    ends = ogr.Open(str(ROOT / f"St_Louis/Airports/{field.icao}/{field.icao}_Runway_Ends.gpkg"))
    layer = ends.GetLayer()
    to_utm = osr.CoordinateTransformation(layer.GetSpatialRef(), utm)
    for f in layer:
        g = f.GetGeometryRef().Clone()
        g.Transform(to_utm)
        c, r = (g.GetX()-gt[0])/gt[1]-0.5, (g.GetY()-gt[3])/gt[5]-0.5
        sample = lambda a: ndimage.map_coordinates(a, [[r], [c]], order=1)[0]
        faa = f.GetField("elev_ft")*0.3048
        print(f"  runway end {f.GetField('rwy_id') if 'rwy_id' in f.keys() else ''}: FAA {faa:.1f} m, "
              f"old terrain {sample(dem)-faa:+.1f} m, new {sample(dem+delta)-faa:+.1f} m")
