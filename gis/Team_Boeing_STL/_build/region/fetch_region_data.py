"""Download the public data for an airfield's 15 NM region (the gaming-area circle round its main runway).

Run with QGIS Python after prepare_terrain.py:  python-qgis fetch_region_data.py <ICAO> [--skip-osm]
Writes _working/region/<ICAO>/ (not in git; every download is cached and reused):
  <ICAO>_region.json            the circle (St_Louis/Gaming_Area_15NM.gpkg, "<ICAO> 15 NM") in UTM 15N and in
                                Blender metres (same origin as the 10 km scene), and the square grid round it
  <ICAO>_worldcover_10m.tif     ESA WorldCover 2021 v200, 10 m (CC BY 4.0): ground classes for the outer ring
  <ICAO>_nlcd_30m.tif           USGS NLCD 2021 land cover, 30 m (public domain): forest type, wetlands and
                                developed intensity, which pick the tree species
  ../chm/<tile>.tif             Meta & WRI global canopy height 2024, ~1 m (CC BY 4.0): every tree's position and
                                height (prepare_region_trees.py); the 2017 USGS lidar replaces it over the airfield
  <ICAO>_region_osm.gpkg        OSM buildings and water areas (layer multipolygons) and roads and rivers (layer
                                lines), clipped to the region from the Geofabrik state extracts (ODbL, unverified;
                                the extracts are cached once in _working/region/osm_pbf/ for every airfield)
"""
import json
import math
import sys
import urllib.parse
import urllib.request
from pathlib import Path

from osgeo import gdal, ogr, osr

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from airfield import DELIVERY, ROOT, parse_args  # noqa: E402

gdal.UseExceptions()
ogr.UseExceptions()
osr.UseExceptions()
args, field = parse_args(__doc__, lambda p: p.add_argument("--skip-osm", action="store_true", help="Leave out the OSM tiles"))
OUT = ROOT / "_working/region" / field.icao
CHM_CACHE = ROOT / "_working/region/chm"   # shared by every airfield: the circles overlap
CHM_CACHE.mkdir(parents=True, exist_ok=True)
OUT.mkdir(parents=True, exist_ok=True)
PBF = ROOT / "_working/region/osm_pbf"
PBF.mkdir(exist_ok=True)
WORLDCOVER = "https://esa-worldcover.s3.eu-central-1.amazonaws.com/v200/2021/map/ESA_WorldCover_10m_2021_v200_{tile}_Map.tif"
NLCD = "https://www.mrlc.gov/geoserver/mrlc_download/NLCD_2021_Land_Cover_L48/wcs"
CHM = "https://dataforgood-fb-data.s3.amazonaws.com/forests/v1/alsgedi_global_v6_float"
GEOFABRIK = "https://download.geofabrik.de/north-america/us/{state}-latest.osm.pbf"
STATES = ("missouri", "illinois")   # the St. Louis circles cross the Mississippi
ROADS = ("motorway", "trunk", "primary", "secondary", "tertiary", "unclassified", "residential", "living_street",
         "motorway_link", "trunk_link", "primary_link", "secondary_link", "tertiary_link")
AGENT = {"User-Agent": "TeamBoeing-Capstone-GIS/1.0"}


def srs(epsg):
    s = osr.SpatialReference()
    s.ImportFromEPSG(epsg)
    s.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    return s


UTM, WGS84 = srs(32615), srs(4326)
to_utm, to_wgs = osr.CoordinateTransformation(WGS84, UTM), osr.CoordinateTransformation(UTM, WGS84)
meta = json.loads(field.working("terrain_metadata.json").read_text(encoding="utf-8"))

# ---- The circle and the grid round it
areas = ogr.Open(str(DELIVERY / "Gaming_Area_15NM.gpkg"))
circle = None
for feature in areas.GetLayer():
    if feature.GetField("name") == f"{field.icao} 15 NM":
        circle = ogr.CreateGeometryFromWkb(feature.GetGeometryRef().ExportToWkb())
