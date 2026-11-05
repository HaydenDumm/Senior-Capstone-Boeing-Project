"""Land-cover weights for the ground of an airfield's 15 NM outer ring (the same blended material as the 10 km scene).

Run with QGIS Python after fetch_region_data.py:  python-qgis prepare_region_ground.py <ICAO>
Classes at 10 m, the scene's eight (airfield.LANDCOVER):
  - ESA WorldCover 2021: trees, shrubs and crops as field, grassland and wetland as grass, bare ground as soil, water;
  - its built-up land split by USGS NLCD 2021 developed intensity: open and low (lawns between houses) as grass,
    medium as concrete, high (parking, industry) as asphalt. Buildings are modelled on top (prepare_region_buildings.py),
    so paved built-up land is kept only near an OSM building (MAPPED; parking lots reach further): where OSM maps no houses (parts of the
    KSUS bluffs) it would be bare pale patches with nothing on them, so it stays grass (lawns), crossed by the roads;
  - OSM water bodies as water; OSM roads at their typical widths (airfield.ROAD_WIDTH; the ring has no road meshes)
    as each cell's road share (rasterized at 2.5 m), which lifts the asphalt weight after the blur;
  - inside the 10 km square, the scene's own 2 m natural-ground classes (classify_landcover.py), so the blur runs
    across the seam and the two grounds meet without a line.
Then as prepare_ground.py at this scale: natural edges warped (60 m and 250 m), a narrow core blur and a wide tail,
broad patches and small lumps; water and pavement blurred 6 m. Writes _working/region/<ICAO>/<ICAO>_region_weights_a.png
(RGBA = water, trees, grass, field), _b.png (soil, asphalt, concrete, gravel) and _region_weights.json (extent in
Blender metres).
"""
import json
import sys
from pathlib import Path

import numpy as np
import shapely
from osgeo import gdal, ogr, osr
from scipy import ndimage

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from airfield import LANDCOVER, ROAD_WIDTH, ROOT, parse_args  # noqa: E402
from region_mesh import osm_features, region_folder  # noqa: E402

gdal.UseExceptions()
ogr.UseExceptions()
RES = 10.0
NATURAL = (2, 3, 4, 5)
NATURAL_BLUR = ((12.0, 0.6), (45.0, 0.4))   # (sigma m, share)
SHARP_BLUR = 6.0
WARP = (8.0, 25.0)                         # metres of wander at 60 m and 250 m scales
PATCHES, LUMPS = 0.3, 0.08
MAPPED = {7: 60.0, 6: 150.0}               # metres from an OSM building that concrete / asphalt (parking) may reach
WORLDCOVER = {10: 2, 20: 4, 30: 3, 40: 4, 60: 5, 70: 5, 80: 1, 90: 3, 95: 2, 100: 3}
args, field = parse_args(__doc__)
folder = region_folder(field.icao)
region = json.loads((folder / f"{field.icao}_region.json").read_text(encoding="utf-8"))
x0, y0, x1, y1 = region["bounds_utm"]
ox, oy = region["origin_easting"], region["origin_northing"]
wc_ds = gdal.Open(str(folder / f"{field.icao}_worldcover_10m.tif"))
worldcover = wc_ds.ReadAsArray()
height, width = worldcover.shape
gt = wc_ds.GetGeoTransform()
nlcd = gdal.Warp("", str(folder / f"{field.icao}_nlcd_30m.tif"), format="MEM", outputBounds=(x0, y0, x1, y1),
                 xRes=RES, yRes=RES, resampleAlg="near").ReadAsArray()
lut = np.full(256, 3, np.uint8)
for code, cls in WORLDCOVER.items():
    lut[code] = cls
classes = lut[worldcover]
built = worldcover == 50
classes[built] = 3
classes[built & (nlcd == 23)] = 7
classes[built & (nlcd == 24)] = 6
utm = osr.SpatialReference()
utm.ImportFromEPSG(32615)
utm.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)


def rasterize(geoms, cell=RES, touched=True):
    """Mask of the cells (`cell` metres, on the region grid) these UTM geometries cover."""
    w, h = int(round(width*RES/cell)), int(round(height*RES/cell))
    target = gdal.GetDriverByName("MEM").Create("", w, h, 1, gdal.GDT_Byte)
    target.SetGeoTransform((gt[0], cell, 0, gt[3], 0, -cell))
    memory = ogr.GetDriverByName("MEM").CreateDataSource("")
    layer = memory.CreateLayer("m", None, ogr.wkbUnknown)
    for geom in geoms:
        if not geom.is_empty:
            feature = ogr.Feature(layer.GetLayerDefn())
            feature.SetGeometry(ogr.CreateGeometryFromWkb(shapely.to_wkb(geom)))
            layer.CreateFeature(feature)
    gdal.RasterizeLayer(target, [1], layer, burn_values=[1], options=[f"ALL_TOUCHED={'TRUE' if touched else 'FALSE'}"])
    return target.ReadAsArray().astype(bool)


