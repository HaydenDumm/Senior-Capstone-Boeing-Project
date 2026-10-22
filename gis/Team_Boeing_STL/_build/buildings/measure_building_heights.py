"""Measure OSM building heights at an airfield from the 2017 USGS St. Louis lidar.

Run with QGIS Python after downloading the tiles listed in _working/lidar/tiles.json
(prepare_scene.py must have run so _working/OSM/<ICAO>/<ICAO>_OSM_Surrounding_Buildings.gpkg exists):
    python-qgis measure_building_heights.py <ICAO>
PDAL builds two 1 m grids over the aerodrome plus a 300 m margin: a surface model (highest non-noise
return) and a ground model (ground-classified returns). For each OSM footprint fully inside them:
  height_m = 90th percentile of the last-return surface inside the footprint shrunk by 1 m (and minus any
             other footprint inside it), minus the median ground
             in a ring 3-10 m outside it (rooftop clutter and antennas don't count)
  top_m    = 99.5th percentile minus the same ground (tower cabs, antennas)
A building with height_m under 2 m is flagged: it is newer than the 2017 survey or too low to measure.
Writes _working/lidar/<ICAO>_building_heights.csv; prepare_scene.py uses it in place of placeholder heights.
"""
import csv
import json
import shutil
import subprocess
import sys
from pathlib import Path

import numpy as np
import shapely
from osgeo import gdal, ogr
from pyproj import CRS, Transformer
from shapely.geometry import box, shape
from shapely.ops import transform

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from airfield import ROOT, parse_args  # noqa: E402

gdal.UseExceptions()
ogr.UseExceptions()
SURVEY = "USGS 3DEP MO_Saint_Louis_Lidar_2017_B17"
args, field = parse_args(__doc__)
LIDAR = ROOT / "_working/lidar"
PDAL = shutil.which("pdal") or r"C:\Program Files\QGIS 4.2.2\bin\pdal.exe"
tiles = [LIDAR / Path(t["url"]).name for t in json.loads((LIDAR / "tiles.json").read_text(encoding="utf-8"))
         if t["airfield"] == field.icao]
missing = [t.name for t in tiles if not t.exists()]
if missing:
    raise RuntimeError(f"{len(missing)} lidar tiles missing from {LIDAR}, e.g. {missing[0]}")

summary = json.loads(subprocess.run([PDAL, "info", "--summary", str(tiles[0])], capture_output=True, text=True,
                                    check=True).stdout)["summary"]
lidar_crs = CRS.from_wkt(summary["srs"]["horizontal"] or summary["srs"]["wkt"])
to_lidar = Transformer.from_crs(4326, lidar_crs, always_xy=True)


def read(path):
    ds = ogr.Open(str(path), 0)
    layer = ds.GetLayer()
    has_id = "osm_id" in {f.GetName() for f in layer.schema}
    return [(feature.GetField("osm_id") if has_id else None, transform(to_lidar.transform, shape(json.loads(feature.GetGeometryRef().ExportToJson()))))
            for feature in layer]


def towers(path):
    """OSM ids tagged as towers (aeroway=tower in the aeroway layer, man_made=tower in the building download)."""
    ds = ogr.Open(str(path), 0)
    layer = ds.GetLayer()
    names = {f.GetName() for f in layer.schema}
    found = set()
    for feature in layer:
        tags = json.loads(feature.GetField("tags_json") or "{}") if "tags_json" in names else {}
        if "aeroway" in names:
            tags["aeroway"] = feature.GetField("aeroway")
        if "tower" in (tags.get("aeroway"), tags.get("man_made")):
            found.add(feature.GetField("osm_id"))
    return found


boundary = shapely.union_all([g for _,g in read(field.vectors / f"{field.icao}_Airfield_Boundary.gpkg")])
x0,y0,x1,y1 = (np.floor(np.asarray(boundary.bounds)/10)*10 + [-300,-300,310,310]).tolist()
width, height = int(x1-x0), int(y1-y0)
dsm_path, dtm_path = LIDAR / f"{field.icao}_DSM_1m.tif", LIDAR / f"{field.icao}_DTM_1m.tif"
grid = {"resolution":1, "origin_x":x0, "origin_y":y0, "width":width, "height":height,
        "gdaldriver":"GTiff", "data_type":"float32", "nodata":-9999, "gdalopts":"COMPRESS=LZW,TILED=YES"}
