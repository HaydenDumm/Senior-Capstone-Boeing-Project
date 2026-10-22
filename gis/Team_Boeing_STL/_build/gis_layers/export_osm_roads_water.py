"""Publish OSM roads and water bodies as delivery layers and add them to Team_Boeing_STL.qgz.

Run headless (close the project in QGIS first):  python-qgis export_osm_roads_water.py
Reads _working/OSM/<ICAO>/<ICAO>_OSM_Landcover.overpass.json (fetch_osm_landcover.py) and writes, in EPSG:4326:
  St_Louis/OSM/Roads/<ICAO>_OSM_Roads_<class>.gpkg   LineString, one file per airfield and road class:
      MajorHighways  motorway, trunk and their links        Arterials    primary, secondary and their links
      MinorHighways  tertiary, unclassified and their links Residential  residential, living_street, service
    Footways, cycleways, paths, tracks, steps, driveways and parking aisles are left out (not drivable, or too small
    to see from the air). Fields: osm_id, name, ref, highway, service, lanes, oneway, width_m (lanes x 3.5 m, at
    least the class's typical width), surface, bridge, tunnel, layer, src, src_date, method, verified, notes.
  St_Louis/OSM/Waterbodies/<ICAO>_OSM_Waterbodies.gpkg       MultiPolygon: natural=water, riverbanks,
    reservoirs and basins (relations assembled from their outer and inner rings). Fields: osm_id, name, water
    (the OSM water type), area_m2 and the same source fields.
Each layer goes into the airfield's "OSM culture" group in the project, hidden, with its row in LAYER_CATALOG.csv.
Safe to re-run: files, project entries and catalog rows are replaced.
"""
import json
import sys
from pathlib import Path

from osgeo import ogr, osr
from pyproj import Geod
from shapely.geometry import LineString, Polygon
from shapely.ops import polygonize, unary_union
import shapely

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from airfield import ADIP_KEYS, OSM_DELIVERY, ROAD_WIDTH, ROOT  # noqa: E402
from delivery import Entry, publish  # noqa: E402
from qgis.core import QgsFillSymbol, QgsLineSymbol  # noqa: E402

ogr.UseExceptions()
CLASSES = {"MajorHighways": ("motorway", "trunk", "motorway_link", "trunk_link"),
           "Arterials": ("primary", "secondary", "primary_link", "secondary_link"),
           "MinorHighways": ("tertiary", "unclassified", "tertiary_link"),
           "Residential": ("residential", "living_street", "service")}
MINOR = {"driveway", "parking_aisle", "drive-through"}
TYPICAL = {**ROAD_WIDTH, "living_street": 5}
COLOURS = {"MajorHighways": ("200,60,40", "1.0"), "Arterials": ("230,140,40", "0.7"),
           "MinorHighways": ("240,200,60", "0.5"), "Residential": ("150,150,150", "0.3")}
SOURCE = "OpenStreetMap contributors (ODbL), https://www.openstreetmap.org/copyright"
ROAD_FIELDS = [("osm_id", ogr.OFTString), ("name", ogr.OFTString), ("ref", ogr.OFTString), ("highway", ogr.OFTString),
               ("service", ogr.OFTString), ("lanes", ogr.OFTInteger), ("oneway", ogr.OFTInteger),
               ("width_m", ogr.OFTReal), ("surface", ogr.OFTString), ("bridge", ogr.OFTInteger),
               ("tunnel", ogr.OFTInteger), ("layer", ogr.OFTInteger)]
WATER_FIELDS = [("osm_id", ogr.OFTString), ("name", ogr.OFTString), ("water", ogr.OFTString), ("area_m2", ogr.OFTReal)]
COMMON = [("src", ogr.OFTString), ("src_date", ogr.OFTString), ("method", ogr.OFTString), ("verified", ogr.OFTInteger),
          ("notes", ogr.OFTString)]
geod = Geod(ellps="WGS84")


def create(path, geometry, fields):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.unlink(missing_ok=True)
    srs = osr.SpatialReference()
    srs.ImportFromEPSG(4326)
    srs.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    ds = ogr.GetDriverByName("GPKG").CreateDataSource(str(path))
    layer = ds.CreateLayer(path.stem, srs, geometry)
    for name, kind in fields+COMMON:
        layer.CreateField(ogr.FieldDefn(name, kind))
    return ds, layer


def add(layer, geom, values):
    feature = ogr.Feature(layer.GetLayerDefn())
    feature.SetGeometry(ogr.CreateGeometryFromWkb(shapely.to_wkb(geom)))
    for key, value in values.items():
        if value is not None:
            feature.SetField(key, value)
    layer.CreateFeature(feature)


def integer(value):
    try:
        return int(str(value).split(";")[0])
    except ValueError:
        return None