assert circle is not None, f"No '{field.icao} 15 NM' area in Gaming_Area_15NM.gpkg"
areas = None
circle.AssignSpatialReference(WGS84)
circle.Transform(to_utm)
centre = circle.Centroid()
ring = circle.GetGeometryRef(0)
radius = max(math.hypot(ring.GetX(i)-centre.GetX(), ring.GetY(i)-centre.GetY()) for i in range(ring.GetPointCount()))
x0, y0 = math.floor((centre.GetX()-radius)/30)*30, math.floor((centre.GetY()-radius)/30)*30
x1, y1 = math.ceil((centre.GetX()+radius)/30)*30, math.ceil((centre.GetY()+radius)/30)*30
lon_lat = [to_wgs.TransformPoint(x, y)[:2] for x, y in ((x0, y0), (x0, y1), (x1, y0), (x1, y1))]
west, east = min(p[0] for p in lon_lat), max(p[0] for p in lon_lat)
south, north = min(p[1] for p in lon_lat), max(p[1] for p in lon_lat)
region = {"airfield": field.icao, "crs": "EPSG:32615", "source": "St_Louis/Gaming_Area_15NM.gpkg",
          "centre_utm": [centre.GetX(), centre.GetY()], "radius_m": radius, "bounds_utm": [x0, y0, x1, y1],
          "lonlat_bounds": [west, south, east, north],
          "centre_local": [centre.GetX()-meta["origin_easting"], centre.GetY()-meta["origin_northing"]],
          "core_bounds_utm": meta["crop_bounds_utm"], "origin_easting": meta["origin_easting"],
          "origin_northing": meta["origin_northing"], "origin_elevation": meta["origin_elevation"]}
field_json = OUT / f"{field.icao}_region.json"
field_json.write_text(json.dumps(region, indent=2), encoding="utf-8")
print(f"Region: {radius/1852:.2f} NM round {centre.GetX():.0f}, {centre.GetY():.0f}; grid {x1-x0:.0f} x {y1-y0:.0f} m", flush=True)


def warp(source, target, res, resample, **options):
    if target.exists():
        print("Cached", target.name, flush=True)
        return
    gdal.Warp(str(target), source, dstSRS="EPSG:32615", outputBounds=(x0, y0, x1, y1), xRes=res, yRes=res,
              resampleAlg=resample, creationOptions=["COMPRESS=DEFLATE", "TILED=YES"], **options)
    print("Wrote", target.name, flush=True)


# ---- ESA WorldCover (3 x 3 degree tiles, named by their south-west corner)
tiles = sorted({f"N{3*math.floor(lat/3):02d}W{-3*math.floor(lon/3):03d}" for lon in (west, east) for lat in (south, north)})
warp([f"/vsicurl/{WORLDCOVER.format(tile=t)}" for t in tiles], OUT / f"{field.icao}_worldcover_10m.tif", 10, "near")

