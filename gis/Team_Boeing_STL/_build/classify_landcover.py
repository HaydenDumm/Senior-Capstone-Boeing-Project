"""Classify land cover for an airfield's 10 km crop from NAIP imagery and OSM, at 2 m.

Run with QGIS Python after fetch_naip.py and fetch_osm_landcover.py:
    python-qgis classify_landcover.py <ICAO>
The imagery only decides where each ground material goes; it is never shown on the terrain.
  1. Spectral base from NAIP red/green/blue/near-infrared (vegetation = NIR / visible brightness, tuned on
     OSM-mapped woods, parks, roads and roofs): water, trees, grass, field, soil, asphalt, concrete.
     Shadows and dark roofs look like water too, so spectral water keeps only its solid part (strips under
     ~6 m wide are dropped), and only where that touches OSM water or is open water of at least 2 ha; other
     dark cells take the class of the nearest other cell.
     In built-up surroundings, spectral soil (parking lots full of cars, dry lawns) becomes grass or pavement.
  2. OSM overrides: water bodies, roads (buffered to typical widths), parking, railways, parks/golf,
     farmland and woods, then FAA/OSM airfield pavement and building footprints.
  3. Majority smoothing, removal of patches under 400 m2, polygons with shared edges simplified together (4 m).
     Both keep the ground mesh light: prepare_ground.py cuts the 20 m terrain along every class edge.
Writes _working/landcover/<ICAO>_landcover_2m.tif (class raster with colours, for QGIS review),
_working/landcover/<ICAO>_Landcover.gpkg (one polygon layer, field `class`) and
_working/landcover/<ICAO>_landcover_ground_2m.tif (the same with roads, parking, rail, airfield pavement and buildings
filled from their surroundings; prepare_ground.py blends it under the modelled roads).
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
from airfield import LANDCOVER as CLASSES, ROAD_WIDTH, ROOT, UNPAVED, parse_args  # noqa: E402

gdal.UseExceptions()
ogr.UseExceptions()
COLOURS = {1:(40,90,160), 2:(25,85,30), 3:(110,180,70), 4:(200,190,90), 5:(150,110,70), 6:(60,60,60),
           7:(190,190,185), 8:(150,150,140)}
URBAN_LANDUSE = {"residential", "commercial", "retail", "industrial", "railway", "institutional", "education",
                 "religious", "garages"}
BARE_LANDUSE = {"construction", "quarry", "landfill", "brownfield", "greenfield"}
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
# Vegetation index: near-infrared over visible brightness. Measured against OSM-mapped woods, parks, roads and roofs it
# separates them far better than NDVI in this mosaic (woods ~1.8, lawns ~1.25, bare fields ~0.7, roads and roofs ~0.5,
# water ~0.15); NDVI put a third of the woods below its vegetation threshold and their shadows into asphalt.
vigour = nir/np.maximum(bright, 1)
texture = np.sqrt(np.maximum(ndimage.uniform_filter(bright**2, 5)-ndimage.uniform_filter(bright, 5)**2, 0))
cls = np.zeros((height, width), np.uint8)
vegetation = vigour > 1.0
cls[vegetation] = 3
cls[vegetation & (vigour < 1.15)] = 4                                               # sparse or dry: fields, meadows
cls[vegetation & ((vigour > 1.45) & (bright < 110) | (bright < 90) & (texture > 7))] = 2   # dark, vigorous or rough canopy
cls[~vegetation & (bright < 75) & (vigour > 0.7)] = 2                                  # shadowed canopy
rest = cls == 0
saturation = (rgb.max(axis=0)-rgb.min(axis=0))/np.maximum(bright, 1)
paved = rest & (saturation < 0.15)
cls[rest] = 5
cls[paved & (bright < 130)] = 6
cls[paved & (bright >= 130)] = 7
cls[(vigour < 0.3) & (nir < 50)] = 1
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


layers = {k:[] for k in ("field","grass","trees","water","asphalt","gravel","urban","bare")}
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
    elif landuse in URBAN_LANDUSE:
        target = "urban"
    elif landuse in BARE_LANDUSE:
        target = "bare"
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
osm_water = mask(layers["water"])
# Shadow networks between buildings can be large but are only a few metres wide; open water is solid.
solid = ndimage.binary_opening(spectral == 1, iterations=3)
labels, _ = ndimage.label(solid)
cells = np.bincount(labels.ravel())
mapped = np.bincount(labels.ravel(), weights=osm_water.ravel()) > 0
spurious = (spectral == 1) & ~(((cells >= 5000) | mapped)[labels] & (labels > 0))   # 5000 cells = 2 ha
_, (rows, cols) = ndimage.distance_transform_edt(spurious, return_indices=True)
spectral = spectral[rows, cols]
cls = spectral.copy()
print(f"Dropped {np.count_nonzero(spurious)*RES**2/1e4:.1f} ha of spectral water (shadows, dark roofs)", flush=True)
green_cover = np.isin(spectral, (2, 3, 4))
farmland = mask(layers["field"])
# Parking lots full of cars, yards and dry lawns read as bare soil. Real bare soil is farmland, construction
# or quarries, so in built-up surroundings (over 10% buildings or roads within ~200 m, or OSM urban land use)
# spectral soil becomes grass where it has some green, otherwise pavement. Visible greenness counts too: roofs
# and roads sit near or below zero, lawns around +15.
built = mask(buildings) | mask(layers["asphalt"])
urban = (ndimage.uniform_filter(built.astype(np.float32), 101) > 0.10) | mask(layers["urban"])
urban &= ~farmland & ~mask(layers["bare"]) & ~mask(boundary)   # the airfield infield is mowed grass below
lawn = (vigour >= 0.9) | (green-(red+blue)/2 > 8)
paved_soil = urban & (spectral == 5) & ~lawn
cls[urban & (spectral == 5) & lawn] = 3
cls[paved_soil] = np.where(bright[paved_soil] < 130, 6, 7)
print(f"Re-classed {np.count_nonzero(urban & (spectral == 5))*RES**2/1e4:.1f} ha of urban 'soil' as grass or pavement", flush=True)
spectral = cls.copy()
cls[farmland & np.isin(spectral, (5, 6, 7))] = 5   # bright tilled soil inside farmland is not pavement
cls[farmland & np.isin(spectral, (2, 3, 4))] = 4   # dense crops read as canopy
cls[mask(boundary) & np.isin(spectral, (3, 4, 5))] = 3   # airfield infield: mowed grass
cls[mask(layers["grass"]) & np.isin(spectral, (3, 4))] = 3
cls[mask(layers["trees"]) & green_cover] = 2
cls[osm_water] = 1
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
gdal.SieveFilter(band, None, band, 100, 8)   # merge patches under 100 cells (400 m2) into neighbours
band.FlushCache()

# Natural ground for the blended terrain material (prepare_ground.py): roads, parking, rail, airfield pavement and
# buildings are modelled on top of the terrain, so their cells take the class of the nearest other cell instead.
built_over = mask(layers["asphalt"]+layers["gravel"]+airfield+buildings)
_, (rows, cols) = ndimage.distance_transform_edt(built_over, return_indices=True)
ground_path = out_dir / f"{field.icao}_landcover_ground_2m.tif"
ground = gdal.GetDriverByName("GTiff").Create(str(ground_path), width, height, 1, gdal.GDT_Byte,
                                              options=["COMPRESS=DEFLATE", "TILED=YES"])
ground.SetGeoTransform((x0, RES, 0, y1, 0, -RES))
ground.SetProjection(srs.ExportToWkt())
ground.GetRasterBand(1).SetRasterColorTable(colours)
ground.GetRasterBand(1).WriteArray(band.ReadAsArray()[rows, cols])
ground = None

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
simplified = shapely.coverage_simplify(np.array(geoms), 4.0)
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
