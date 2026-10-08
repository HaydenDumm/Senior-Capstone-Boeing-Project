"""Add prepared OSM pavement to the existing main KSTL.blend, with a backup."""
import json
import shutil
from datetime import datetime, timezone
from pathlib import Path

import bpy
import numpy as np
from mathutils import Vector

ROOT=Path(__file__).resolve().parent.parent
WORK=ROOT / "_working/terrain/KSTL"
data=json.loads((WORK / "KSTL_taxiways_blender.json").read_text(encoding="utf-8"))
path=Path(bpy.data.filepath)
assert path.name=="KSTL.blend"
scene=bpy.context.scene
original_time=path.stat().st_mtime_ns
assert scene["terrain_crs"]==data["crs"]
assert scene["terrain_origin_easting"]==data["origin_easting"]
assert scene["terrain_origin_northing"]==data["origin_northing"]
assert scene["terrain_origin_elevation"]==data["origin_elevation"]
original={o.name:(o.type,tuple(o.location),tuple(o.scale),o.data.as_pointer() if o.data else None) for o in bpy.data.objects}
backup=path.parent / "backups" / ("KSTL_before_taxiways_"+datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")+".blend")
backup.parent.mkdir(exist_ok=True)
assert not backup.exists()
shutil.copy2(path,backup)
parent=bpy.data.collections["03_TAXIWAYS"]
if len(parent.all_objects):
    raise RuntimeError("Taxiway collection already has assets; refusing to duplicate them")

def collection(name,parent):
    result=bpy.data.collections.get(name)
    if result is None:
        result=bpy.data.collections.new(name)
        parent.children.link(result)
    return result

taxi_collection=collection("Taxiway pavement (OSM draft)",parent)
apron_collection=collection("Apron pavement (OSM draft)",parent)
reference_collection=collection("Taxiway centerlines (OSM reference)",parent)
boundary_collection=collection("Airport boundary (OSM reference)",bpy.data.collections["00_REFERENCE"])
marking_collection=collection("Taxiway centerline guides (unverified)",bpy.data.collections["04_MARKINGS"])
base=bpy.data.materials["Runway - weathered concrete (procedural)"]

def pavement_material(name,low,high):
    mat=base.copy()
    mat.name=name
    mat.diffuse_color=(*((np.asarray(low)+np.asarray(high))/2),1)
    ramp=next(node for node in mat.node_tree.nodes if node.type=="VALTORGB")
    ramp.color_ramp.elements[0].color=(*low,1)
    ramp.color_ramp.elements[1].color=(*high,1)
    mat["description"]="Embedded procedural concrete for initial OSM draft pavement; confirm materials against imagery."
    return mat

taxi_material=pavement_material("Taxiway - draft concrete",(0.22,0.215,0.195),(0.38,0.37,0.335))
apron_material=pavement_material("Apron - draft concrete",(0.28,0.27,0.25),(0.46,0.445,0.41))
yellow=bpy.data.materials.get("Taxiway - yellow centerline guide paint")
if yellow is None:
    yellow=bpy.data.materials["Runway - white pavement paint"].copy()
    yellow.name="Taxiway - yellow centerline guide paint"
    yellow.diffuse_color=(0.80,0.59,0.04,1)
    yellow.node_tree.nodes.get("Principled BSDF").inputs["Base Color"].default_value=(0.80,0.59,0.04,1)

def surface(name,record,target,mat):
    # Thin buffered ribbons can produce sub-millimetre slivers at intersections.
    # Filter using Blender's float32 coordinate precision before creating faces.
    coordinates=np.asarray(record["vertices"],dtype=np.float32)
    triangles=np.asarray(record["faces"],dtype=np.int32)
    points=coordinates[triangles,:2].astype(np.float64)
    ab,ac=points[:,1]-points[:,0],points[:,2]-points[:,0]
    valid=(ab[:,0]*ac[:,1]-ab[:,1]*ac[:,0])>0.0001
    assert np.any(valid)
    mesh=bpy.data.meshes.new(name+" mesh")
    mesh.from_pydata(coordinates.tolist(),[],triangles[valid].tolist())
    mesh.update()
    assert min(p.normal.z for p in mesh.polygons)>0
    obj=bpy.data.objects.new(name,mesh)
    target.objects.link(obj)
    mesh.materials.append(mat)
    uv=mesh.uv_layers.new(name="Pavement metres")
    indices=np.empty(len(mesh.loops),dtype=np.int32)
    mesh.loops.foreach_get("vertex_index",indices)
    xy=np.asarray(record["vertices"],dtype=np.float32)[:,:2]
    uv.data.foreach_set("uv",xy[indices].ravel())
    obj["verified"]=0
    obj["placement_method"]="Clipped to actual terrain triangles; real metre coordinates"
    if "source_file" in record:
        obj["source_file"]=record["source_file"]
        obj["source_fid"]=record["source_fid"]
        for key,value in record["attributes"].items():
            if value is not None:
                obj[key]=value
    obj["source_area_m2"]=record["area_m2"]
    obj["tiny_triangle_count_removed"]=int(np.count_nonzero(~valid))
    return obj

for record in data["taxiways"]:
    surface(f"KSTL Taxiway draft {record['source_fid']:02d}",record,taxi_collection,taxi_material)
for record in data["aprons"]:
    name=record["attributes"].get("name") or f"Apron {record['source_fid']:02d}"
    obj=surface("KSTL "+name+" [OSM draft]",record,apron_collection,apron_material)
    obj["surface_material_is_placeholder"]=record["attributes"].get("surface")!="concrete"
guide=surface("Taxiway yellow centerline guides [unverified]",data["centerline_guides"],marking_collection,yellow)
guide["method"]="OSM_CENTERLINE_VISUAL_GUIDE"
guide["description"]="Nominal 0.18 m yellow ribbons clipped to taxiway/apron pavement; not surveyed paint."
guide["source_feature_count"]=len(data["centrelines"])

def reference_curve(name,record,target,width):
    curve=bpy.data.curves.new(name+" curve","CURVE")
    curve.dimensions="3D"
    curve.resolution_u=1
    curve.bevel_depth=width
    curve.bevel_resolution=0
    for points in record["paths"]:
        spline=curve.splines.new("POLY")
        spline.points.add(len(points)-1)
        spline.points.foreach_set("co",np.column_stack((points,np.ones(len(points)))).astype(np.float32).ravel())
    obj=bpy.data.objects.new(name,curve)
    target.objects.link(obj)
    obj.hide_render=True
    obj.hide_set(True)
    obj["reference_only"]=True
    obj["source_file"]=record["source_file"]
    obj["source_fid"]=record["source_fid"]
    obj["verified"]=0
    for key,value in record["attributes"].items():
        if value is not None:
            obj[key]=value
    return obj

for record in data["centrelines"]:
    attrs=record["attributes"]
    label=attrs.get("ref") or attrs.get("aeroway") or "centerline"
    reference_curve(f"OSM {label} centerline {record['source_fid']:03d}",record,reference_collection,0.08)
for record in data["boundaries"]:
    obj=reference_curve("KSTL airport boundary [OSM reference]",record,boundary_collection,0.5)
    obj.show_in_front=True
parent["description"]="Initial taxiway/apron pavement from OSM drafts, with hidden source-centerline references."
parent["verified"]=False
scene["draft_taxiway_polygons"]=len(data["taxiways"])
scene["draft_apron_polygons"]=len(data["aprons"])
scene["taxiway_centerline_features"]=len(data["centrelines"])
note=bpy.data.texts.get("KSTL Taxiways - source and draft status") or bpy.data.texts.new("KSTL Taxiways - source and draft status")
note.clear()
note.write(
    "Six taxiway draft polygons and eight OSM apron polygons, fitted to the actual terrain triangles.\n"
    "Runway overlaps and taxiway/apron overlaps have been removed; grass islands and apron holes are preserved.\n"
    "03_TAXIWAYS contains separate taxiway pavement, apron pavement and centerline-reference subcollections.\n"
    "All 280 source centerline features are imported as hidden curves; enable their eye icons for GIS review.\n"
    "The airport boundary is a hidden curve in 00_REFERENCE > Airport boundary (OSM reference).\n"
    "Visible yellow guides are nominal 0.18 m ribbons based on OSM centerlines, clipped to new pavement.\n"
    "Widths, junction fillets, pavement materials and markings need imagery review. All new assets remain unverified.\n"
    "Procedural materials and all geometry are embedded in KSTL.blend; no external texture images are required.\n"
    "OpenStreetMap contributors (ODbL), https://www.openstreetmap.org/copyright\n"
    f"Previous main file backup: {backup.name}\n"
)
old_note=bpy.data.texts.get("KSTL main scene - assets and sources")
if old_note:
    contents=old_note.as_string()
    old_note.clear()
    old_note.write(contents.replace("No taxiway/apron pavement has been added.",
        "Draft taxiway/apron pavement has been added; see KSTL Taxiways - source and draft status."))
terrain_note=bpy.data.texts.get("KSTL Terrain - coordinates and source")
if terrain_note:
    contents=terrain_note.as_string()
    terrain_note.clear()
    terrain_note.write(contents.replace("Imagery and taxiway pavement are not included.",
        "Draft taxiway/apron pavement is included. Aerial imagery is not included."))

def camera(name,focus,offset,scale):
    obj=bpy.data.objects.get(name)
    if obj is None:
        camera_data=bpy.data.cameras.new(name)
        obj=bpy.data.objects.new(name,camera_data)
        bpy.data.collections["00_REFERENCE"].objects.link(obj)
    obj.location=focus+offset
    obj.rotation_euler=(focus-obj.location).to_track_quat("-Z","Y").to_euler()
    obj.data.type="ORTHO"
    obj.data.ortho_scale=scale
    obj.data.clip_start=100
    obj.data.clip_end=30000
    return obj

overview=camera("KSTL airport pavement overview",Vector((0,0,25)),Vector((3500,-5000,4000)),6500)
terminal=bpy.data.objects.get("Terminal 1 [placeholder]")
focus=Vector((terminal.location.x,terminal.location.y+300,25))
detail=camera("KSTL terminal pavement detail",focus,Vector((1000,-1400,1000)),2400)
scene.camera=overview
scene.render.filepath=str(path.with_name("KSTL_taxiways_preview.png"))
scene.render.resolution_x=1600
scene.render.resolution_y=1100
scene.render.resolution_percentage=100
assert len(taxi_collection.objects)==6
assert len(apron_collection.objects)==8
assert len(reference_collection.objects)==280
assert len(boundary_collection.objects)==1
for name,snapshot in original.items():
    obj=bpy.data.objects[name]
    assert snapshot==(obj.type,tuple(obj.location),tuple(obj.scale),obj.data.as_pointer() if obj.data else None),name
assert path.stat().st_mtime_ns==original_time,"Main file changed during work; refusing to overwrite another edit"
bpy.ops.wm.save_as_mainfile(filepath=str(path))
print("SAVED",path,"BACKUP",backup,flush=True)
bpy.ops.render.render(write_still=True)
scene.camera=detail
scene.render.filepath=str(path.with_name("KSTL_terminal_pavement_detail.png"))
bpy.ops.render.render(write_still=True)
print("COMPLETE: 6 taxiway surfaces, 8 apron surfaces, 280 reference centerlines, one boundary and centerline guides",flush=True)
