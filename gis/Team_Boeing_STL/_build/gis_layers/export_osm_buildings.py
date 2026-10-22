"""Publish the OSM building footprints as delivery layers and add them to Team_Boeing_STL.qgz.

Run headless (close the project in QGIS first):  python-qgis export_osm_buildings.py
For each airfield, writes St_Louis/Data/Culture/OSM/Buildings/<ICAO>_OSM_Buildings.gpkg: one MultiPolygon layer in
EPSG:4326 with the OSM aeroway buildings and the surrounding-building download from _working/OSM/<ICAO>/ (each OSM id
once). The _working copies stay where they are; the build scripts read those.
Fields: osm_id, name, building (OSM building type), aeroway, height_m and height_source (USGS 2017 lidar where measured,
else the OSM height or levels tag, else a placeholder by building type), on_airport (inside the Airfield_Boundary
layer), src, src_date (the OSM download date), method, verified (0: not checked building by building) and notes.
Adds each layer to the airfield's group in the project as "<ICAO> OSM Buildings", hidden, and updates its row in
_build/LAYER_CATALOG.csv. Safe to re-run: layers, project entries and catalog rows are replaced.
"""
import csv
import json
import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from osgeo import ogr, osr  # noqa: E402
from qgis.core import QgsApplication, QgsFillSymbol, QgsProject, QgsVectorLayer  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parent))
from airfield import ADIP_KEYS, ROOT, building_height  # noqa: E402

ogr.UseExceptions()
OUT = ROOT / "St_Louis/Data/Culture/OSM/Buildings"
OUT.mkdir(parents=True, exist_ok=True)
FIELDS = [("osm_id", ogr.OFTString), ("name", ogr.OFTString), ("building", ogr.OFTString), ("aeroway", ogr.OFTString),
          ("height_m", ogr.OFTReal), ("height_source", ogr.OFTString), ("on_airport", ogr.OFTInteger),
          ("src", ogr.OFTString), ("src_date", ogr.OFTString), ("method", ogr.OFTString), ("verified", ogr.OFTInteger),
          ("notes", ogr.OFTString)]


def read(path):
    """(attributes dict, OGR geometry) for every feature of a GeoPackage; nothing if it's missing."""
    if not path.exists():
        return
    ds = ogr.Open(str(path))
    layer = ds.GetLayer()
    names = [layer.GetLayerDefn().GetFieldDefn(i).GetName() for i in range(layer.GetLayerDefn().GetFieldCount())]
    for feature in layer:
        yield {n: feature.GetField(n) for n in names}, feature.GetGeometryRef().Clone()


