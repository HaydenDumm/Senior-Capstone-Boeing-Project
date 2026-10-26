"""Prepare terrain-fitted runway surfaces, paint and building solids for an airfield's Blender scene.

Run with QGIS Python after prepare_terrain.py (and fetch_surrounding_buildings.py, if wanted):
    python-qgis prepare_scene.py <ICAO> [--surrounding]
Buildings: the OSM aeroway buildings (_working/OSM/<ICAO>/<ICAO>_OSM_Aero_Buildings.gpkg), plus any other OSM
buildings inside the aerodrome boundary from the fetch_surrounding_buildings.py download. --surrounding also
keeps the buildings outside the boundary (KSTL's high-fidelity scene uses it).
Writes _working/terrain/<ICAO>/<ICAO>_scene_additions.json and _scene_summary.json. OSM output stays unverified.
"""
import csv
import json
import math
import sys
from collections import Counter
from pathlib import Path

import numpy as np
import shapely
from osgeo import ogr, osr
from shapely.geometry import LineString, MultiPolygon, Polygon
from shapely.geometry.polygon import orient
from shapely.ops import polygonize, unary_union

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from airfield import ROOT, building_height, parse_args, runway_order  # noqa: E402
from terrain_mesh import TerrainMesh, polygon_parts  # noqa: E402

ogr.UseExceptions()
osr.UseExceptions()
args, field = parse_args(__doc__, lambda p: p.add_argument(
    "--surrounding", action="store_true", help="Also keep OSM buildings outside the aerodrome boundary"))
terrain = TerrainMesh(field)
stats = Counter()


def solid_geometry(poly, height):
    """Closed building solid: walls from below the lowest ground to `height` above the highest, flat roof."""
    poly = orient(poly, sign=1)
    rings = [list(poly.exterior.coords)[:-1]]+[list(r.coords)[:-1] for r in poly.interiors]
    xy = np.asarray([p for ring in rings for p in ring])
    lookup = {tuple(np.round(p,7)):i for i,p in enumerate(xy)}
    roof = []
    for triangle in shapely.constrained_delaunay_triangles(poly).geoms:
        coords = list(triangle.exterior.coords)[:-1]
        ids = [lookup[tuple(np.round(p,7))] for p in coords]
        a,b,c = xy[ids]
        if np.linalg.det(np.array([b-a,c-a]))<0:
            ids.reverse()
        roof.append(ids)
    assert abs(sum(Polygon(xy[t]).area for t in roof)-poly.area)/poly.area < 0.000001
    sample_points = [xy]
    for ring in rings:
        ring = np.asarray(ring)
        for start,end in zip(ring,np.roll(ring,-1,axis=0)):
            n = max(1,int(np.ceil(np.linalg.norm(end-start)/20)))
            sample_points.append(start+(end-start)*np.arange(n)[:,None]/n)
    x0,y0,x1,y1 = poly.bounds
    xx,yy = np.meshgrid(np.arange(x0,x1+1,20),np.arange(y0,y1+1,20))
    mask = shapely.contains_xy(poly,xx,yy)
    if np.any(mask):
        sample_points.append(np.column_stack((xx[mask],yy[mask])))
    samples = np.concatenate(sample_points)
    ground = terrain.elevation(samples[:,0],samples[:,1])
    bottom = float(ground.min()-0.5)
    floor = float(ground.max()+0.2)
    centre = np.array([poly.centroid.x,poly.centroid.y])
    count = len(xy)
    vertices = np.column_stack((np.tile(xy-centre,(2,1)),np.repeat([bottom-floor,height],count)))
    faces = []
    offset = 0
    for ring in rings:
        for i in range(len(ring)):
            j = (i+1)%len(ring)
            faces.append([offset+i,offset+j,count+offset+j,count+offset+i])
        offset += len(ring)
    roof_start = len(faces)
    faces.extend([[count+i for i in t] for t in roof])
    faces.extend([t[::-1] for t in roof])
    return {"vertices":vertices.tolist(),"faces":faces,"roof_start":roof_start,"roof_count":len(roof),
            "location":[*centre.tolist(),floor],"ground_min_z":float(ground.min()),"ground_max_z":float(ground.max())}


heights_path = ROOT / "_working/lidar" / f"{field.icao}_building_heights.csv"
measured = {}
if heights_path.exists():
    with heights_path.open(encoding="utf-8") as f:
        measured = {row["osm_id"]:row for row in csv.DictReader(f) if row["status"] == "ok"}
else:
    print("No lidar heights yet; run measure_building_heights.py to replace placeholder heights", flush=True)


