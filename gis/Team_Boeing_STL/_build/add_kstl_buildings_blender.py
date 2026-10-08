"""Run in Blender background, opening KSTL_Terrain.blend as input.

Saves KSTL_Buildings.blend with footprint blockouts and an airport preview.
"""
import json
import math
from pathlib import Path

import bmesh
import bpy
import numpy as np
from mathutils import Vector
from mathutils.geometry import tessellate_polygon

ROOT = Path(__file__).resolve().parent.parent
PROJECT = ROOT.parent.parent
WORKING = ROOT / "_working/terrain/KSTL"
OUTPUT = PROJECT / "blender/KSTL/KSTL_Buildings.blend"
data = json.loads((WORKING / "KSTL_buildings.json").read_text(encoding="utf-8"))
scene = bpy.context.scene
assert scene["terrain_crs"] == data["crs"]
assert scene["terrain_vertical_exaggeration"] == 1.0
collection = bpy.data.collections.get("05_AIRPORT_BUILDINGS")
if collection is None:
    collection = bpy.data.collections.new("05_AIRPORT_BUILDINGS")
    scene.collection.children.link(collection)
if len(collection.objects):
    raise RuntimeError("Building collection is already populated; use terrain-only input")

def material(name, colour):
    result = bpy.data.materials.new(name)
    result.diffuse_color = (*colour,1)
    result.use_nodes = True
    shader = result.node_tree.nodes.get("Principled BSDF")
    shader.inputs["Base Color"].default_value = (*colour,1)
    shader.inputs["Roughness"].default_value = 0.85
    return result

terminal_wall = material("Buildings - terminal walls", (0.63,0.57,0.46))
hangar_wall = material("Buildings - hangar walls", (0.48,0.58,0.64))
roof = material("Buildings - placeholder roof", (0.32,0.36,0.39))
foundation = material("Buildings - foundation", (0.4,0.38,0.34))
created = []
for building in data["buildings"]:
    xy = np.asarray(building["footprint_xy"], dtype=float)
    # Consistent counterclockwise winding for walls and triangulation.
    signed_area = 0.5*np.sum(xy[:,0]*np.roll(xy[:,1],-1)-np.roll(xy[:,0],-1)*xy[:,1])
    if signed_area < 0:
        xy = xy[::-1]
    centre = np.asarray(building["centroid_xy"])
    local = xy-centre
    count = len(local)
    vectors = [Vector((float(x),float(y),0)) for x,y in local]
    lookup = {(v.x,v.y):i for i,v in enumerate(vectors)}
    # Blender 5.2 returns indices; older versions return the input vectors.
    triangles = [tuple(v if isinstance(v,int) else lookup[(v.x,v.y)] for v in triangle)
                 for triangle in tessellate_polygon([vectors])]
    triangle_area = 0.0
    for a,b,c in triangles:
        ab, ac = local[b]-local[a], local[c]-local[a]
        triangle_area += abs(ab[0]*ac[1]-ab[1]*ac[0])/2
    assert abs(triangle_area-building["footprint_area_m2"])/building["footprint_area_m2"] < 0.00001
    bottom = building["foundation_bottom_z"]-building["floor_z"]
    height = building["height_metres"]
    vertices = [(float(x),float(y),z) for z in (bottom,0,height) for x,y in local]
    faces = []
    materials = []
    for level, slot in ((0,2),(1,0)):
        for i in range(count):
            j = (i+1)%count
            faces.append((level*count+i,level*count+j,(level+1)*count+j,(level+1)*count+i))
            materials.append(slot)
    for triangle in triangles:
        faces.append(tuple(2*count+i for i in triangle))
        materials.append(1)
        faces.append(tuple(reversed(triangle)))
        materials.append(2)
    mesh = bpy.data.meshes.new(building["name"]+" footprint mesh")
    mesh.from_pydata(vertices, [], faces)
    mesh.update()
    for polygon, slot in zip(mesh.polygons, materials):
        polygon.material_index = slot
    bm = bmesh.new()
    bm.from_mesh(mesh)
    bmesh.ops.recalc_face_normals(bm, faces=list(bm.faces))
    assert all(edge.is_manifold for edge in bm.edges), building["name"]
    assert bm.calc_volume(signed=True) > 0, building["name"]
    bm.to_mesh(mesh)
    bm.free()
    obj = bpy.data.objects.new(building["name"]+" [placeholder]", mesh)
    collection.objects.link(obj)
    obj.location = (*centre,building["floor_z"])
    mesh.materials.append(hangar_wall if building["kind"] == "hangar" else terminal_wall)
    mesh.materials.append(roof)
    mesh.materials.append(foundation)
    for key in ("osm_id","source_fid","verified","height_metres","height_is_placeholder","footprint_area_m2","ground_min_metres","ground_max_metres"):
        obj[key] = building[key]
    obj["source"] = data["source"]
    obj["placement_method"] = "OSM footprint; DEM sampled floor; foundation extends below terrain"
    created.append(obj)