# ---- NLCD 2021 by WCS, in its own Albers grid, then onto ours
nlcd_raw = OUT / f"{field.icao}_nlcd_2021_albers.tif"
if not nlcd_raw.exists():
    albers = osr.CoordinateTransformation(UTM, srs(5070))
    pts = [albers.TransformPoint(x, y)[:2] for x, y in ((x0, y0), (x0, y1), (x1, y0), (x1, y1))]
    ax0, ax1 = min(p[0] for p in pts)-300, max(p[0] for p in pts)+300
    ay0, ay1 = min(p[1] for p in pts)-300, max(p[1] for p in pts)+300
    query = urllib.parse.urlencode([("service", "WCS"), ("version", "2.0.1"), ("request", "GetCoverage"),
                                    ("coverageId", "mrlc_download__NLCD_2021_Land_Cover_L48"),
                                    ("subset", f"X({ax0:.0f},{ax1:.0f})"), ("subset", f"Y({ay0:.0f},{ay1:.0f})"),
                                    ("format", "image/geotiff")])
    with urllib.request.urlopen(urllib.request.Request(f"{NLCD}?{query}", headers=AGENT), timeout=600) as response:
        nlcd_raw.write_bytes(response.read())
    print("Downloaded NLCD 2021", nlcd_raw.stat().st_size//1024, "KB", flush=True)
warp(str(nlcd_raw), OUT / f"{field.icao}_nlcd_30m.tif", 30, "near")

# ---- Canopy height tiles that touch the region (whole files: the region covers most of each)
index = CHM_CACHE / "tiles.geojson"
if not index.exists():
    with urllib.request.urlopen(urllib.request.Request(f"{CHM}/tiles.geojson", headers=AGENT), timeout=300) as response:
        index.write_bytes(response.read())
wanted = []
for feature in json.loads(index.read_text(encoding="utf-8"))["features"]:
    xs, ys = zip(*feature["geometry"]["coordinates"][0])
    if min(xs) < east and max(xs) > west and min(ys) < north and max(ys) > south:
        wanted.append(feature["properties"]["tile"])
for tile in wanted:
    target = CHM_CACHE / f"{tile}.tif"
    if target.exists():
        print("Cached canopy tile", tile, flush=True)
        continue
    with urllib.request.urlopen(urllib.request.Request(f"{CHM}/chm/{tile}.tif", headers=AGENT), timeout=1800) as response:
        part = target.with_suffix(".part")
        with part.open("wb") as out:
            while chunk := response.read(1 << 22):
                out.write(chunk)
        part.rename(target)
    print("Downloaded canopy tile", tile, target.stat().st_size//(1 << 20), "MB", flush=True)
region["chm_tiles"] = wanted
field_json.write_text(json.dumps(region, indent=2), encoding="utf-8")

# ---- OSM from the Geofabrik state extracts, clipped to the region (each state once; ways crossing the state line
# are in both, so the region scripts keep each OSM id once)
if args.skip_osm:
    raise SystemExit(0)
target = OUT / f"{field.icao}_region_osm.gpkg"
if target.exists():
    print("Cached", target.name, flush=True)
    raise SystemExit(0)
gdal.SetConfigOption("OSM_USE_CUSTOM_INDEXING", "NO")
gdal.SetConfigOption("OGR_INTERLEAVED_READING", "YES")
partial = target.with_suffix(".part.gpkg")
partial.unlink(missing_ok=True)
roads = ",".join(f"'{r}'" for r in ROADS)
where = {"multipolygons": "building IS NOT NULL OR \"natural\" = 'water' OR other_tags LIKE '%\"water\"=>%'",
         "lines": f"highway IN ({roads}) OR waterway IN ('river', 'stream', 'canal')"}
for state in STATES:
    pbf = PBF / f"{state}-latest.osm.pbf"
    if not pbf.exists():
        with urllib.request.urlopen(urllib.request.Request(GEOFABRIK.format(state=state), headers=AGENT), timeout=1800) as response:
            part = pbf.with_suffix(".part")
            with part.open("wb") as out:
                while chunk := response.read(1 << 22):
                    out.write(chunk)
            part.rename(pbf)
        print("Downloaded", pbf.name, pbf.stat().st_size//(1 << 20), "MB", flush=True)
    for layer, condition in where.items():
        gdal.VectorTranslate(str(partial), str(pbf), format="GPKG", layers=[layer], where=condition,
                             spatFilter=(west, south, east, north), accessMode="append", layerName=layer,
                             geometryType="PROMOTE_TO_MULTI", options=["-skipfailures"])
    print("Clipped OSM from", state, flush=True)
partial.rename(target)
ds = ogr.Open(str(target))
print("Wrote", target.name, {ds.GetLayer(i).GetName(): ds.GetLayer(i).GetFeatureCount() for i in range(ds.GetLayerCount())}, flush=True)
