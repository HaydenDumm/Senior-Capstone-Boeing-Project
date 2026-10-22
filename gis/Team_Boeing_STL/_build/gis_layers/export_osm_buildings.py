"""Publish the OSM building footprints as delivery layers and add them to Team_Boeing_STL.qgz.

Run headless (close the project in QGIS first):  python-qgis export_osm_buildings.py
For each airfield, writes St_Louis/OSM/Buildings/<ICAO>_OSM_Buildings.gpkg: one MultiPolygon layer in
EPSG:4326 with the OSM aeroway buildings and the surrounding-building download from _working/OSM/<ICAO>/ (each OSM id
once). The _working copies stay where they are; the build scripts read those.
Fields: osm_id, name, building (OSM building type), aeroway, height_m and height_source (USGS 2017 lidar where measured,
else the OSM height or levels tag, else a placeholder by building type), on_airport (inside the Airfield_Boundary
layer), src, src_date (the OSM download date), method, verified (0: not checked building by building) and notes.
Adds each layer to the airfield's "OSM culture" group in the project as "<ICAO> OSM Buildings", hidden, and updates
its row in _build/LAYER_CATALOG.csv. Safe to re-run: layers, project entries and catalog rows are replaced.
"""
import csv
import json
import sys
from pathlib import Path

from osgeo import ogr, osr

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from airfield import ADIP_KEYS, OSM_DELIVERY, ROOT, Airfield, building_height  # noqa: E402
from delivery import Entry, publish  # noqa: E402
from qgis.core import QgsFillSymbol  # noqa: E402

ogr.UseExceptions()
OUT = OSM_DELIVERY / "Buildings"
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
    for _, geom in read(Airfield(icao).vectors / f"{icao}_Airfield_Boundary.gpkg"):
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


def style(layer):
    layer.renderer().setSymbol(QgsFillSymbol.createSimple(
        {"color": "190,170,140,160", "outline_color": "90,70,50,255", "outline_width": "0.2"}))


publish([Entry(path, icao, "OSM_Buildings", "MultiPolygon", count, f"OSM: {count} ({measured} with lidar heights)",
               "; ".join(name for name, _ in FIELDS), f"{icao} OSM Buildings", "OSM culture", style)
         for icao, (path, count, measured) in written.items()])
