"""Classify land cover for an airfield's 10 km crop from NAIP imagery and OSM, at 2 m.

Run with QGIS Python after fetch_naip.py and fetch_osm_landcover.py:
    python-qgis classify_landcover.py <ICAO>
The imagery only decides where each ground material goes; it is never shown on the terrain.
  1. Spectral base from NAIP red/green/blue/near-infrared: water, trees, grass, field, soil, asphalt, concrete.
  2. OSM overrides: water bodies, roads (buffered to typical widths), parking, railways, parks/golf,
     farmland and woods, then FAA/OSM airfield pavement and building footprints.
  3. Majority smoothing, removal of patches under 100 m2, polygons with shared edges simplified together.
Writes _working/landcover/<ICAO>_landcover_2m.tif (class raster with colours, for QGIS review) and
_working/landcover/<ICAO>_Landcover.gpkg (one polygon layer, field `class`).
"""
import json
import sys
from pathlib import Path

import numpy as np
import shapely
from osgeo import gdal, ogr, osr
from pyproj import Transformer
from scipy import ndimage
from shapely.geometry import LineString, Polygon
from shapely.ops import polygonize, transform, unary_union

sys.path.insert(0, str(Path(__file__).resolve().parent))
from airfield import ROOT, UNPAVED, parse_args  # noqa: E402

gdal.UseExceptions()
ogr.UseExceptions()
CLASSES = {1:"water", 2:"trees", 3:"grass", 4:"field", 5:"soil", 6:"asphalt", 7:"concrete", 8:"gravel"}
COLOURS = {1:(40,90,160), 2:(25,85,30), 3:(110,180,70), 4:(200,190,90), 5:(150,110,70), 6:(60,60,60),
           7:(190,190,185), 8:(150,150,140)}
ROAD_WIDTH = {"motorway":11, "trunk":10, "primary":9, "secondary":8, "tertiary":7, "unclassified":6, "residential":6,
              "motorway_link":6, "trunk_link":6, "primary_link":6, "secondary_link":6, "tertiary_link":6,
              "living_street":5, "service":4}
RES = 2.0
args, field = parse_args(__doc__)
meta = json.loads(field.working("terrain_metadata.json").read_text(encoding="utf-8"))
x0,y0,x1,y1 = meta["crop_bounds_utm"]
width, height = int((x1-x0)/RES), int((y1-y0)/RES)
out_dir = ROOT / "_working/landcover"
out_dir.mkdir(parents=True, exist_ok=True)

# ---- 1. Spectral base
rgb_path = sorted((ROOT / "St_Louis_Imagery/Data/Imagery").glob(f"{field.icao}_NAIP_*_1m.tif"))[-1]
nir_path = sorted(out_dir.glob(f"{field.icao}_NAIP_*_NIR_1m.tif"))[-1]
rgb = gdal.Open(str(rgb_path)).ReadAsArray(buf_xsize=width, buf_ysize=height).astype(np.float32)
nir = gdal.Open(str(nir_path)).ReadAsArray(buf_xsize=width, buf_ysize=height).astype(np.float32)
red, green, blue = rgb
bright = rgb.mean(axis=0)
ndvi = (nir-red)/np.maximum(nir+red, 1)
texture = np.sqrt(np.maximum(ndimage.uniform_filter(bright**2, 5)-ndimage.uniform_filter(bright, 5)**2, 0))
cls = np.zeros((height, width), np.uint8)
vegetation = ndvi > 0.15
cls[vegetation] = 3
cls[vegetation & (ndvi < 0.30)] = 4                                     # sparse or dry: fields, meadows
cls[vegetation & (ndvi > 0.25) & (bright < 85) & (texture > 9)] = 2    # dark, rough canopy
bare = ~vegetation
# Pavement is grey and reflects almost no extra near-infrared; bare soil and dry fields still do, and are tinted.
saturation = (rgb.max(axis=0)-rgb.min(axis=0))/np.maximum(bright, 1)
paved = bare & (ndvi < 0.05) & (saturation < 0.15)
cls[bare] = 5
cls[paved & (bright < 130)] = 6
cls[paved & (bright >= 130)] = 7
cls[(ndvi < 0) & (nir < 50)] = 1
spectral = cls.copy()

# ---- 2. OSM overrides (later layers win)
to_utm = Transformer.from_crs(4326, 32615, always_xy=True)
raw = json.loads((field.osm / f"{field.icao}_OSM_Landcover.overpass.json").read_text(encoding="utf-8"))


