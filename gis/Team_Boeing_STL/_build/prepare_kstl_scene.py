"""Prepare surrounding OSM massing and terrain-fitted FAA runway surfaces.

Run with QGIS Python after fetch_kstl_surrounding_buildings.py.
All new OSM GIS output remains in the unverified working directory.
"""
import json
import math
import re
from collections import Counter
from pathlib import Path

import numpy as np
import shapely
from osgeo import ogr, osr
from pyproj import Transformer
from shapely.geometry import LineString, MultiPolygon, Polygon, box, shape
from shapely.geometry.polygon import orient
from shapely.ops import polygonize, transform, unary_union

ogr.UseExceptions()
osr.UseExceptions()
ROOT = Path(__file__).resolve().parent.parent
WORK = ROOT / "_working/terrain/KSTL"
OSM = ROOT / "_working/OSM/KSTL"
VECTORS = ROOT / "St_Louis/Data/Culture/Airfields_Boeing/KSTL/Vectors"
meta = json.loads((WORK / "KSTL_terrain_metadata.json").read_text(encoding="utf-8"))
previous = json.loads((WORK / "KSTL_buildings.json").read_text(encoding="utf-8"))["buildings"]
known_ids = {b["osm_id"] for b in previous}
known_footprints = [Polygon(b["footprint_xy"]) for b in previous]
forward = Transformer.from_crs(4326, 32615, always_xy=True)
backward = Transformer.from_crs(32615, 4326, always_xy=True)
origin = np.array([meta["origin_easting"], meta["origin_northing"]])
with np.load(WORK / "KSTL_mesh_triangles.npz") as data:
    terrain_vertices = data["vertices"].astype(float)
    terrain_faces = data["triangles"]
terrain_grid = terrain_vertices.reshape(500,500,3)
triangles_grid = terrain_vertices[terrain_faces].reshape(499,499,2,3,3)
domain = box(terrain_vertices[:,0].min()+0.01,terrain_vertices[:,1].min()+0.01,
             terrain_vertices[:,0].max()-0.01,terrain_vertices[:,1].max()-0.01)

def polygons(geom):
    if geom.geom_type == "Polygon":
        return [geom] if geom.area > 0.00001 else []
    if hasattr(geom,"geoms"):
        return [p for child in geom.geoms for p in polygons(child)]
    return []

def local_geometry(geom):
    projected = transform(forward.transform, geom)
    return transform(lambda x,y,z=None:(np.asarray(x)-origin[0],np.asarray(y)-origin[1]),projected)

def elevation(x,y):
    col = (np.asarray(x)-terrain_grid[0,0,0])/20
    row = (terrain_grid[0,0,1]-np.asarray(y))/20
    if np.any((col<0)|(row<0)|(col>499)|(row>499)):
        raise ValueError("Coordinate outside Blender terrain")
    c,r = np.minimum(col.astype(int),498),np.minimum(row.astype(int),498)
    u,v = col-c,row-r
    tl,bl,br,tr = terrain_grid[r,c,2],terrain_grid[r+1,c,2],terrain_grid[r+1,c+1,2],terrain_grid[r,c+1,2]
    return np.where(v>=u,tl+(br-bl)*u+(bl-tl)*v,tl+(tr-tl)*u+(br-tr)*v)

def get_ogr_features(path):
    ds = ogr.Open(str(path),0)
    layer = ds.GetLayer()
    for feature in layer:
        attrs = {field.GetName():feature.GetField(field.GetName()) for field in layer.schema}
        geom = shape(json.loads(feature.GetGeometryRef().ExportToJson()))
        yield attrs, local_geometry(geom)

airport = unary_union([g for _,g in get_ogr_features(OSM / "KSTL_OSM_Aerodrome_Boundary.gpkg")])
raw = json.loads((OSM / "KSTL_OSM_Surrounding_Buildings.overpass.json").read_text(encoding="utf-8"))
elements = raw["elements"]
stats = Counter(downloaded_features=len(elements))
relation_members = set()
parsed = []
for element in sorted(elements,key=lambda e:e["type"]!="relation"):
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

