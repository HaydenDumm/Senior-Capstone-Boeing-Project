"""Copy the reviewed OSM taxiway, apron and boundary drafts into an airfield's deliverable GeoPackages.

Run with QGIS Python:  python-qgis promote_osm_drafts.py <ICAO> [--force] [--unverified]
Fills Vectors/<ICAO>_Taxiways, _Ramps_Aprons and _Airfield_Boundary. Refuses to touch a layer that already has
features unless --force is given (which replaces them).

Taxiways: the draft pavement (_working/OSM/<ICAO>/<ICAO>_OSM_Taxiway_Draft_Polygons.gpkg) is one merged surface,
so it is cut into one polygon per taxiway piece by nearest OSM centerline. Names come from the OSM `ref` tag.
An unnamed segment takes the name of a named segment it continues in a straight line (within 30 degrees).
Pieces with no name keep twy_id empty. Width is the imagery-measured width the draft was buffered with
(apply_osm_refinements.TWY_WIDTH_FT).
Aprons: OSM apron polygons, with runway pavement and overlaps with earlier aprons removed.
Pass --unverified when the drafts have not yet been checked against imagery.
"""
import json
import math
import sys
from collections import defaultdict
from pathlib import Path

import numpy as np
import shapely
from osgeo import ogr, osr
from pyproj import Transformer
from shapely.geometry import LineString, MultiPoint, Point, shape
from shapely.ops import transform, unary_union

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from airfield import parse_args  # noqa: E402
from apply_osm_refinements import MAIN_RWY, OSM_SRC, TWY_WIDTH_FT  # noqa: E402

ogr.UseExceptions()
osr.UseExceptions()
FT = 0.3048
REVIEW_DATE = "2026-10-19"
SURFACES = {"asphalt": "ASPH", "concrete": "CONC", "paved": "PAVED", "grass": "TURF", "gravel": "GRVL"}
args, field = parse_args(__doc__, lambda p: (
    p.add_argument("--force", action="store_true", help="Replace features already in the deliverable layers"),
    p.add_argument("--unverified", action="store_true", help="Write verified = 0 (drafts not yet checked on imagery)")))
to_utm = Transformer.from_crs(4326, 32615, always_xy=True)
to_wgs = Transformer.from_crs(32615, 4326, always_xy=True)
airport = field.adip()
towered = airport["controlTowerFlag"] == "Y"
verified = 0 if args.unverified else 1
review_note = "" if args.unverified else f"Checked against imagery by the team {REVIEW_DATE}."


def read(path):
    if not path.exists():
        return []
    ds = ogr.Open(str(path), 0)
    layer = ds.GetLayer()
    return [({f.GetName():feature.GetField(f.GetName()) for f in layer.schema},
             transform(to_utm.transform, shape(json.loads(feature.GetGeometryRef().ExportToJson()))))
            for feature in layer]


def polygons(geom, min_area=0.0):
    if geom.geom_type == "Polygon":
        return [geom] if geom.area > min_area else []
    return [p for g in getattr(geom, "geoms", []) for p in polygons(g, min_area)]


# ---- Taxiway centerlines: names, widths and continuation
runways = unary_union([g for _,g in read(field.vectors / f"{field.icao}_Runways.gpkg")])
main = next(r for r in airport["runways"] if r["runwayIdentifier"] == MAIN_RWY[field.icao])
main_line = LineString([to_utm.transform(e["longitude"], e["latitude"]) for e in main["ends"]])
segments = []
for attrs, geom in read(field.osm / f"{field.icao}_OSM_Taxiway_Centerlines.gpkg"):
    if attrs.get("aeroway") != "taxiway":
        continue  # the drafts were built from taxiways only; taxilanes were dropped
    for line in ([geom] if geom.geom_type == "LineString" else list(geom.geoms)):
        segments.append({"ref":(attrs.get("ref") or "").strip().upper(), "geom":line, "osm_id":attrs.get("osm_id"),
                         "surface":SURFACES.get((attrs.get("surface") or "").lower(), ""),
                         "width":TWY_WIDTH_FT[field.icao](line.distance(main_line)/FT)})


def ends(line):
    coords = np.asarray(line.coords)[:,:2]
    out = []
    for tip, inner in ((coords[0], coords[1]), (coords[-1], coords[-2])):
        direction = tip-inner
        out.append((tip, direction/np.linalg.norm(direction)))
    return out


