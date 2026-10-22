"""Fetch USDA NAIP aerial imagery (public domain) for an airfield's 10 km terrain crop.

Run with QGIS Python after prepare_terrain.py:  python-qgis fetch_naip.py <ICAO> [--resolution 1.0]
Reads the cloud-optimized NAIP GeoTIFFs Microsoft's Planetary Computer hosts, windowed, so only the crop is
downloaded. Uses the newest NAIP year that fully covers the crop. Writes an RGB, JPEG-compressed GeoTIFF in
UTM 15N aligned to the terrain crop: St_Louis_Imagery/Data/Imagery/<ICAO>_NAIP_<year>_<res>m.tif,
plus the near-infrared band as _working/landcover/<ICAO>_NAIP_<year>_NIR_<res>m.tif for land-cover classification
"""
import json
import sys
import urllib.request
from pathlib import Path

from osgeo import gdal, osr
from shapely.geometry import box, shape
from shapely.ops import unary_union

sys.path.insert(0, str(Path(__file__).resolve().parent))
from airfield import ROOT, parse_args  # noqa: E402

gdal.UseExceptions()
osr.UseExceptions()
args, field = parse_args(__doc__, lambda p: p.add_argument("--resolution", type=float, default=1.0,
                                                           help="Output pixel size in metres (NAIP is 0.6 m)"))
for key, value in {"GDAL_DISABLE_READDIR_ON_OPEN":"EMPTY_DIR", "GDAL_HTTP_MULTIRANGE":"YES",
                   "GDAL_HTTP_MERGE_CONSECUTIVE_RANGES":"YES", "VSI_CACHE":"TRUE", "GDAL_HTTP_MAX_RETRY":"4"}.items():
    gdal.SetConfigOption(key, value)
meta = json.loads(field.working("terrain_metadata.json").read_text(encoding="utf-8"))
x0,y0,x1,y1 = meta["crop_bounds_utm"]
utm, wgs = osr.SpatialReference(), osr.SpatialReference()
utm.ImportFromEPSG(32615)
wgs.ImportFromEPSG(4326)
for crs in (utm, wgs):
    crs.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
to_wgs = osr.CoordinateTransformation(utm, wgs)
corners = [to_wgs.TransformPoint(x,y)[:2] for x,y in ((x0,y0),(x0,y1),(x1,y0),(x1,y1))]
crop = box(min(c[0] for c in corners), min(c[1] for c in corners), max(c[0] for c in corners), max(c[1] for c in corners))


def post(url, body):
    request = urllib.request.Request(url, data=json.dumps(body).encode(), headers={"Content-Type":"application/json"})
    with urllib.request.urlopen(request, timeout=120) as response:
        return json.load(response)


items = post("https://planetarycomputer.microsoft.com/api/stac/v1/search",
             {"collections":["naip"], "bbox":list(crop.bounds), "limit":200})["features"]
by_year = {}
for item in items:
    by_year.setdefault(item["properties"]["datetime"][:4], []).append(item)
year = next((y for y in sorted(by_year, reverse=True)
             if unary_union([shape(i["geometry"]) for i in by_year[y]]).covers(crop)), None)
if year is None:
    raise RuntimeError("No NAIP year fully covers the crop")
with urllib.request.urlopen("https://planetarycomputer.microsoft.com/api/sas/v1/token/naip", timeout=60) as response:
    token = json.load(response)["token"]
dates = sorted({item["properties"]["datetime"][:10] for item in by_year[year]})
out_dir = ROOT / "St_Louis_Imagery/Data/Imagery"
out_dir.mkdir(parents=True, exist_ok=True)
label = f"{args.resolution:g}".replace(".", "p")
output = out_dir / f"{field.icao}_NAIP_{year}_{label}m.tif"
print(f"{field.icao}: NAIP {year} ({', '.join(dates)}), {len(by_year[year])} quarter-quads -> {output.name}", flush=True)

# Copy each quarter-quad's part of the crop to a local file first, one read at a time: a dropped or
# throttled network read then raises (and is retried) instead of leaving garbage in the mosaic.
cache = ROOT / "_working/imagery_cache" / field.icao
cache.mkdir(parents=True, exist_ok=True)
local = []
for item in by_year[year]:
    path = cache / f"{item['id']}_rgbn.tif"  # red, green, blue, near-infrared
    src_crs = osr.SpatialReference()
    src_crs.ImportFromEPSG(item["properties"]["proj:epsg"])
    src_crs.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    to_src = osr.CoordinateTransformation(utm, src_crs)
    xs, ys = zip(*[to_src.TransformPoint(x,y)[:2] for x,y in ((x0,y0),(x0,y1),(x1,y0),(x1,y1))])
    window = box(min(xs), min(ys), max(xs), max(ys)).buffer(20)
    window = window.intersection(box(*item["properties"]["proj:bbox"]))
    if window.is_empty:
        continue
    for attempt in range(1, 6):
        try:
            if not path.exists():
                gdal.Translate(str(path), f"/vsicurl/{item['assets']['image']['href']}?{token}",
                               projWin=[window.bounds[0], window.bounds[3], window.bounds[2], window.bounds[1]],
                               bandList=[1,2,3,4], creationOptions=["COMPRESS=DEFLATE","TILED=YES"])
            check = gdal.Open(str(path))
            for band in range(1, 5):
                check.GetRasterBand(band).Checksum()  # reads every block; a truncated file raises here
            check = None
            break
        except RuntimeError as error:
            path.unlink(missing_ok=True)
            print(f"  {item['id']}: attempt {attempt} failed ({error}); retrying", flush=True)
    else:
        raise RuntimeError(f"Could not download {item['id']}")
    local.append(str(path))
    print(f"  {item['id']}: ok ({path.stat().st_size/1e6:.0f} MB)", flush=True)
output.unlink(missing_ok=True)  # Warp would otherwise paint into the old file
gdal.Warp(str(output), local, format="GTiff", dstSRS="EPSG:32615", outputBounds=[x0,y0,x1,y1],
          xRes=args.resolution, yRes=args.resolution, resampleAlg="cubic", srcBands=[1,2,3], dstBands=[1,2,3],
          creationOptions=["COMPRESS=JPEG","JPEG_QUALITY=88","PHOTOMETRIC=YCBCR","TILED=YES","BIGTIFF=IF_SAFER"])
# Near-infrared separately: classify_landcover.py uses it to tell vegetation, water and pavement apart.
nir = ROOT / "_working/landcover" / f"{field.icao}_NAIP_{year}_NIR_{label}m.tif"
nir.parent.mkdir(parents=True, exist_ok=True)
nir.unlink(missing_ok=True)
gdal.Warp(str(nir), local, format="GTiff", dstSRS="EPSG:32615", outputBounds=[x0,y0,x1,y1],
          xRes=args.resolution, yRes=args.resolution, resampleAlg="cubic", srcBands=[4], dstBands=[1],
          creationOptions=["COMPRESS=DEFLATE","TILED=YES"])
image = gdal.Open(str(output), gdal.GA_Update)
image.SetMetadata({"SOURCE":f"USDA NAIP {year} via Microsoft Planetary Computer (public domain)",
                   "ACQUISITION_DATES":", ".join(dates), "QUARTER_QUADS":", ".join(i["id"] for i in by_year[year])})
image.BuildOverviews("AVERAGE", [2,4,8,16])
image = None
print(f"Saved {output} ({output.stat().st_size/1e6:.0f} MB)", flush=True)