assert len(created) == 13
scene["building_source"] = data["source"]
scene["building_attribution"] = data["attribution"]
scene["building_heights"] = "Placeholders: terminals/concourses 15 m; hangars 12 m"
collection["verified"] = False
collection["description"] = "OSM footprint blockouts; positions need imagery review; heights are placeholders."
note = bpy.data.texts.get("KSTL Terrain - coordinates and source")
if note:
    original = note.as_string()
    note.clear()
    note.write(original.replace("Terrain uses a simple grass material; imagery/buildings/taxiways are not included.",
        "Terrain uses a simple grass material. Thirteen OSM building blockouts are included; imagery and taxiways are not included."))
note = bpy.data.texts.new("KSTL Buildings - source and placeholder heights")
note.write(
    "13 OSM airport footprints: 6 hangars and 7 terminal/concourse shapes.\n"
    "Heights are placeholders: 12 m hangars, 15 m terminals/concourses. No surveyed height tags available.\n"
    "Object origins are footprint centroids at the sampled floor elevation. Geometry retains footprint rotation.\n"
    "Floors sit 0.2 m above the highest sampled ground; foundations extend 0.5 m below the lowest sample.\n"
    "Footprints are unverified and incomplete; check aerial imagery before detailing.\n"
    "OpenStreetMap contributors (ODbL). https://www.openstreetmap.org/copyright\n"
    "Terrain retains real elevation scale. Materials are embedded; no image textures.\n"
)

reference = bpy.data.collections.get("00_REFERENCE")
camera_data = bpy.data.cameras.new("Airport buildings overview")
camera = bpy.data.objects.new(camera_data.name,camera_data)
reference.objects.link(camera)
focus = Vector((float(np.mean([o.location.x for o in created])),float(np.mean([o.location.y for o in created])),25))
camera.location = focus+Vector((2200,-3200,2100))
camera.rotation_euler = (focus-camera.location).to_track_quat("-Z","Y").to_euler()
camera_data.type = "ORTHO"
camera_data.ortho_scale = 4200
camera_data.clip_start = 100
camera_data.clip_end = 30000
scene.camera = camera
sun = bpy.data.objects.get("Terrain preview sun")
if sun:
    sun.rotation_euler = (math.radians(60),math.radians(-20),math.radians(-40))
scene.cycles.samples = 32
scene.render.resolution_x = 1500
scene.render.resolution_y = 1100
scene.render.filepath = str(OUTPUT.with_name("KSTL_Buildings_preview.png"))
bpy.ops.object.select_all(action="DESELECT")
for obj in created:
    obj.select_set(True)
bpy.context.view_layer.objects.active = created[0]
for screen in bpy.data.screens:
    for area in screen.areas:
        if area.type == "VIEW_3D":
            area.spaces.active.region_3d.view_location = focus
            area.spaces.active.region_3d.view_distance = 3500
            area.spaces.active.region_3d.view_rotation = camera.rotation_euler.to_quaternion()
            area.spaces.active.clip_start = 100
            area.spaces.active.clip_end = 30000
            area.spaces.active.overlay.show_extras = False
            area.spaces.active.shading.color_type = "MATERIAL"
bpy.ops.wm.save_as_mainfile(filepath=str(OUTPUT))
bpy.ops.render.render(write_still=True)
print("OUTPUT",OUTPUT)
print("VERIFIED",len(created),"closed building meshes; roof areas match footprints; terrain scale 1.0")