def building(identifier, part, name, kind, tags, poly, category, source_layer):
    height, height_source, placeholder = building_height(tags)
    lidar = measured.get(identifier)
    if lidar and placeholder:
        # Towers are measured to the top of the cab; other buildings to their main roof.
        is_tower = "tower" in (tags.get("aeroway"), tags.get("man_made"))
        height = float(lidar["top_m"] if is_tower else lidar["height_m"])
        height_source, placeholder = f"{lidar['survey']} ({'top' if is_tower else '90th percentile roof'})", False
        stats["lidar_heights"] += 1
    stats[source_layer+"_buildings"] += 1
    stats["height_placeholders" if placeholder else "osm_height_tags"] += 1
    return {"osm_id":identifier,"part":part,"name":name,"building_type":kind,"category":category,
            "source_layer":source_layer,"height_metres":height,"height_source":height_source,
            "height_is_placeholder":placeholder,"verified":0,"footprint_area_m2":poly.area,
            "tile":[int(math.floor(poly.centroid.x/1000)),int(math.floor(poly.centroid.y/1000))],
            **solid_geometry(poly,height)}


boundary_path = field.osm / f"{field.icao}_OSM_Aerodrome_Boundary.gpkg"
airport = unary_union([g for _,g in terrain.features(boundary_path, ROOT)])
buildings = []

# OSM aeroway buildings (terminals, hangars, towers) are the airport's primary structures.
aero_ids, aero_footprints = set(), []
for record, geom in terrain.features(field.osm / f"{field.icao}_OSM_Aero_Buildings.gpkg", ROOT):
    attrs = record["attributes"]
    tags = {k:str(v) for k,v in attrs.items() if v not in (None,"") and k not in ("method","verified","osm_id")}
    kind = attrs.get("aeroway") or attrs.get("building") or "building"
    aero_ids.add(attrs["osm_id"])
    for index, poly in enumerate(polygon_parts(geom.intersection(terrain.domain), 4)):
        aero_footprints.append(poly)
        name = attrs.get("name") or f"{kind.title()} {record['source_fid']:02d}"
        buildings.append(building(attrs["osm_id"], index, name, kind, tags, poly, "airport", "aero"))

# Other OSM buildings from the crop download: inside the aerodrome boundary always, outside only with --surrounding.
overpass_path = field.osm / f"{field.icao}_OSM_Surrounding_Buildings.overpass.json"
raw = json.loads(overpass_path.read_text(encoding="utf-8")) if overpass_path.exists() else {"elements":[]}
if not overpass_path.exists():
    print("No building download found; run fetch_surrounding_buildings.py for buildings beyond the aeroway layer", flush=True)
stats["downloaded_features"] = len(raw["elements"])
relation_members = set()
parsed = []
for element in sorted(raw["elements"],key=lambda e:e["type"]!="relation"):
    tags = element.get("tags",{})
    if tags.get("building") in (None,"no"):
        continue
    try:
        if element["type"] == "relation":
            outer,inner = [],[]
            for member in element.get("members",[]):
                coords = [(p["lon"],p["lat"]) for p in member.get("geometry",[]) if "lon" in p]
                if len(coords)>1:
                    (inner if member.get("role")=="inner" else outer).append(LineString(coords))
            geom = unary_union(list(polygonize(unary_union(outer))))
            if inner:
                geom = geom.difference(unary_union(list(polygonize(unary_union(inner)))))
            if geom.is_empty:
                raise ValueError("Relation rings could not be assembled")
            relation_members.update(m["ref"] for m in element.get("members",[]) if m["type"]=="way")
        else:
            if element["id"] in relation_members:
                stats["relation_member_duplicates"] += 1
                continue
            coords = [(p["lon"],p["lat"]) for p in element.get("geometry",[])]
            if len(coords)<4 or coords[0]!=coords[-1]:
                raise ValueError("Building way is not a closed polygon")
            geom = Polygon(coords)
        if not geom.is_valid:
            geom = shapely.make_valid(geom)
            stats["repaired_geometries"] += 1
        parsed.append((element,geom))
    except (ValueError,KeyError) as error:
        stats["invalid_features"] += 1
        print("Skipping invalid",element["type"],element["id"],str(error),flush=True)

gpkg = field.osm / f"{field.icao}_OSM_Surrounding_Buildings.gpkg"
layer = None
if parsed and not gpkg.exists():
    wgs = osr.SpatialReference()
    wgs.ImportFromEPSG(4326)
    ds = ogr.GetDriverByName("GPKG").CreateDataSource(str(gpkg))
    layer = ds.CreateLayer(gpkg.stem,wgs,ogr.wkbMultiPolygon)
    for name,kind in (("osm_id",ogr.OFTString),("name",ogr.OFTString),("building",ogr.OFTString),
                      ("height_m",ogr.OFTReal),("height_source",ogr.OFTString),("placeholder",ogr.OFTInteger),
                      ("method",ogr.OFTString),("verified",ogr.OFTInteger),("tags_json",ogr.OFTString)):
        layer.CreateField(ogr.FieldDefn(name,kind))
    layer.StartTransaction()