def building_height(tags):
    raw_height = tags.get("height","")
    match = re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*(m|metres?|meters?|ft|feet|')?\s*",raw_height)
    if match:
        value = float(match[1])*(0.3048 if match[2] in ("ft","feet","'") else 1)
        if 1<=value<=250:
            return value,"OSM height tag",False
    levels = tags.get("building:levels","")
    if re.fullmatch(r"\d+(?:\.\d+)?",levels) and 0<float(levels)<=60:
        return max(3,float(levels)*3),"OSM levels x 3 m (estimate)",True
    kind = tags.get("building","yes")
    height = 6 if kind in ("house","detached","semidetached_house","terrace","residential","bungalow") else 8
    if kind in ("garage","garages","shed","hut","carport"):
        height = 3
    elif kind in ("apartments","office","hotel"):
        height = 12
    elif kind in ("industrial","warehouse","retail","commercial"):
        height = 10
    if tags.get("aeroway")=="hangar":
        height = 12
    elif tags.get("aeroway")=="terminal":
        height = 15
    return height,"Placeholder by building type",True

def solid_geometry(poly,height):
    poly = orient(poly,sign=1)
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
            n=max(1,int(np.ceil(np.linalg.norm(end-start)/20)))
            sample_points.append(start+(end-start)*np.arange(n)[:,None]/n)
    x0,y0,x1,y1 = poly.bounds
    xx,yy=np.meshgrid(np.arange(x0,x1+1,20),np.arange(y0,y1+1,20))
    mask=shapely.contains_xy(poly,xx,yy)
    if np.any(mask):
        sample_points.append(np.column_stack((xx[mask],yy[mask])))
    samples=np.concatenate(sample_points)
    ground=elevation(samples[:,0],samples[:,1])
    bottom=float(ground.min()-0.5)
    floor=float(ground.max()+0.2)
    centre=np.array([poly.centroid.x,poly.centroid.y])
    xy_local=xy-centre
    count=len(xy)
    vertices=np.column_stack((np.tile(xy_local,(2,1)),np.repeat([bottom-floor,height],count)))
    faces=[]
    offset=0
    for ring in rings:
        for i in range(len(ring)):
            j=(i+1)%len(ring)
            faces.append([offset+i,offset+j,count+offset+j,count+offset+i])
        offset+=len(ring)
    roof_start=len(faces)
    faces.extend([[count+i for i in t] for t in roof])
    faces.extend([t[::-1] for t in roof])
    return {"vertices":vertices.tolist(),"faces":faces,"roof_start":roof_start,"roof_count":len(roof),
            "location":[*centre.tolist(),floor],"ground_min_z":float(ground.min()),"ground_max_z":float(ground.max())}

gpkg=OSM / "KSTL_OSM_Surrounding_Buildings.gpkg"
if gpkg.exists():
    raise RuntimeError(f"Working GeoPackage already exists: {gpkg}; preserve it or choose a new output")
driver=ogr.GetDriverByName("GPKG")
ds=driver.CreateDataSource(str(gpkg))
wgs=osr.SpatialReference()
wgs.ImportFromEPSG(4326)
layer=ds.CreateLayer("KSTL_OSM_Surrounding_Buildings",wgs,ogr.wkbMultiPolygon)
for name,kind in (("osm_id",ogr.OFTString),("name",ogr.OFTString),("building",ogr.OFTString),
                  ("height_m",ogr.OFTReal),("height_source",ogr.OFTString),("placeholder",ogr.OFTInteger),
                  ("method",ogr.OFTString),("verified",ogr.OFTInteger),("tags_json",ogr.OFTString)):
    layer.CreateField(ogr.FieldDefn(name,kind))
layer.StartTransaction()
buildings=[]
for element,geom in parsed:
    identifier=f"{element['type']}/{element['id']}"
    if identifier in known_ids:
        stats["existing_airport_duplicates"]+=1
        continue
    local=local_geometry(geom).intersection(domain)
    parts=polygons(local)
    if not parts:
        stats["outside_terrain"]+=1
        continue
    if all(any(p.intersection(k).area/min(p.area,k.area)>0.95 for k in known_footprints if p.intersects(k)) for p in parts):
        stats["overlapping_existing_airport"]+=1
        continue
    tags=element["tags"]
    height,height_source,placeholder=building_height(tags)
    kind=tags.get("building","yes")
    for index,poly in enumerate(parts):
        if poly.area<4:
            stats["tiny_polygons"]+=1
            continue
        category="airport" if airport.covers(poly.representative_point()) else "surrounding"
        record={"osm_id":identifier,"part":index,"name":tags.get("name",kind.title()),"building_type":kind,
                "category":category,"height_metres":height,"height_source":height_source,
                "height_is_placeholder":placeholder,"verified":0,"footprint_area_m2":poly.area,
                "tile":[int(math.floor(poly.centroid.x/1000)),int(math.floor(poly.centroid.y/1000))],
                **solid_geometry(poly,height)}
        buildings.append(record)
        stats[category+"_buildings"]+=1
        stats["height_placeholders" if placeholder else "osm_height_tags"]+=1
    if not parts:
        continue
    projected=transform(lambda x,y,z=None:(np.asarray(x)+origin[0],np.asarray(y)+origin[1]),MultiPolygon(parts))
    geographic=transform(backward.transform,projected)
    feature=ogr.Feature(layer.GetLayerDefn())
    feature.SetGeometry(ogr.CreateGeometryFromJson(shapely.to_geojson(geographic)))
    values={"osm_id":identifier,"name":tags.get("name",""),"building":kind,"height_m":height,
            "height_source":height_source,"placeholder":int(placeholder),"method":"OSM_UNVERIFIED","verified":0,
            "tags_json":json.dumps(tags)}
    for key,value in values.items():
        feature.SetField(key,value)
    layer.CreateFeature(feature)
layer.CommitTransaction()
ds=None

def draped_surface(poly,lift):
    x0,y0,x1,y1=poly.bounds
    c0=max(0,int(math.floor((x0-terrain_grid[0,0,0])/20)))
    c1=min(499,int(math.floor((x1-terrain_grid[0,0,0])/20))+1)
    r0=max(0,int(math.floor((terrain_grid[0,0,1]-y1)/20)))
    r1=min(499,int(math.floor((terrain_grid[0,0,1]-y0)/20))+1)
    source=triangles_grid[r0:r1,c0:c1].reshape(-1,3,3)
    triangle_shapes=shapely.polygons(source[:,:,:2])
    intersections=shapely.intersection(triangle_shapes,poly)
    vertices=[]
    faces=[]
    for triangle,piece in zip(source,intersections):
        if piece.is_empty:
            continue
        a,b,c=triangle
        matrix=np.column_stack((b[:2]-a[:2],c[:2]-a[:2]))
        inverse=np.linalg.inv(matrix)
        for part in polygons(piece):
            for roof in shapely.constrained_delaunay_triangles(part).geoms:
                xy=np.asarray(roof.exterior.coords)[:3,:2]
                if np.linalg.det(np.array([xy[1]-xy[0],xy[2]-xy[0]]))<0:
                    xy=xy[::-1]
                uv=(xy-a[:2])@inverse.T
                z=a[2]+uv[:,0]*(b[2]-a[2])+uv[:,1]*(c[2]-a[2])+lift
                start=len(vertices)
                vertices.extend(np.column_stack((xy,z)).tolist())
                faces.append([start,start+1,start+2])
    vertex_array=np.asarray(vertices)
    area=sum(Polygon(vertex_array[f,:2]).area for f in faces)
    assert abs(area-poly.area)/poly.area<0.00001
    return {"vertices":vertices,"faces":faces}

runway_source=list(get_ogr_features(VECTORS / "KSTL_Runways.gpkg"))
runway_source.sort(key=lambda item:{"12R/30L":0,"12L/30R":1,"11/29":2,"06/24":3}[item[0]["rwy_id"]])
covered=Polygon()
runways=[]
runway_axes={}
for attrs,poly in runway_source:
    original=np.asarray(poly.exterior.coords)[:-1,:2]
    edges=np.roll(original,-1,axis=0)-original
    axis=edges[np.argmax(np.linalg.norm(edges,axis=1))]
    axis=axis/np.linalg.norm(axis)
    across=np.array([-axis[1],axis[0]])
    runway_axes[attrs["rwy_id"]]=(original.mean(axis=0),axis,across)
    surface=poly.difference(covered)
    covered=covered.union(poly)
    runways.append({"name":attrs["rwy_id"],"attributes":attrs,"area_m2":surface.area,
                    "axis":axis.tolist(),"across":across.tolist(),"uv_origin":original.mean(axis=0).tolist(),
                    **draped_surface(surface,0.10)})
markings=[]
for attrs,poly in get_ogr_features(VECTORS / "KSTL_Runway_Markings.gpkg"):
    markings.append({"attributes":attrs,**draped_surface(poly,0.14)})
designations=[]
airport_data=json.loads((ROOT / "_build/adip.json").read_text(encoding="utf-8"))["STL"]
for attrs,point in get_ogr_features(VECTORS / "KSTL_Runway_Designations.gpkg"):
    runway=next(r for r in airport_data["runways"] if r["runwayIdentifier"]==attrs["rwy_id"])
    end=next(e for e in runway["ends"] if e["runwayEndId"]==attrs["end_id"])
    other=next(e for e in runway["ends"] if e["runwayEndId"]!=attrs["end_id"])
    p0=np.asarray(forward.transform(end["longitude"],end["latitude"]))
    p1=np.asarray(forward.transform(other["longitude"],other["latitude"]))
    direction=(p1-p0)/np.linalg.norm(p1-p0)
    designations.append({"attributes":attrs,"xy":[point.x,point.y],"direction":direction.tolist()})
stats["runways"]=len(runways)
stats["markings"]=len(markings)
stats["designations"]=len(designations)
assert len(runways)==4 and len(markings)==432 and len(designations)==8
output={"source":"OpenStreetMap contributors (ODbL)","source_url":"https://www.openstreetmap.org/copyright",
        "osm_timestamp":raw.get("osm3s",{}).get("timestamp_osm_base"),"stats":dict(stats),
        "buildings":buildings,"runways":runways,"markings":markings,"designations":designations}
(WORK / "KSTL_scene_additions.json").write_text(json.dumps(output,separators=(",",":")),encoding="utf-8")
(WORK / "KSTL_scene_summary.json").write_text(json.dumps({k:v for k,v in output.items() if k not in ("buildings","runways","markings","designations")},indent=2),encoding="utf-8")
print(json.dumps(dict(stats),indent=2),flush=True)
print("Saved terrain-fitted runway surfaces and building solids",flush=True)