# One linear chain (the pdal CLI runs a single leaf): writers pass their points on to the next stage.
pipeline = [str(t) for t in tiles] + [
    {"type":"filters.crop","bounds":f"([{x0},{x1}],[{y0},{y1}])"},
    # Last returns only: a roof stops the pulse, while tree canopy over a house lets later returns through,
    # so the surface shows the roof, not the trees. (The survey classifies only ground, noise and bridges.)
    {"type":"filters.expression","expression":"Classification != 7 && Classification != 18 && ReturnNumber == NumberOfReturns"},
    {"type":"writers.gdal","filename":str(dsm_path),"output_type":"max",**grid},
    {"type":"filters.range","limits":"Classification[2:2]"},
    {"type":"writers.gdal","filename":str(dtm_path),"output_type":"mean",**grid},
]
print(f"Gridding {len(tiles)} tiles over {width} x {height} m", flush=True)
subprocess.run([PDAL, "pipeline", "--stdin"], input=json.dumps({"pipeline":pipeline}), text=True, check=True)


def load(path):
    ds = gdal.Open(str(path))
    values = ds.ReadAsArray().astype(float)
    values[values == -9999] = np.nan
    gt = ds.GetGeoTransform()
    return values, gt


dsm, gt = load(dsm_path)
dtm, _ = load(dtm_path)
rows, cols = dsm.shape
coverage = box(gt[0], gt[3]+rows*gt[5], gt[0]+cols*gt[1], gt[3])


def cells(poly):
    """Values of both grids at the cell centres inside poly."""
    if poly.is_empty:
        return np.array([]), np.array([])
    bx0,by0,bx1,by1 = poly.bounds
    c0,c1 = max(0,int((bx0-gt[0])/gt[1])), min(cols,int((bx1-gt[0])/gt[1])+1)
    r0,r1 = max(0,int((by1-gt[3])/gt[5])), min(rows,int((by0-gt[3])/gt[5])+1)
    xx,yy = np.meshgrid(gt[0]+(np.arange(c0,c1)+0.5)*gt[1], gt[3]+(np.arange(r0,r1)+0.5)*gt[5])
    inside = shapely.contains_xy(poly, xx, yy)
    return dsm[r0:r1,c0:c1][inside], dtm[r0:r1,c0:c1][inside]


buildings, tower_ids = {}, set()
for path in (field.osm / f"{field.icao}_OSM_Aero_Buildings.gpkg", field.osm / f"{field.icao}_OSM_Surrounding_Buildings.gpkg"):
    for osm_id, geom in read(path):
        buildings.setdefault(osm_id, geom)
    tower_ids |= towers(path)
results = []
ids = list(buildings)
tree = shapely.STRtree([buildings[i] for i in ids])
for osm_id, poly in buildings.items():
    if not coverage.contains(poly.buffer(10)):
        continue
    inner = poly.buffer(-1.0)
    inner = inner if inner.area > 4 else poly
    # Leave out other footprints inside this one (a tower standing in its base building, for example).
    others = [buildings[ids[i]] for i in tree.query(inner) if ids[i] != osm_id]
    if others:
        trimmed = inner.difference(shapely.union_all(others))
        inner = trimmed if trimmed.area > 4 else inner
    roof, _ = cells(inner)
    _, ground = cells(poly.buffer(10).difference(poly.buffer(3)))
    roof, ground = roof[np.isfinite(roof)], ground[np.isfinite(ground)]
    if len(roof) < 3 or len(ground) < 5:
        results.append({"osm_id":osm_id,"is_tower":int(osm_id in tower_ids),"status":"too few lidar cells","roof_cells":len(roof)})
        continue
    base = float(np.median(ground))
    measured = float(np.percentile(roof,90))-base
    results.append({"osm_id":osm_id, "is_tower":int(osm_id in tower_ids), "height_m":round(measured,1), "top_m":round(float(np.percentile(roof,99.5))-base,1),
                    "ground_elev_m":round(base,2), "roof_cells":len(roof),
                    "status":"ok" if measured >= 2.0 else "no roof in 2017 lidar (newer or very low)", "survey":SURVEY})
out = LIDAR / f"{field.icao}_building_heights.csv"
with out.open("w", newline="", encoding="utf-8") as f:
    writer = csv.DictWriter(f, fieldnames=["osm_id","is_tower","height_m","top_m","ground_elev_m","roof_cells","status","survey"])
    writer.writeheader()
    writer.writerows(results)
ok = [r for r in results if r["status"] == "ok"]
print(f"{field.icao}: measured {len(ok)} of {len(buildings)} OSM buildings "
      f"({len(results)-len(ok)} flagged, {len(buildings)-len(results)} outside the lidar grid) -> {out}")