named_from_osm = sum(1 for s in segments if s["ref"])
changed = True
while changed:
    changed = False
    for s in segments:
        if s["ref"]:
            continue
        names = set()
        for tip, outward in ends(s["geom"]):
            for other in segments:
                if not other["ref"]:
                    continue
                for other_tip, other_outward in ends(other["geom"]):
                    # Continuation: the two lines meet end to end and point away from each other.
                    if np.linalg.norm(tip-other_tip) < 1.0 and np.dot(outward, other_outward) < -math.cos(math.radians(30)):
                        names.add(other["ref"])
        if len(names) == 1:
            s["ref"] = names.pop()
            s["propagated"] = True
            changed = True
propagated = sum(1 for s in segments if s.get("propagated"))

# Unnamed segments that touch each other form one unnamed taxiway.
unnamed = [i for i,s in enumerate(segments) if not s["ref"]]
parent = {i:i for i in unnamed}
def find(i):
    while parent[i] != i:
        parent[i] = parent[parent[i]]
        i = parent[i]
    return i
for a_index, a in enumerate(unnamed):
    for b in unnamed[a_index+1:]:
        if segments[a]["geom"].distance(segments[b]["geom"]) < 1.0:
            parent[find(a)] = find(b)
for i in unnamed:
    segments[i]["group"] = f"_unnamed_{find(i)}"
for s in segments:
    s["key"] = (s["ref"] or s["group"], s["width"])

# ---- Split the reviewed draft pavement by nearest centerline (Voronoi cells of densified centerlines)
draft = unary_union([g for _,g in read(field.osm / f"{field.icao}_OSM_Taxiway_Draft_Polygons.gpkg")])
# Junctions belong to the more important taxiway (named, then longest): a centerline point lying on a
# higher-priority taxiway's pavement is left out, so connectors don't cut wedges across the taxiway they join.
key_length = defaultdict(float)
for s in segments:
    key_length[s["key"]] += s["geom"].length
priority = {key:(not key[0].startswith("_"), length, key[0]) for key,length in key_length.items()}
tree = shapely.STRtree([s["geom"] for s in segments])
points, keys, seen = [], [], set()
for s in segments:
    line = s["geom"]
    reach = max(t["width"] for t in segments)*FT/2+1.5
    stronger = [segments[i] for i in tree.query(line.buffer(reach))
                if segments[i]["key"] != s["key"] and priority[segments[i]["key"]] > priority[s["key"]]]
    for distance in np.linspace(0, line.length, max(2, int(math.ceil(line.length/4))+1)):
        point = line.interpolate(distance)
        if any(point.distance(t["geom"]) < t["width"]*FT/2+1.5 for t in stronger):
            continue
        rounded = (round(point.x, 2), round(point.y, 2))
        if rounded not in seen:
            seen.add(rounded)
            points.append(point)
            keys.append(s["key"])
cells = shapely.voronoi_polygons(MultiPoint(points), extend_to=draft.envelope.buffer(1000), ordered=True)
regions = defaultdict(list)
for cell, key in zip(cells.geoms, keys):
    regions[key].append(cell)
pieces = []
for key, cell_list in regions.items():
    for poly in polygons(shapely.union_all(cell_list).intersection(draft)):
        pieces.append({"key":key, "geom":poly})
# Fold slivers (from cell edges grazing the pavement outline) into the neighbour they share most edge with.
pieces.sort(key=lambda p:p["geom"].area)
while pieces and pieces[0]["geom"].area < 20:
    sliver = pieces.pop(0)
    shared = [(p["geom"].boundary.intersection(sliver["geom"].boundary).length, p) for p in pieces]
    length, host = max(shared, key=lambda item:item[0])
    if length <= 0:
        host = min(pieces, key=lambda p:p["geom"].distance(sliver["geom"]))
    host["geom"] = unary_union([host["geom"], sliver["geom"]])
    if host["geom"].geom_type != "Polygon":
        host["geom"] = max(polygons(host["geom"]), key=lambda g:g.area)
    pieces.sort(key=lambda p:p["geom"].area)
assert abs(sum(p["geom"].area for p in pieces)-draft.area)/draft.area < 0.001, "Split pavement area does not match the draft"

by_key = defaultdict(list)
for s in segments:
    by_key[s["key"]].append(s)
