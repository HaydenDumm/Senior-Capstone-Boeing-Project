"""Run in Blender background with the existing KSTL.blend as the input template.

Writes blender/KSTL/KSTL_Terrain.blend and a preview; leaves the input file intact.
"""
import json
import math
from pathlib import Path

import bpy
import numpy as np
from mathutils import Vector

ROOT = Path(__file__).resolve().parent.parent
PROJECT = ROOT.parent.parent
WORKING = ROOT / "_working/terrain/KSTL"
OUTPUT = PROJECT / "blender/KSTL/KSTL_Terrain.blend"
meta = json.loads((WORKING / "KSTL_terrain_metadata.json").read_text(encoding="utf-8"))
with np.load(WORKING / "KSTL_terrain_data.npz") as data:
    heights = data["height"][::2, ::2]
rows, columns = heights.shape
assert (rows, columns) == (500, 500)
gt = meta["geotransform"]
x = gt[0] + (np.arange(columns)*2 + 0.5)*gt[1] - meta["origin_easting"]
y = gt[3] + (np.arange(rows)*2 + 0.5)*gt[5] - meta["origin_northing"]
xx, yy = np.meshgrid(x, y)
vertices = np.column_stack((xx.ravel(), yy.ravel(), heights.ravel()-meta["origin_elevation"]))
index = np.arange(rows*columns).reshape(rows, columns)
# Rows run north to south; this winding produces upward normals.
faces = np.stack((index[:-1,:-1], index[1:,:-1], index[1:,1:], index[:-1,1:]), axis=-1).reshape(-1,4)

def collection(name):
    result = bpy.data.collections.get(name)
    if result is None:
        result = bpy.data.collections.new(name)
        bpy.context.scene.collection.children.link(result)
    return result

def material(name, colour):
    result = bpy.data.materials.new(name)
    result.diffuse_color = (*colour, 1)
    result.use_nodes = True
    shader = result.node_tree.nodes.get("Principled BSDF")
    shader.inputs["Base Color"].default_value = (*colour, 1)
    shader.inputs["Roughness"].default_value = 0.95
    return result

terrain_collection = collection("01_TERRAIN")
reference_collection = collection("00_REFERENCE")
mesh = bpy.data.meshes.new("KSTL_Terrain_20m_Mesh")
mesh.from_pydata(vertices.tolist(), [], faces.tolist())
mesh.update()
terrain = bpy.data.objects.new("KSTL_Terrain_10km", mesh)
terrain_collection.objects.link(terrain)
terrain.data.materials.append(material("Terrain - basic grass", (0.24, 0.32, 0.13)))
mesh.polygons.foreach_set("use_smooth", np.ones(len(mesh.polygons), dtype=bool))
terrain["dem_spacing_metres"] = 10
terrain["mesh_spacing_metres"] = 20
terrain["source_dem"] = meta["source_files"][0]
terrain["description"] = "USGS bare-earth terrain. Simple grass material; no aerial imagery."

outline_material = material("Runway reference - yellow", (1.0, 0.72, 0.08))
for runway in meta["runways"]:
    curve = bpy.data.curves.new("Runway " + runway["name"] + " reference", "CURVE")
    curve.dimensions = "3D"
    curve.resolution_u = 1
    curve.bevel_depth = 1.5
    curve.bevel_resolution = 0
    spline = curve.splines.new("POLY")
    spline.points.add(len(runway["points"])-1)
    spline.points.foreach_set("co", np.column_stack((runway["points"], np.ones(len(runway["points"])))).ravel())
    spline.use_cyclic_u = True
    obj = bpy.data.objects.new(curve.name, curve)
    reference_collection.objects.link(obj)
    obj.data.materials.append(outline_material)
    obj["reference_only"] = True

scene = bpy.context.scene
scene.unit_settings.system = "METRIC"
scene.unit_settings.scale_length = 1.0
for key in ("crs", "origin_easting", "origin_northing", "origin_elevation", "vertical_datum"):
    scene["terrain_" + key] = meta[key]