def water_polygon(element):
    """Polygon of a closed way, or of a relation's outer rings minus its inner rings; None if it doesn't close."""
    if element["type"] == "way":
        coords = [(p["lon"], p["lat"]) for p in element.get("geometry", [])]
        return Polygon(coords) if len(coords) >= 4 and coords[0] == coords[-1] else None
    rings = {"outer": [], "inner": []}
    for member in element.get("members", []):
        coords = [(p["lon"], p["lat"]) for p in member.get("geometry", []) if "lon" in p]
        if len(coords) > 1:
            rings["inner" if member.get("role") == "inner" else "outer"].append(LineString(coords))
    shape = unary_union(list(polygonize(unary_union(rings["outer"])))) if rings["outer"] else None
    if shape is not None and rings["inner"]:
        shape = shape.difference(unary_union(list(polygonize(unary_union(rings["inner"])))))
    return shape if shape is not None and not shape.is_empty else None


def line_style(colour, width):
    def style(layer):
        layer.renderer().setSymbol(QgsLineSymbol.createSimple({"color": colour, "width": width}))
    return style


def water_style(layer):
    layer.renderer().setSymbol(QgsFillSymbol.createSimple(
        {"color": "90,150,210,170", "outline_color": "40,90,160,255", "outline_width": "0.2"}))


entries = []
for icao in ADIP_KEYS:
    raw = json.loads((ROOT / "_working/OSM" / icao / f"{icao}_OSM_Landcover.overpass.json").read_text(encoding="utf-8"))
    stamp = raw.get("osm3s", {}).get("timestamp_osm_base", "")[:10]
    common = {"src": SOURCE, "src_date": stamp, "method": "OSM", "verified": 0}
    # Roads, one file per class.
    for road_class, kinds in CLASSES.items():
        path = OSM_DELIVERY / "Roads" / f"{icao}_OSM_Roads_{road_class}.gpkg"
        ds, layer = create(path, ogr.wkbLineString, ROAD_FIELDS)
        layer.StartTransaction()
        count = 0
        for element in raw["elements"]:
            tags = element.get("tags", {})
            coords = [(p["lon"], p["lat"]) for p in element.get("geometry", [])]
            if element["type"] != "way" or tags.get("highway") not in kinds or tags.get("service") in MINOR or len(coords) < 2:
                continue
            lanes = integer(tags.get("lanes"))
            typical = TYPICAL.get(tags["highway"], 6)
            add(layer, LineString(coords), {
                **common, "osm_id": f"way/{element['id']}", "name": tags.get("name", ""), "ref": tags.get("ref", ""),
                "highway": tags["highway"], "service": tags.get("service", ""), "lanes": lanes,
                "oneway": int(tags.get("oneway") in ("yes", "1", "-1") or tags["highway"].startswith("motorway")),
                "width_m": max(typical, (lanes or 0)*3.5), "surface": tags.get("surface", ""),
                "bridge": int(tags.get("bridge", "no") not in ("no", "")), "tunnel": int(tags.get("tunnel", "no") not in ("no", "")),
                "layer": integer(tags.get("layer")) or 0,
                "notes": "Centre line as mapped in OSM; width_m is typical for the road class and lane count, not measured."})
            count += 1
        layer.CommitTransaction()
        ds = None
        print(f"{icao} {road_class}: {count} roads", flush=True)
        entries.append(Entry(path, icao, f"OSM_Roads_{road_class}", "LineString", count, f"OSM: {count}",
                             "; ".join(n for n, _ in ROAD_FIELDS+COMMON), f"{icao} OSM Roads – {road_class}",
                             "OSM culture", line_style(*COLOURS[road_class])))
    # Water bodies.
    path = OSM_DELIVERY / "Waterbodies" / f"{icao}_OSM_Waterbodies.gpkg"
    ds, layer = create(path, ogr.wkbMultiPolygon, WATER_FIELDS)
    layer.StartTransaction()
    count = 0
    for element in raw["elements"]:
        tags = element.get("tags", {})
        if not (tags.get("natural") == "water" or tags.get("waterway") == "riverbank" or
                tags.get("landuse") in ("reservoir", "basin")):
            continue
        shape = water_polygon(element)
        if shape is None:
            continue
        shape = shapely.make_valid(shape)
        parts = [g for g in shapely.get_parts(shape) if g.geom_type == "Polygon"]
        if not parts:
            continue
        geom = shapely.MultiPolygon(parts)
        add(layer, geom, {**common, "osm_id": f"{element['type']}/{element['id']}", "name": tags.get("name", ""),
                          "water": tags.get("water") or tags.get("landuse") or tags.get("waterway") or "water",
                          "area_m2": round(abs(geod.geometry_area_perimeter(geom)[0]), 1),
                          "notes": "Outline as mapped in OSM."})
        count += 1
    layer.CommitTransaction()
    ds = None
    print(f"{icao} Waterbodies: {count}", flush=True)
    entries.append(Entry(path, icao, "OSM_Waterbodies", "MultiPolygon", count, f"OSM: {count}",
                         "; ".join(n for n, _ in WATER_FIELDS+COMMON), f"{icao} OSM Waterbodies", "OSM culture",
                         water_style))
publish(entries)