# ---- OSM water and roads (UTM metres, from the region's clip of the state extracts)
waters, roads = [], []
for tags, geom in osm_features(field.icao, "lines"):
    if tags.get("highway") in ROAD_WIDTH:
        roads.append(geom.buffer(ROAD_WIDTH[tags["highway"]]/2, cap_style="flat"))
    elif tags.get("waterway") == "river":
        waters.append(geom.buffer(6.0))
buildings = []
for tags, geom in osm_features(field.icao, "multipolygons"):
    if tags.get("natural") == "water" or "water" in tags:
        waters.append(shapely.make_valid(geom))
    elif tags.get("building") not in (None, "no"):
        buildings.append(geom)
distance = ndimage.distance_transform_edt(~rasterize(buildings))*RES
unmapped = np.zeros_like(built)
for code, reach in MAPPED.items():
    unmapped |= (classes == code) & (distance > reach)
classes[built & unmapped] = 3
del distance
del buildings
classes[rasterize(waters)] = 1
# Roads are mostly narrower than a cell: their share of each 10 m cell (rasterized at 2.5 m), not a class, so a 6 m
# street reads as a thin line instead of a 20 m band. It lifts the asphalt weight after the blur (below).
fine = rasterize(roads, RES/4, touched=False).astype(np.float32)
road_share = fine.reshape(height, 4, width, 4).mean(axis=(1, 3))
del fine
print(f"OSM: {len(roads)} road ways, {len(waters)} water features; {(built & unmapped).mean():.1%} of the grid "
      f"paved built-up with no OSM building near (kept as grass)", flush=True)

# ---- The 10 km scene's own natural-ground classes in its square (commonest 2 m class per 10 m cell)
core_ds = gdal.Open(str(ROOT / "_working/landcover" / f"{field.icao}_landcover_ground_2m.tif"))
core = core_ds.ReadAsArray()
cgt = core_ds.GetGeoTransform()
k = int(RES/cgt[1])
ch, cw = core.shape[0]//k, core.shape[1]//k
blocks = core[:ch*k, :cw*k].reshape(ch, k, cw, k).transpose(0, 2, 1, 3).reshape(ch, cw, k*k)
mode = np.argmax(np.stack([(blocks == c).sum(axis=2) for c in range(9)]), axis=0).astype(np.uint8)
r0, c0 = int(round((gt[3]-cgt[3])/RES)), int(round((cgt[0]-gt[0])/RES))
classes[r0:r0+ch, c0:c0+cw] = np.where(mode > 0, mode, classes[r0:r0+ch, c0:c0+cw])

# ---- Edges and weights, as prepare_ground.py
rng = np.random.default_rng(2)


def noise(metres):
    step = max(1, int(metres/RES/4))
    coarse = ndimage.gaussian_filter(rng.standard_normal((height//step+2, width//step+2)).astype(np.float32),
                                     metres/RES/step/2, mode="wrap")
    return ndimage.zoom(coarse/coarse.std(), step, order=1)[:height, :width]


rows, cols = np.indices(classes.shape, dtype=np.float32)
rows += (noise(60)*WARP[0]+noise(250)*WARP[1])/RES
cols += (noise(60)*WARP[0]+noise(250)*WARP[1])/RES
moved = ndimage.map_coordinates(classes, (rows, cols), order=0, mode="nearest")
del rows, cols
classes = np.where(np.isin(classes, NATURAL) & np.isin(moved, NATURAL), moved, classes)
for name, bands in (("a", (1, 2, 3, 4)), ("b", (5, 6, 7, 8))):
    image = gdal.GetDriverByName("MEM").Create("", width, height, 4, gdal.GDT_Byte)
    for band, code in enumerate(bands, start=1):
        cover = (classes == code).astype(np.float32)
        if code in NATURAL:
            weight = sum(share*ndimage.gaussian_filter(cover, sigma/RES, mode="nearest") for sigma, share in NATURAL_BLUR)
            weight = weight*np.clip(1+PATCHES*noise(400), 0.5, 1.5)+LUMPS*noise(30)
        else:
            weight = ndimage.gaussian_filter(cover, SHARP_BLUR/RES, mode="nearest")
        if code == 6:
            weight = np.maximum(weight, road_share)
        elif code != 1:
            weight = weight*(1-0.8*road_share)
        image.GetRasterBand(band).WriteArray(np.round(np.clip(weight, 0, 1)*255).astype(np.uint8))
    gdal.GetDriverByName("PNG").CreateCopy(str(folder / f"{field.icao}_region_weights_{name}.png"), image)
extent = {"x0": x0-ox, "y0": y0-oy, "width": x1-x0, "height": y1-y0,
          "a": [LANDCOVER[c] for c in (1, 2, 3, 4)], "b": [LANDCOVER[c] for c in (5, 6, 7, 8)],
          "natural_blur_m": NATURAL_BLUR, "sharp_blur_m": SHARP_BLUR, "warp_m": WARP}
(folder / f"{field.icao}_region_weights.json").write_text(json.dumps(extent, indent=2), encoding="utf-8")
share = np.bincount(classes.ravel(), minlength=9)[1:]/classes.size
print("Region weights", width, "x", height, "at", RES, "m;", {LANDCOVER[i+1]: f"{s:.0%}" for i, s in enumerate(share)}, flush=True)