taxiways = []
for piece in sorted(pieces, key=lambda p:(p["key"][0].startswith("_"), p["key"][0], -p["geom"].area)):
    members = by_key[piece["key"]]
    name, width = piece["key"]
    surfaces = [s["surface"] for s in members if s["surface"]]
    notes = [review_note] if review_note else []
    if any(s.get("propagated") for s in members):
        notes.append("Name partly carried along unnamed OSM segments that continue this taxiway.")
    if name.startswith("_"):
        notes.append("No taxiway name in OSM; take it from the airport diagram.")
    if not towered:
        notes.append("Non-towered airport: no movement area.")
    notes.append("Cut from the merged draft surface by nearest centerline; junction fillets are approximate.")
    taxiways.append({"twy_id":None if name.startswith("_") else name, "width_ft":float(width),
                     "surface":max(set(surfaces), key=surfaces.count) if surfaces else None,
                     "movement_area":int(towered), "src":"OpenStreetMap (ODbL) taxiway centerlines "
                     + ", ".join(sorted({s["osm_id"] for s in members if s["osm_id"]})[:6])
                     + ("..." if len({s["osm_id"] for s in members}) > 6 else "")
                     + "; width measured on Esri World Imagery 2026-10-06",
                     "src_date":"", "method":"OSM_BUFFERED_CLIPPED_SPLIT", "verified":verified,
                     "notes":" ".join(notes), "geom":piece["geom"]})

# ---- Aprons and boundary
aprons = []
covered = runways
for attrs, geom in read(field.osm / f"{field.icao}_OSM_Aprons.gpkg"):
    clipped = geom.difference(covered)
    covered = covered.union(geom)
    notes = [review_note] if review_note else []
    if clipped.area < geom.area-1:
        notes.append(f"Overlap with runways or other aprons removed ({geom.area-clipped.area:.0f} m2).")
    for poly in polygons(clipped, 5):
        aprons.append({"name":attrs.get("name") or attrs.get("ref") or None,
                       "surface":SURFACES.get((attrs.get("surface") or "").lower()),
                       "movement_area":0, "src":OSM_SRC.format(attrs["osm_id"]), "src_date":"", "method":"OSM",
                       "verified":verified, "notes":" ".join(notes), "geom":poly})
boundaries = []
for attrs, geom in read(field.osm / f"{field.icao}_OSM_Aerodrome_Boundary.gpkg"):
    for poly in polygons(geom):
        boundaries.append({"name":attrs.get("name") or airport["name"], "src":OSM_SRC.format(attrs["osm_id"]),
                           "src_date":"", "method":"OSM", "verified":verified, "notes":review_note, "geom":poly})


def write(kind, records):
    path = field.vectors / f"{field.icao}_{kind}.gpkg"
    ds = ogr.Open(str(path), 1)
    layer = ds.GetLayer()
    if layer.GetFeatureCount() and not args.force:
        raise RuntimeError(f"{path.name} already has {layer.GetFeatureCount()} features; pass --force to replace them")
    names = {f.GetName() for f in layer.schema}
    layer.StartTransaction()
    for feature in list(layer):
        layer.DeleteFeature(feature.GetFID())
    for record in records:
        feature = ogr.Feature(layer.GetLayerDefn())
        geom = transform(to_wgs.transform, record["geom"])
        feature.SetGeometry(ogr.CreateGeometryFromWkb(shapely.to_wkb(geom)))
        for key, value in record.items():
            if key != "geom" and value is not None:
                assert key in names, (path.name, key)
                feature.SetField(key, value)
        layer.CreateFeature(feature)
    layer.CommitTransaction()
    ds = None
    print(f"{path.name}: {len(records)} features")


write("Taxiways", taxiways)
write("Ramps_Aprons", aprons)
write("Airfield_Boundary", boundaries)
print(f"Centerline segments: {len(segments)} taxiway, {named_from_osm} named in OSM, {propagated} named by continuation, "
      f"{sum(1 for s in segments if not s['ref'])} unnamed")
print("Named taxiways:", sorted({t["twy_id"] for t in taxiways if t["twy_id"]}))
print(f"Pavement: draft {draft.area:.0f} m2, split {sum(t['geom'].area for t in taxiways):.0f} m2; "
      f"aprons {sum(a['geom'].area for a in aprons):.0f} m2")