def area_geometry(element):
    if element["type"] == "way":
        coords = [(p["lon"], p["lat"]) for p in element.get("geometry", [])]
        if len(coords) >= 4 and coords[0] == coords[-1]:
            return Polygon(coords)
        return None
    if element["type"] == "relation":
        outer = [LineString([(p["lon"], p["lat"]) for p in m["geometry"]]) for m in element.get("members", [])
                 if m.get("geometry") and m.get("role") != "inner" and len(m["geometry"]) > 1]
        inner = [LineString([(p["lon"], p["lat"]) for p in m["geometry"]]) for m in element.get("members", [])
                 if m.get("geometry") and m.get("role") == "inner" and len(m["geometry"]) > 1]
        shape_ = unary_union(list(polygonize(unary_union(outer)))) if outer else None
        if shape_ is not None and inner:
            shape_ = shape_.difference(unary_union(list(polygonize(unary_union(inner)))))
        return shape_ if shape_ is not None and not shape_.is_empty else None
    return None


layers = {k:[] for k in ("field","grass","trees","water","asphalt","gravel")}
for element in raw["elements"]:
    tags = element.get("tags", {})
    landuse, natural, leisure = tags.get("landuse"), tags.get("natural"), tags.get("leisure")
    if element["type"] == "way" and tags.get("highway") in ROAD_WIDTH and tags.get("area") != "yes":
        line = LineString([(p["lon"], p["lat"]) for p in element["geometry"]])
        layers["asphalt"].append(transform(to_utm.transform, line).buffer(ROAD_WIDTH[tags["highway"]]/2, cap_style="flat"))
        continue
    if element["type"] == "way" and tags.get("railway") in ("rail", "light_rail"):
        line = LineString([(p["lon"], p["lat"]) for p in element["geometry"]])
        layers["gravel"].append(transform(to_utm.transform, line).buffer(2.0, cap_style="flat"))
        continue
    target = None
    if natural == "water" or tags.get("waterway") == "riverbank" or landuse in ("reservoir", "basin"):
        target = "water"
    elif tags.get("amenity") == "parking":
        target = "asphalt"
    elif natural in ("wood",) or landuse == "forest":
        target = "trees"
    elif landuse in ("farmland", "meadow", "farmyard", "orchard") or natural in ("grassland", "heath", "scrub"):
        target = "field"
    elif leisure in ("park", "golf_course", "pitch", "garden", "playground") or tags.get("golf") or \
            landuse in ("grass", "recreation_ground", "cemetery", "village_green"):
        target = "grass"
    if target:
        geom = area_geometry(element)
        if geom is not None:
            layers[target].append(transform(to_utm.transform, shapely.make_valid(geom)))

airfield, turf = [], []
for name in ("Runways", "Taxiways", "Ramps_Aprons"):
    path = field.vectors / f"{field.icao}_{name}.gpkg"
    ds = ogr.Open(str(path))
    for feature in ds.GetLayer():
        geom = transform(to_utm.transform, shapely.from_wkb(bytes(feature.GetGeometryRef().ExportToWkb())))
        unpaved = name == "Runways" and (feature.GetField("surface") or "") in UNPAVED
        (turf if unpaved else airfield).append(geom)
buildings = []
for path in (field.osm / f"{field.icao}_OSM_Aero_Buildings.gpkg", field.osm / f"{field.icao}_OSM_Surrounding_Buildings.gpkg"):
    if path.exists():
        ds = ogr.Open(str(path))
        for feature in ds.GetLayer():
            buildings.append(transform(to_utm.transform, shapely.from_wkb(bytes(feature.GetGeometryRef().ExportToWkb()))))


def mask(geoms):
    """Rasterize UTM geometries onto the 2 m grid."""
    if not geoms:
        return np.zeros((height, width), bool)
    driver = gdal.GetDriverByName("MEM")
    target = driver.Create("", width, height, 1, gdal.GDT_Byte)
    target.SetGeoTransform((x0, RES, 0, y1, 0, -RES))
    srs = osr.SpatialReference()
    srs.ImportFromEPSG(32615)
    memory = ogr.GetDriverByName("Memory").CreateDataSource("")
    layer = memory.CreateLayer("m", srs, ogr.wkbUnknown)
    for geom in geoms:
        if not geom.is_empty:
            feature = ogr.Feature(layer.GetLayerDefn())
            feature.SetGeometry(ogr.CreateGeometryFromWkb(shapely.to_wkb(geom)))
            layer.CreateFeature(feature)
    gdal.RasterizeLayer(target, [1], layer, burn_values=[1], options=["ALL_TOUCHED=FALSE"])
    return target.ReadAsArray().astype(bool)


