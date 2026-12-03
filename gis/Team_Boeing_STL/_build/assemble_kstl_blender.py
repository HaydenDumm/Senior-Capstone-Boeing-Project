"""Open the user's KSTL.blend and assemble all prepared assets in its collections.

Run: blender --background blender/KSTL/KSTL.blend --python <this script>
Backs up the original file before saving the assembled main scene.
"""
import json
import math
import re
import shutil
from datetime import datetime, timezone
from pathlib import Path

import bmesh
import bpy
import numpy as np
from mathutils import Vector
from mathutils.bvhtree import BVHTree

ROOT=Path(__file__).resolve().parent.parent
PROJECT=ROOT.parent.parent
WORK=ROOT / "_working/terrain/KSTL"
OUTPUT=PROJECT / "blender/KSTL/KSTL.blend"
SOURCE=PROJECT / "blender/KSTL/KSTL_Buildings.blend"
original_time=OUTPUT.stat().st_mtime_ns
backup_dir=OUTPUT.parent / "backups"
backup_dir.mkdir(exist_ok=True)
backup=backup_dir / ("KSTL_before_scene_"+datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")+".blend")
if backup.exists():
    raise RuntimeError("Backup filename already exists")
shutil.copy2(OUTPUT,backup)
meta=json.loads((WORK / "KSTL_terrain_metadata.json").read_text(encoding="utf-8"))
additions=json.loads((WORK / "KSTL_scene_additions.json").read_text(encoding="utf-8"))
scene=bpy.context.scene
if bpy.data.objects.get("KSTL_Terrain_10km"):
    raise RuntimeError("Main scene already contains terrain; do not duplicate existing assets")

def collection(name,parent=None):
    result=bpy.data.collections.get(name)
    if result is None:
        result=bpy.data.collections.new(name)
        (parent.children if parent else scene.collection.children).link(result)
    return result

reference=collection("00_REFERENCE")
terrain_collection=collection("01_TERRAIN")
runway_collection=collection("02_RUNWAYS")
marking_collection=collection("04_MARKINGS")
airport_collection=collection("05_AIRPORT_BUILDINGS")
surrounding_collection=collection("06_RESIDENTIAL_BUILDINGS")
surrounding_collection["description"]="Surrounding OSM buildings, including residential, commercial and unclassified footprints. Heights mostly estimated."
with bpy.data.libraries.load(str(SOURCE),link=False) as (available,loaded):
    loaded.objects=list(available.objects)
    loaded.texts=list(available.texts)
    loaded.worlds=list(available.worlds)
for obj in loaded.objects:
    target=airport_collection if obj.get("osm_id") else terrain_collection if obj.name=="KSTL_Terrain_10km" else reference
    target.objects.link(obj)
    if obj.get("reference_only"):
        obj.hide_set(True)
        obj.hide_render=True
if loaded.worlds:
    scene.world=loaded.worlds[0]
scene.unit_settings.system="METRIC"
scene.unit_settings.scale_length=1
for key in ("crs","origin_easting","origin_northing","origin_elevation","vertical_datum"):
    scene["terrain_"+key]=meta[key]
scene["SRID"]="EPSG:32615"
scene["crs x"]=meta["origin_easting"]
scene["crs y"]=meta["origin_northing"]
scene["terrain_coordinates"]="X=easting-origin_easting; Y=northing-origin_northing; Z=elevation-origin_elevation"
scene["terrain_vertical_exaggeration"]=1.0
scene["building_attribution"]=additions["source"]+"; "+additions["source_url"]
scene["osm_timestamp"]=additions.get("osm_timestamp") or "unknown"

def material(name,colour):
    result=bpy.data.materials.new(name)
    result.diffuse_color=(*colour,1)
    result.use_nodes=True
    shader=result.node_tree.nodes.get("Principled BSDF")
    shader.inputs["Base Color"].default_value=(*colour,1)
    shader.inputs["Roughness"].default_value=0.9
    return result

wall=material("Surrounding buildings - light walls",(0.57,0.52,0.44))
industrial=material("Surrounding buildings - industrial walls",(0.47,0.51,0.52))
roof_materials=[material("Surrounding roof - "+name,colour) for name,colour in (
    ("slate",(0.21,0.23,0.25)),("brown",(0.29,0.24,0.20)),
    ("grey",(0.35,0.35,0.33)),("brick",(0.36,0.24,0.19)))]
extra_airport=collection("Additional OSM airport buildings",airport_collection)
new_buildings=[]
for index,building in enumerate(additions["buildings"]):
    mesh=bpy.data.meshes.new(f"OSM footprint {building['osm_id']} part {building['part']}")
    mesh.from_pydata(building["vertices"],[],building["faces"])
    mesh.update()
    # Keep the individual buildings editable; neighborhood subcollections aid navigation.
    if building["category"]=="airport":
        target=extra_airport
    else:
        tx,ty=building["tile"]
        target=collection(f"OSM neighborhood E{tx:+d} N{ty:+d}",surrounding_collection)
    height_label="estimated" if building["height_is_placeholder"] else "OSM height"
    obj=bpy.data.objects.new(f"{building['name']} [{building['osm_id']}] [{height_label}]",mesh)
    target.objects.link(obj)
    obj.location=building["location"]
    mesh.materials.append(industrial if building["building_type"] in ("industrial","warehouse","hangar") else wall)
    mesh.materials.append(roof_materials[int(building["osm_id"].split("/")[1])%len(roof_materials)])
    for polygon in mesh.polygons[building["roof_start"]:building["roof_start"]+building["roof_count"]]:
        polygon.material_index=1
    for key in ("osm_id","part","building_type","category","height_metres","height_source","height_is_placeholder","verified","footprint_area_m2"):
        obj[key]=building[key]
    obj["source"]="_working/OSM/KSTL/KSTL_OSM_Surrounding_Buildings.gpkg"
    bm=bmesh.new()
    bm.from_mesh(mesh)
    assert all(edge.is_manifold for edge in bm.edges),obj.name
    assert bm.calc_volume(signed=True)>0,obj.name
    bm.free()
    new_buildings.append(obj)
    if (index+1)%1000==0:
        print("Built",index+1,"additional building meshes",flush=True)

# Concrete coordinates use metre-based runway UVs; all shader textures are embedded.
concrete=material("Runway - weathered concrete (procedural)",(0.36,0.35,0.32))
concrete["description"]="Procedural concrete: 5 m slab joints, broad weathering and fine roughness. No external image texture."
nodes,links=concrete.node_tree.nodes,concrete.node_tree.links
shader=nodes.get("Principled BSDF")
coordinates=nodes.new("ShaderNodeTexCoord")
weather=nodes.new("ShaderNodeTexNoise")
weather.inputs["Scale"].default_value=0.18
weather.inputs["Detail"].default_value=3
links.new(coordinates.outputs["UV"],weather.inputs["Vector"])
ramp=nodes.new("ShaderNodeValToRGB")
ramp.color_ramp.elements[0].position=0.15
ramp.color_ramp.elements[0].color=(0.25,0.245,0.225,1)
ramp.color_ramp.elements[1].position=0.85
ramp.color_ramp.elements[1].color=(0.43,0.42,0.385,1)
links.new(weather.outputs["Fac"],ramp.inputs["Fac"])
split=nodes.new("ShaderNodeSeparateXYZ")
links.new(coordinates.outputs["UV"],split.inputs["Vector"])
joints=[]
for axis in ("X","Y"):
    modulo=nodes.new("ShaderNodeMath")
    modulo.operation="FLOORED_MODULO"
    modulo.inputs[1].default_value=5
    links.new(split.outputs[axis],modulo.inputs[0])
    less=nodes.new("ShaderNodeMath")
    less.operation="LESS_THAN"
    less.inputs[1].default_value=0.025
    links.new(modulo.outputs[0],less.inputs[0])
    joints.append(less)
maximum=nodes.new("ShaderNodeMath")
maximum.operation="MAXIMUM"
for i,node in enumerate(joints):
    links.new(node.outputs[0],maximum.inputs[i])
mix=nodes.new("ShaderNodeMixRGB")
mix.blend_type="MIX"
links.new(maximum.outputs[0],mix.inputs[0])
links.new(ramp.outputs["Color"],mix.inputs[1])
mix.inputs[2].default_value=(0.10,0.10,0.095,1)
links.new(mix.outputs["Color"],shader.inputs["Base Color"])
grain=nodes.new("ShaderNodeTexNoise")
grain.inputs["Scale"].default_value=50
grain.inputs["Detail"].default_value=2
links.new(coordinates.outputs["UV"],grain.inputs["Vector"])
bump=nodes.new("ShaderNodeBump")
bump.inputs["Strength"].default_value=0.22
bump.inputs["Distance"].default_value=0.008
links.new(grain.outputs["Fac"],bump.inputs["Height"])
links.new(bump.outputs["Normal"],shader.inputs["Normal"])
paint=material("Runway - white pavement paint",(0.87,0.86,0.81))
yellow=material("Runway - yellow pavement paint",(0.80,0.59,0.04))

def surface(name,geometry,target,mat,uv=None):
    mesh=bpy.data.meshes.new(name+" mesh")
    mesh.from_pydata(geometry["vertices"],[],geometry["faces"])
    mesh.update()
    assert min(p.normal.z for p in mesh.polygons)>0
    obj=bpy.data.objects.new(name,mesh)
    target.objects.link(obj)
    mesh.materials.append(mat)
    if uv is not None:
        layer=mesh.uv_layers.new(name="Runway metres")
        loop_vertices=np.empty(len(mesh.loops),dtype=np.int32)
        mesh.loops.foreach_get("vertex_index",loop_vertices)
        layer.data.foreach_set("uv",uv[loop_vertices].astype(np.float32).ravel())
    return obj

for runway in additions["runways"]:
    xy=np.asarray(runway["vertices"])[:,:2]-runway["uv_origin"]
    uv=np.column_stack((xy@np.asarray(runway["axis"]),xy@np.asarray(runway["across"])))
    obj=surface("Runway "+runway["name"]+" pavement",runway,runway_collection,concrete,uv)
    for key,value in runway["attributes"].items():
        if value is not None:
            obj[key]=value
    obj["placement_method"]="FAA surveyed footprint intersected with terrain triangles; lift 0.10 m"
for index,marking in enumerate(additions["markings"]):
    attrs=marking["attributes"]
    obj=surface(f"{attrs['rwy_id']} {attrs['mark_type']} {index:03d}",marking,marking_collection,
                yellow if attrs["color"]=="YELLOW" else paint)
    for key,value in attrs.items():
        if value is not None:
            obj[key]=value

terrain=bpy.data.objects["KSTL_Terrain_10km"]
bvh=BVHTree.FromObject(terrain,bpy.context.evaluated_depsgraph_get())
for designation in additions["designations"]:
    attrs=designation["attributes"]
    match=re.fullmatch(r"(\d+)([LRC]?)",attrs["end_id"])
    numeral,letter=match.groups()
    direction=Vector((*designation["direction"],0))
    labels=[(letter,0),(numeral,30)] if letter else [(attrs["text"],0)]
    for label,offset in labels:
        curve=bpy.data.curves.new("Runway designation "+label,"FONT")
        curve.body=label
        curve.align_x="CENTER"
        curve.align_y="CENTER"
        curve.dimensions="2D"
        curve.resolution_u=2
        obj=bpy.data.objects.new("Runway "+attrs["end_id"]+" painted "+label,curve)
        marking_collection.objects.link(obj)
        bpy.context.view_layer.update()
        mesh=bpy.data.meshes.new_from_object(obj.evaluated_get(bpy.context.evaluated_depsgraph_get()))
        coords=np.asarray([tuple(v.co) for v in mesh.vertices])
        span=coords[:,1].max()-coords[:,1].min()
        coords[:,:2]*=18.288/span
        coords[:,0]*=0.65
        angle=math.atan2(-direction.x,direction.y)
        rotation=np.array([[math.cos(angle),-math.sin(angle)],[math.sin(angle),math.cos(angle)]])
        xy=coords[:,:2]@rotation.T+np.asarray(designation["xy"])+np.asarray(direction)[:2]*offset
        for vertex,point in zip(mesh.vertices,xy):
            hit,_,_,_=bvh.ray_cast(Vector((float(point[0]),float(point[1]),1000)),Vector((0,0,-1)))
            assert hit is not None
            vertex.co=(float(point[0]),float(point[1]),hit.z+0.145)
        old=obj.data
        name=obj.name
        bpy.data.objects.remove(obj,do_unlink=True)
        obj=bpy.data.objects.new(name,mesh)
        marking_collection.objects.link(obj)
        bpy.data.curves.remove(old)
        mesh.materials.append(paint)
        obj["method"]="FAA designation point and runway direction; approximate generic lettering"
        obj["verified"]=0
        obj["end_id"]=attrs["end_id"]

scene["additional_buildings"]=len(new_buildings)
scene["surrounding_buildings"]=additions["stats"]["surrounding_buildings"]
scene["runway_marking_polygons"]=len(additions["markings"])
note=bpy.data.texts.new("KSTL main scene - assets and sources")
note.write(
    "This is the main KSTL scene. All assets use the existing collection structure.\n"
    "01_TERRAIN: real-scale USGS terrain. 02_RUNWAYS: four terrain-fitted concrete runway surfaces.\n"
    "04_MARKINGS: 432 nominal GIS paint polygons and approximate runway designation lettering.\n"
    "05_AIRPORT_BUILDINGS: original 13 blockouts and additional OSM footprints within the airport boundary.\n"
    "06_RESIDENTIAL_BUILDINGS: surrounding OSM footprints in neighborhood subcollections, including commercial/unclassified structures.\n"
    "OSM footprints are unverified; missing height tags use type/level estimates. Individual objects retain source IDs.\n"
    "OpenStreetMap contributors (ODbL): https://www.openstreetmap.org/copyright\n"
    "Runway concrete is a procedural material with metre-based UVs, 5 m joints, noise and bump. No external texture images.\n"
    "All materials and procedural textures live inside this .blend.\n"
    "FAA paint layouts are nominal and need imagery review. No taxiway/apron pavement has been added.\n"
    f"Backup of previous main file: {backup.name}\n"
    f"Additional buildings: {len(new_buildings)}. Download timestamp: {additions.get('osm_timestamp')}.\n"
)
old_note=bpy.data.texts.get("KSTL Terrain - coordinates and source")
if old_note:
    contents=old_note.as_string()
    old_note.clear()
    old_note.write(contents.replace("Yellow outlines are FAA runway references draped onto the DEM, not final pavement.",
        "Yellow runway reference outlines are hidden; terrain-fitted concrete pavement and paint are included.").replace(
        "Terrain uses a simple grass material. Thirteen OSM building blockouts are included; imagery and taxiways are not included.",
        "Terrain uses a simple grass material. Airport and surrounding OSM blocks plus runway pavement are included. Imagery and taxiway pavement are not included."))

def camera(name,focus,offset,scale):
    data=bpy.data.cameras.new(name)
    obj=bpy.data.objects.new(name,data)
    reference.objects.link(obj)
    obj.location=focus+offset
    obj.rotation_euler=(focus-obj.location).to_track_quat("-Z","Y").to_euler()
    data.type="ORTHO"
    data.ortho_scale=scale
    data.clip_start=100
    data.clip_end=30000
    return obj

overview=camera("KSTL main overview",Vector((0,0,30)),Vector((4500,-6500,5000)),9000)
detail_ref=next(d for d in additions["designations"] if d["attributes"]["end_id"]=="12R")
direction=Vector((*detail_ref["direction"],0))
right=Vector((direction.y,-direction.x,0))
focus=Vector((*detail_ref["xy"],25))+direction*420
detail=camera("KSTL runway material detail",focus,right*600-direction*420+Vector((0,0,750)),1450)
scene.camera=overview
scene.render.engine="CYCLES"
scene.cycles.samples=32
scene.cycles.use_denoising=True
scene.render.resolution_x=1600
scene.render.resolution_y=1100
scene.render.resolution_percentage=100
scene.render.image_settings.file_format="PNG"
scene.render.filepath=str(OUTPUT.with_name("KSTL_preview.png"))
scene.view_settings.view_transform="AgX"
sun=bpy.data.objects.get("Terrain preview sun")
if sun:
    sun.rotation_euler=(math.radians(50),math.radians(-25),math.radians(-35))
bpy.ops.object.select_all(action="DESELECT")
terrain.select_set(True)
bpy.context.view_layer.objects.active=terrain
for screen in bpy.data.screens:
    for area in screen.areas:
        if area.type=="VIEW_3D":
            area.spaces.active.clip_start=100
            area.spaces.active.clip_end=30000
            area.spaces.active.overlay.show_extras=False
            area.spaces.active.region_3d.view_location=(0,0,30)
            area.spaces.active.region_3d.view_distance=9500
            area.spaces.active.region_3d.view_rotation=overview.rotation_euler.to_quaternion()
            area.spaces.active.shading.color_type="MATERIAL"
assert len(airport_collection.all_objects)==13+additions["stats"]["airport_buildings"]
assert len(surrounding_collection.all_objects)==additions["stats"]["surrounding_buildings"]
assert len(runway_collection.objects)==4
assert all(obj.scale==Vector((1,1,1)) for obj in new_buildings)
if OUTPUT.stat().st_mtime_ns!=original_time:
    raise RuntimeError("Main file changed during assembly; refusing to overwrite another edit")
bpy.ops.wm.save_as_mainfile(filepath=str(OUTPUT))
print("SAVED MAIN",OUTPUT,"BACKUP",backup,flush=True)
bpy.ops.render.render(write_still=True)
scene.camera=detail
scene.render.filepath=str(OUTPUT.with_name("KSTL_runway_detail.png"))
bpy.ops.render.render(write_still=True)
print("COMPLETE",json.dumps(additions["stats"]),flush=True)