scene["terrain_coordinates"] = "X=easting-origin_easting; Y=northing-origin_northing; Z=elevation-origin_elevation"
# BlenderGIS georeferencing properties use the same horizontal offset.
scene["SRID"] = "EPSG:32615"
scene["crs x"] = meta["origin_easting"]
scene["crs y"] = meta["origin_northing"]
scene["terrain_vertical_exaggeration"] = 1.0

origin = bpy.data.objects.new("KSTL coordinate origin", None)
origin.empty_display_type = "PLAIN_AXES"
origin.empty_display_size = 100
reference_collection.objects.link(origin)
origin.hide_render = True
origin["easting"] = meta["origin_easting"]
origin["northing"] = meta["origin_northing"]
origin["elevation"] = meta["origin_elevation"]

world = scene.world or bpy.data.worlds.new("Terrain World")
scene.world = world
world.use_nodes = True
world.node_tree.nodes.get("Background").inputs["Color"].default_value = (0.35,0.45,0.6,1)
world.node_tree.nodes.get("Background").inputs["Strength"].default_value = 0.5
sun_data = bpy.data.lights.new("Terrain preview sun", "SUN")
sun_data.energy = 3
sun_data.angle = math.radians(10)
sun = bpy.data.objects.new(sun_data.name, sun_data)
reference_collection.objects.link(sun)
sun.rotation_euler = (math.radians(40), math.radians(-25), math.radians(-35))
camera_data = bpy.data.cameras.new("Terrain overview camera")
camera = bpy.data.objects.new(camera_data.name, camera_data)
reference_collection.objects.link(camera)
camera.location = (9000,-12000,11000)
camera.rotation_euler = (Vector((0,0,0))-camera.location).to_track_quat("-Z","Y").to_euler()
camera_data.type = "ORTHO"
camera_data.ortho_scale = 14500
camera_data.clip_start = 100
camera_data.clip_end = 30000
scene.camera = camera
scene.render.engine = "CYCLES"
scene.cycles.samples = 24
scene.cycles.use_denoising = True
scene.render.resolution_x = 1400
scene.render.resolution_y = 1100
scene.render.resolution_percentage = 100
scene.render.image_settings.file_format = "PNG"
scene.render.filepath = str(OUTPUT.with_name("KSTL_Terrain_preview.png"))
scene.view_settings.view_transform = "AgX"

bpy.ops.object.select_all(action="DESELECT")
terrain.select_set(True)
bpy.context.view_layer.objects.active = terrain
for screen in bpy.data.screens:
    for area in screen.areas:
        if area.type == "VIEW_3D":
            area.spaces.active.clip_start = 100
            area.spaces.active.clip_end = 30000
            area.spaces.active.overlay.show_extras = False
            area.spaces.active.region_3d.view_distance = 14000
            area.spaces.active.region_3d.view_location = (0,0,0)
            area.spaces.active.region_3d.view_rotation = camera.rotation_euler.to_quaternion()
            area.spaces.active.shading.color_type = "MATERIAL"

note = bpy.data.texts.new("KSTL Terrain - coordinates and source")
note.write(
    "KSTL basic terrain, 10 x 10 km crop; 10 m DEM and 20 m mesh.\n"
    "One Blender unit = one metre. X east, Y north, Z up. No height exaggeration.\n"
    f"CRS: {meta['crs']}\nHorizontal origin: {meta['origin_easting']}, {meta['origin_northing']}\n"
    f"Vertical offset: {meta['origin_elevation']} metres. Add this to mesh Z to recover DEM elevation.\n"
    "Yellow outlines are FAA runway references draped onto the DEM, not final pavement.\n"
    "Terrain uses a simple grass material; imagery/buildings/taxiways are not included.\n"
    f"DEM: {meta['source_files'][0]}\nElevation range: {meta['elevation_min_metres']:.2f} to {meta['elevation_max_metres']:.2f} metres.\n"
)
assert len(mesh.vertices) == 250000
assert len(mesh.polygons) == 249001
assert min(p.normal.z for p in mesh.polygons) > 0
bpy.ops.wm.save_as_mainfile(filepath=str(OUTPUT))
bpy.ops.render.render(write_still=True)
print("OUTPUT", OUTPUT)
print("MESH", len(mesh.vertices), "vertices;", len(mesh.polygons), "quads")