boundary = []
ds = ogr.Open(str(field.vectors / f"{field.icao}_Airfield_Boundary.gpkg"))
for feature in ds.GetLayer():
    boundary.append(transform(to_utm.transform, shapely.from_wkb(bytes(feature.GetGeometryRef().ExportToWkb()))))
green_cover = np.isin(spectral, (2, 3, 4))
farmland = mask(layers["field"])
cls[farmland & np.isin(spectral, (5, 6, 7))] = 5   # bright tilled soil inside farmland is not pavement
cls[farmland & np.isin(spectral, (3, 4))] = 4
cls[mask(boundary) & np.isin(spectral, (3, 4, 5))] = 3   # airfield infield: mowed grass
cls[mask(layers["grass"]) & np.isin(spectral, (3, 4))] = 3
cls[mask(layers["trees"]) & green_cover] = 2
cls[mask(layers["water"])] = 1
cls[mask(layers["gravel"])] = 8
cls[mask(layers["asphalt"])] = 6
cls[mask(airfield)] = 7
cls[mask(turf)] = 3
cls[mask(buildings)] = 7
cls[cls == 0] = 3

# ---- 3. Smoothing and polygons
votes = np.stack([ndimage.uniform_filter((cls == c).astype(np.float32), 5) for c in CLASSES])
smooth = (np.argmax(votes, axis=0)+1).astype(np.uint8)
hard = mask(layers["asphalt"]+layers["water"]) | mask(airfield)   # keep mapped edges crisp
smooth[hard] = cls[hard]
raster_path = out_dir / f"{field.icao}_landcover_2m.tif"
raster = gdal.GetDriverByName("GTiff").Create(str(raster_path), width, height, 1, gdal.GDT_Byte,
                                              options=["COMPRESS=DEFLATE", "TILED=YES"])
raster.SetGeoTransform((x0, RES, 0, y1, 0, -RES))
srs = osr.SpatialReference()
srs.ImportFromEPSG(32615)
raster.SetProjection(srs.ExportToWkt())
band = raster.GetRasterBand(1)
colours = gdal.ColorTable()  # must be set before any pixels are written
for code, colour in COLOURS.items():
    colours.SetColorEntry(code, colour)
band.SetRasterColorTable(colours)
band.SetRasterCategoryNames(["none"]+[CLASSES[c] for c in sorted(CLASSES)])
band.WriteArray(smooth)
gdal.SieveFilter(band, None, band, 25, 8)   # merge patches under 25 cells (100 m2) into neighbours
band.FlushCache()

memory = ogr.GetDriverByName("Memory").CreateDataSource("")
layer = memory.CreateLayer("cover", srs, ogr.wkbPolygon)
layer.CreateField(ogr.FieldDefn("code", ogr.OFTInteger))
gdal.Polygonize(band, None, layer, 0)
raster = None
geoms, codes = [], []
for feature in layer:
    geoms.append(shapely.from_wkb(bytes(feature.GetGeometryRef().ExportToWkb())))
    codes.append(feature.GetField("code"))
# Simplify the whole coverage at once so neighbouring polygons keep sharing their edges (no gaps).
simplified = shapely.coverage_simplify(np.array(geoms), 1.5)
gpkg = out_dir / f"{field.icao}_Landcover.gpkg"
gpkg.unlink(missing_ok=True)
ds = ogr.GetDriverByName("GPKG").CreateDataSource(str(gpkg))
out = ds.CreateLayer(f"{field.icao}_Landcover", srs, ogr.wkbMultiPolygon)
out.CreateField(ogr.FieldDefn("class", ogr.OFTString))
out.CreateField(ogr.FieldDefn("code", ogr.OFTInteger))
out.StartTransaction()
counts = {}
for geom, code in zip(simplified, codes):
    if code == 0 or geom.is_empty:
        continue
    feature = ogr.Feature(out.GetLayerDefn())
    feature.SetGeometry(ogr.ForceToMultiPolygon(ogr.CreateGeometryFromWkb(shapely.to_wkb(geom))))
    feature.SetField("class", CLASSES[code])
    feature.SetField("code", code)
    out.CreateFeature(feature)
    counts[CLASSES[code]] = counts.get(CLASSES[code], 0)+geom.area
out.CommitTransaction()
ds = None
total = sum(counts.values())
print(f"{field.icao}: {len(geoms)} polygons -> {gpkg.name}")
print("  share of area:", {k:f"{v/total:.0%}" for k,v in sorted(counts.items(), key=lambda kv:-kv[1])})
