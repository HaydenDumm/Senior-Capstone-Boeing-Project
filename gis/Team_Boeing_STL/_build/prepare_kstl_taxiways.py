"""Prepare terrain-fitted OSM draft taxiway/apron surfaces for the main Blender scene.

Run with QGIS Python (GDAL, pyproj, Shapely, NumPy).
Source GeoPackages are read only. Drafts remain unverified.
"""
import json
import math
from pathlib import Path

import numpy as np
import shapely
from osgeo import ogr
from pyproj import Transformer
from shapely.geometry import Polygon, box, shape
from shapely.ops import transform, unary_union

ogr.UseExceptions()
ROOT = Path(__file__).resolve().parent.parent
WORK = ROOT / "_working/terrain/KSTL"
OSM = ROOT / "_working/OSM/KSTL"
VECTORS = ROOT / "St_Louis/Data/Culture/Airfields_Boeing/KSTL/Vectors"
meta = json.loads((WORK / "KSTL_terrain_metadata.json").read_text(encoding="utf-8"))
origin = np.array([meta["origin_easting"], meta["origin_northing"]])
with np.load(WORK / "KSTL_mesh_triangles.npz") as data:
    vertices = data["vertices"].astype(float)
    faces = data["triangles"]
grid = vertices.reshape(500,500,3)
triangles = vertices[faces].reshape(499,499,2,3,3)
domain = box(vertices[:,0].min(),vertices[:,1].min(),vertices[:,0].max(),vertices[:,1].max())

def polygon_parts(geom):
    if geom.geom_type == "Polygon":
        return [geom] if geom.area > 1e-8 else []
    return [part for child in getattr(geom,"geoms",[]) for part in polygon_parts(child)]

def line_parts(geom):
    if geom.geom_type in ("LineString","LinearRing"):
        return [geom] if geom.length > 1e-6 else []
    return [part for child in getattr(geom,"geoms",[]) for part in line_parts(child)]

def features(path):
    ds = ogr.Open(str(path),0)
    layer = ds.GetLayer()
    converter = Transformer.from_crs(layer.GetSpatialRef().ExportToWkt(),32615,always_xy=True)
    for feature in layer:
        attrs = {field.GetName():feature.GetField(field.GetName()) for field in layer.schema}
        geom = shape(json.loads(feature.GetGeometryRef().ExportToJson()))
        if not geom.is_valid:
            raise ValueError(f"Invalid GIS feature {path.name} {feature.GetFID()}")
        projected = transform(converter.transform,geom)
        local = transform(lambda x,y,z=None:(np.asarray(x)-origin[0],np.asarray(y)-origin[1]),projected)
        yield {"source_file":str(path.relative_to(ROOT)),"source_fid":feature.GetFID(),"attributes":attrs},local

def elevation(x,y):
    col = (np.asarray(x)-grid[0,0,0])/20
    row = (grid[0,0,1]-np.asarray(y))/20
    assert np.all((col>=0)&(col<=499)&(row>=0)&(row<=499))
    c,r = np.minimum(col.astype(int),498),np.minimum(row.astype(int),498)
    u,v = col-c,row-r
    tl,bl,br,tr = grid[r,c,2],grid[r+1,c,2],grid[r+1,c+1,2],grid[r,c+1,2]
    return np.where(v>=u,tl+(br-bl)*u+(bl-tl)*v,tl+(tr-tl)*u+(br-tr)*v)

def drape(poly,lift):
    x0,y0,x1,y1 = poly.bounds
    c0=max(0,int(math.floor((x0-grid[0,0,0])/20)))
    c1=min(499,int(math.floor((x1-grid[0,0,0])/20))+1)
    r0=max(0,int(math.floor((grid[0,0,1]-y1)/20)))
    r1=min(499,int(math.floor((grid[0,0,1]-y0)/20))+1)
    source=triangles[r0:r1,c0:c1].reshape(-1,3,3)
    pieces=shapely.intersection(shapely.polygons(source[:,:,:2]),poly)
    output_vertices,output_faces=[],[]
    for tri,piece in zip(source,pieces):
        if piece.is_empty:
            continue
        a,b,c=tri
        inverse=np.linalg.inv(np.column_stack((b[:2]-a[:2],c[:2]-a[:2])))
        for part in polygon_parts(piece):
            for fragment in shapely.constrained_delaunay_triangles(part).geoms:
                xy=np.asarray(fragment.exterior.coords)[:3,:2]
                if np.linalg.det(np.array([xy[1]-xy[0],xy[2]-xy[0]]))<0:
                    xy=xy[::-1]
                weights=(xy-a[:2])@inverse.T
                z=a[2]+weights[:,0]*(b[2]-a[2])+weights[:,1]*(c[2]-a[2])+lift
                start=len(output_vertices)
                output_vertices.extend(np.column_stack((xy,z)).tolist())
                output_faces.append([start,start+1,start+2])
    result=np.asarray(output_vertices)
    assert len(result)>0, "Empty pavement geometry"
    points=result[np.asarray(output_faces),:2]
    ab,ac=points[:,1]-points[:,0],points[:,2]-points[:,0]
    area=float(np.sum(np.abs(ab[:,0]*ac[:,1]-ab[:,1]*ac[:,0]))/2)
    assert abs(area-poly.area)/poly.area<1e-5, (area,poly.area)
    assert np.allclose(result[:,2],elevation(result[:,0],result[:,1])+lift,atol=1e-5)
    return {"vertices":output_vertices,"faces":output_faces,"area_m2":poly.area}