for element,geom in parsed:
    identifier = f"{element['type']}/{element['id']}"
    if identifier in aero_ids:
        stats["aero_layer_duplicates"] += 1
        continue
    parts = polygon_parts(terrain.local(geom).intersection(terrain.domain), 0.00001)
    if not parts:
        stats["outside_terrain"] += 1
        continue
    if all(any(p.intersection(k).area/min(p.area,k.area)>0.95 for k in aero_footprints if p.intersects(k)) for p in parts):
        stats["overlapping_aero_buildings"] += 1
        continue
    tags = element["tags"]
    kind = tags.get("building","yes")
    for index,poly in enumerate(parts):
        if poly.area<4:
            stats["tiny_polygons"] += 1
            continue
        category = "airport" if airport.covers(poly.representative_point()) else "surrounding"
        if category == "surrounding" and not args.surrounding:
            stats["surrounding_skipped"] += 1
            continue
        buildings.append(building(identifier,index,tags.get("name",kind.title()),kind,tags,poly,category,category))
    if layer is not None:
        height,height_source,placeholder = building_height(tags)
        feature = ogr.Feature(layer.GetLayerDefn())
        feature.SetGeometry(ogr.CreateGeometryFromJson(shapely.to_geojson(terrain.to_wgs84(MultiPolygon(parts)))))
        values = {"osm_id":identifier,"name":tags.get("name",""),"building":kind,"height_m":height,
                  "height_source":height_source,"placeholder":int(placeholder),"method":"OSM_UNVERIFIED","verified":0,
                  "tags_json":json.dumps(tags)}
        for key,value in values.items():
            feature.SetField(key,value)
        layer.CreateFeature(feature)
if layer is not None:
    layer.CommitTransaction()
    ds = None

# Runways: earlier runways in runway_order keep the shared pavement where runways cross.
runway_source = sorted(terrain.features(field.vectors / f"{field.icao}_Runways.gpkg", ROOT),
                       key=lambda item:runway_order(item[0]["attributes"]))
covered = Polygon()
runways = []
for record,poly in runway_source:
    attrs = record["attributes"]
    original = np.asarray(poly.exterior.coords)[:-1,:2]
    edges = np.roll(original,-1,axis=0)-original
    axis = edges[np.argmax(np.linalg.norm(edges,axis=1))]
    axis = axis/np.linalg.norm(axis)
    across = np.array([-axis[1],axis[0]])
    surface = poly.difference(covered)
    covered = covered.union(poly)
    runways.append({"name":attrs["rwy_id"],"attributes":attrs,"axis":axis.tolist(),"across":across.tolist(),
                    "uv_origin":original.mean(axis=0).tolist(),**terrain.drape(surface,0.10)})
# Paint sits 1.5 cm above the 0.10 m pavement: close enough not to look stuck on, clear of depth fighting.
# Where runways cross they share one pavement, so no runway's side stripes run across it (the secondary runway's
# other markings already stop there, build_gis.py); centre-line stubs under 6 m left at the crossing are dropped.
footprints = [(record["attributes"]["rwy_id"],poly) for record,poly in runway_source]
markings = []
for record,poly in terrain.features(field.vectors / f"{field.icao}_Runway_Markings.gpkg", ROOT):
    attrs = record["attributes"]
    if attrs["mark_type"] == "SIDE_STRIPE":
        for rwy_id,footprint in footprints:
            if rwy_id != attrs["rwy_id"]:
                poly = poly.difference(footprint)
    for part in polygon_parts(poly,0.05):
        if attrs["mark_type"] == "CENTERLINE_STRIPE" and part.area < 6*attrs["width_ft"]*0.3048:
            stats["centerline_stubs_dropped"] += 1
            continue
        markings.append({**record,**terrain.drape(part,0.115),"lift":0.115})
designations = []
airport_data = field.adip()
for record,point in terrain.features(field.vectors / f"{field.icao}_Runway_Designations.gpkg", ROOT):
    attrs = record["attributes"]
    runway = next(r for r in airport_data["runways"] if r["runwayIdentifier"]==attrs["rwy_id"])
    end = next(e for e in runway["ends"] if e["runwayEndId"]==attrs["end_id"])
    other = next(e for e in runway["ends"] if e["runwayEndId"]!=attrs["end_id"])
    p0 = terrain.local(shapely.Point(end["longitude"],end["latitude"]))
    p1 = terrain.local(shapely.Point(other["longitude"],other["latitude"]))
    direction = np.array([p1.x-p0.x,p1.y-p0.y])
    designations.append({"attributes":attrs,"xy":[point.x,point.y],"direction":(direction/np.linalg.norm(direction)).tolist()})
assert len(runways) == len(airport_data["runways"]), "Runways GeoPackage does not match adip.json"
stats["runways"] = len(runways)
stats["markings"] = len(markings)
stats["designations"] = len(designations)
stats["include_surrounding"] = int(args.surrounding)
output = {"source":"OpenStreetMap contributors (ODbL)","source_url":"https://www.openstreetmap.org/copyright",
          "osm_timestamp":raw.get("osm3s",{}).get("timestamp_osm_base"),"stats":dict(stats),
          "buildings":buildings,"runways":runways,"markings":markings,"designations":designations}
field.working("scene_additions.json").write_text(json.dumps(output,separators=(",",":")),encoding="utf-8")
field.working("scene_summary.json").write_text(json.dumps(
    {k:v for k,v in output.items() if k not in ("buildings","runways","markings","designations")},indent=2),encoding="utf-8")
print(json.dumps(dict(stats),indent=2),flush=True)
print("Saved terrain-fitted runway surfaces and building solids",flush=True)