written = {}
for icao in ADIP_KEYS:
    osm = ROOT / "_working/OSM" / icao
    raw = osm / f"{icao}_OSM_Surrounding_Buildings.overpass.json"
    stamp = json.loads(raw.read_text(encoding="utf-8")).get("osm3s", {}).get("timestamp_osm_base", "")[:10] if raw.exists() else ""
    lidar = {}
    heights = ROOT / "_working/lidar" / f"{icao}_building_heights.csv"
    if heights.exists():
        with heights.open(encoding="utf-8") as f:
            lidar = {r["osm_id"]: r for r in csv.DictReader(f) if r["status"] == "ok"}
    boundary = ogr.Geometry(ogr.wkbMultiPolygon)
    for _, geom in read(ROOT / "St_Louis/Data/Culture/Airfields_Boeing" / icao / "Vectors" / f"{icao}_Airfield_Boundary.gpkg"):
        boundary = boundary.Union(geom)
    features = {}
    for attrs, geom in read(osm / f"{icao}_OSM_Aero_Buildings.gpkg"):
        tags = {k: str(v) for k, v in attrs.items() if v not in (None, "") and k not in ("method", "verified", "osm_id")}
        features[attrs["osm_id"]] = (tags, geom)
    for attrs, geom in read(osm / f"{icao}_OSM_Surrounding_Buildings.gpkg"):
        if attrs["osm_id"] not in features:
            features[attrs["osm_id"]] = (json.loads(attrs["tags_json"] or "{}"), geom)

    path = OUT / f"{icao}_OSM_Buildings.gpkg"
    path.unlink(missing_ok=True)
    srs = osr.SpatialReference()
    srs.ImportFromEPSG(4326)
    srs.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    ds = ogr.GetDriverByName("GPKG").CreateDataSource(str(path))
    layer = ds.CreateLayer(path.stem, srs, ogr.wkbMultiPolygon)
    for name, kind in FIELDS:
        layer.CreateField(ogr.FieldDefn(name, kind))
    layer.StartTransaction()
    measured = 0
    for osm_id, (tags, geom) in sorted(features.items()):
        row = lidar.get(osm_id)
        if row:
            tower = row["is_tower"] == "1"
            height = float(row["top_m"] if tower else row["height_m"])
            source = f"USGS 2017 lidar ({'top' if tower else '90th percentile roof'})"
            measured += 1
        else:
            height, source, _ = building_height(tags)
        feature = ogr.Feature(layer.GetLayerDefn())
        feature.SetGeometry(ogr.ForceToMultiPolygon(geom))
        values = {"osm_id": osm_id, "name": tags.get("name", ""), "building": tags.get("building", "yes"),
                  "aeroway": tags.get("aeroway", ""), "height_m": round(height, 1), "height_source": source,
                  "on_airport": int(not boundary.IsEmpty() and boundary.Intersects(geom.Centroid())),
                  "src": "OpenStreetMap contributors (ODbL), https://www.openstreetmap.org/copyright",
                  "src_date": stamp, "method": "OSM", "verified": 0,
                  "notes": "Footprint as mapped in OSM; not checked building by building."}
        for key, value in values.items():
            feature.SetField(key, value)
        layer.CreateFeature(feature)
    layer.CommitTransaction()
    ds = None
    written[icao] = (path, len(features), measured)
    print(f"{icao}: {len(features)} buildings ({measured} lidar heights) -> {path.relative_to(ROOT)}", flush=True)

# QGIS project: one hidden layer per airfield group.
app = QgsApplication([], False)
app.initQgis()
project = QgsProject.instance()
qgz = ROOT / "Team_Boeing_STL.qgz"
if not project.read(str(qgz)):
    raise RuntimeError(f"Could not read {qgz}")
tree = project.layerTreeRoot()
for icao, (path, _, _) in written.items():
    name = f"{icao} OSM Buildings"
    for old in project.mapLayersByName(name):
        project.removeMapLayer(old)
    layer = QgsVectorLayer(str(path), name, "ogr")
    if not layer.isValid():
        raise RuntimeError(f"Invalid layer {path}")
    layer.renderer().setSymbol(QgsFillSymbol.createSimple(
        {"color": "190,170,140,160", "outline_color": "90,70,50,255", "outline_width": "0.2"}))
    project.addMapLayer(layer, False)
    group = tree.findGroup(icao) or tree
    group.addLayer(layer).setItemVisibilityChecked(False)
if not project.write(str(qgz)):
    raise RuntimeError(f"Could not write {qgz}")
app.exitQgis()

# Layer catalog rows.
catalog = ROOT / "_build/LAYER_CATALOG.csv"
with catalog.open(encoding="utf-8", newline="") as f:
    reader = csv.DictReader(f)
    columns, rows = reader.fieldnames, list(reader)
rows = [r for r in rows if r["layer"] != "OSM_Buildings"]
for icao, (path, count, measured) in written.items():
    rows.append({"file": path.relative_to(ROOT).as_posix(), "airfield": icao, "layer": "OSM_Buildings",
                 "geometry": "MultiPolygon", "features": count,
                 "status_by_method": f"OSM: {count} ({measured} with lidar heights)",
                 "fields": "; ".join(name for name, _ in FIELDS)})
with catalog.open("w", encoding="utf-8", newline="") as f:
    writer = csv.DictWriter(f, fieldnames=columns)
    writer.writeheader()
    writer.writerows(rows)
print("Added to", qgz.name, "and", catalog.name, flush=True)