runways=unary_union([geom for _,geom in features(VECTORS / "KSTL_Runways.gpkg")])
apron_source=list(features(OSM / "KSTL_OSM_Aprons.gpkg"))
taxi_source=list(features(OSM / "KSTL_OSM_Taxiway_Draft_Polygons.gpkg"))
centre_source=list(features(OSM / "KSTL_OSM_Taxiway_Centerlines.gpkg"))
boundary_source=list(features(OSM / "KSTL_OSM_Aerodrome_Boundary.gpkg"))
assert (len(taxi_source),len(apron_source),len(centre_source),len(boundary_source))==(6,8,280,1)

aprons=[]
apron_geometries=[]
covered=runways
for record,geom in apron_source:
    pavement=geom.intersection(domain).difference(covered)
    assert not pavement.is_empty
    assert pavement.intersection(runways).area<0.001
    aprons.append({**record,**drape(pavement,0.10)})
    apron_geometries.append(pavement)
    covered=covered.union(pavement)
taxiways=[]
taxi_geometries=[]
for record,geom in taxi_source:
    pavement=geom.intersection(domain).difference(covered)
    assert not pavement.is_empty
    assert pavement.intersection(covered).area<0.001
    taxiways.append({**record,**drape(pavement,0.10)})
    taxi_geometries.append(pavement)
    covered=covered.union(pavement)
paving=unary_union(apron_geometries+taxi_geometries)

def densify(line,lift):
    coords=np.asarray(line.coords)[:,:2]
    points=[]
    for start,end in zip(coords,coords[1:]):
        n=max(1,int(np.ceil(np.linalg.norm(end-start)/10)))
        points.extend(start+(end-start)*t for t in np.arange(n)/n)
    points.append(coords[-1])
    xy=np.asarray(points)
    return np.column_stack((xy,elevation(xy[:,0],xy[:,1])+lift)).tolist()

centrelines=[]
guide_shapes=[]
for record,line in centre_source:
    clipped=line.intersection(domain)
    parts=line_parts(clipped)
    centrelines.append({**record,"paths":[densify(part,0.18) for part in parts]})
    guide_shapes.append(clipped.buffer(0.09).intersection(paving))
guides=unary_union(guide_shapes)
assert guides.difference(paving).area<0.001
guide_geometry=drape(guides,0.145)
boundaries=[]
for record,geom in boundary_source:
    paths=[]
    for poly in polygon_parts(geom.intersection(domain)):
        paths.append(densify(poly.exterior,0.5))
        paths.extend(densify(ring,0.5) for ring in poly.interiors)
    boundaries.append({**record,"paths":paths})
stats={"draft_taxiway_polygons":len(taxiways),"apron_polygons":len(aprons),
       "centerline_features":len(centrelines),"boundary_features":len(boundaries),
       "taxiway_area_m2":sum(p.area for p in taxi_geometries),
       "apron_area_m2":sum(p.area for p in apron_geometries),
       "pavement_triangles":sum(len(p["faces"]) for p in taxiways+aprons),
       "all_drafts_unverified":True,"centerline_guides_are_nominal":True,
       "runway_overlap_m2":paving.intersection(runways).area,
       "taxiway_apron_overlap_m2":unary_union(taxi_geometries).intersection(unary_union(apron_geometries)).area}
output={"crs":"EPSG:32615","origin_easting":int(origin[0]),"origin_northing":int(origin[1]),
        "origin_elevation":meta["origin_elevation"],"stats":stats,"taxiways":taxiways,"aprons":aprons,
        "centrelines":centrelines,"boundaries":boundaries,"centerline_guides":guide_geometry}
(WORK / "KSTL_taxiways_blender.json").write_text(json.dumps(output,separators=(",",":")),encoding="utf-8")
(WORK / "KSTL_taxiways_summary.json").write_text(json.dumps(stats,indent=2),encoding="utf-8")
print(json.dumps(stats,indent=2),flush=True)
