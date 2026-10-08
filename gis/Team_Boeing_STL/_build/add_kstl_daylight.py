"""Add presentation daylight to the existing main KSTL file without altering geometry.

Run in Blender background with blender/KSTL/KSTL.blend as the input.
The sun belongs to 07_LIGHTING; the procedural sky is embedded in World settings.
"""
import math
import shutil
from datetime import datetime, timezone
from pathlib import Path

import bpy
from mathutils import Vector

path = Path(bpy.data.filepath)
assert path.name == "KSTL.blend", "Open the main KSTL scene before running this script"
original_time = path.stat().st_mtime_ns
scene = bpy.context.scene
terrain = bpy.data.objects["KSTL_Terrain_10km"]
original_geometry = {
    obj.name: (len(obj.data.vertices), len(obj.data.polygons), tuple(obj.location), tuple(obj.scale))
    for obj in bpy.data.objects if obj.type == "MESH"
}
backup = path.parent / "backups" / ("KSTL_before_daylight_" + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + ".blend")
backup.parent.mkdir(exist_ok=True)
assert not backup.exists()
shutil.copy2(path, backup)

lighting = bpy.data.collections.get("07_LIGHTING")
if lighting is None:
    lighting = bpy.data.collections.new("07_LIGHTING")
    scene.collection.children.link(lighting)
sun = bpy.data.objects.get("KSTL Daylight Sun") or bpy.data.objects.get("Terrain preview sun")
if sun is None:
    data = bpy.data.lights.new("KSTL Daylight Sun", "SUN")
    sun = bpy.data.objects.new("KSTL Daylight Sun", data)
sun.name = "KSTL Daylight Sun"
sun.data.name = "KSTL Daylight Sun"
sun.data.type = "SUN"
sun.data.energy = 3.0
sun.data.color = (1.0, 0.96, 0.90)
sun.data.angle = math.radians(1.0)
sun.data.use_shadow = True
sun.hide_render = False
sun.hide_viewport = False
if sun.name not in lighting.objects:
    lighting.objects.link(sun)
for owner in list(sun.users_collection):
    if owner != lighting:
        owner.objects.unlink(sun)
sun.hide_set(False)
elevation, azimuth = math.radians(35), math.radians(135)
direction = Vector((math.cos(elevation)*math.cos(azimuth), math.cos(elevation)*math.sin(azimuth), math.sin(elevation)))
sun.rotation_euler = (-direction).to_track_quat("-Z", "Y").to_euler()
sun.location = (0, 0, 3000)
sun["purpose"] = "Presentation daylight; directional sunlight across the full terrain"
sun["sun_elevation_degrees"] = 35.0
sun["description"] = "Artistic daylight setup, not a date-specific solar simulation"

world = bpy.data.worlds.get("KSTL Daylight Sky") or bpy.data.worlds.new("KSTL Daylight Sky")
scene.world = world
world.use_nodes = True
nodes, links = world.node_tree.nodes, world.node_tree.links
nodes.clear()
sky = nodes.new("ShaderNodeTexSky")
sky.name = "KSTL procedural daylight sky"
types = {item.identifier for item in sky.bl_rna.properties["sky_type"].enum_items}
sky.sky_type = "MULTIPLE_SCATTERING" if "MULTIPLE_SCATTERING" in types else "NISHITA"
sky.sun_elevation = elevation
sky.sun_rotation = azimuth
sky.sun_disc = False  # Direct illumination comes from the separate Sun object.
sky.sun_intensity = 1.0
sky.altitude = 0.18
sky.air_density = 1.0
sky.aerosol_density = 0.8
sky.ozone_density = 1.0
sky.location = (-350, 0)
background = nodes.new("ShaderNodeBackground")
background.name = "Daylight ambient strength"
background.inputs["Strength"].default_value = 0.015
background.location = (-100, 0)
output = nodes.new("ShaderNodeOutputWorld")
output.location = (500, 0)
links.new(sky.outputs["Color"], background.inputs["Color"])
# A downward-looking overview sees below the sky horizon; keep its backdrop blue.
backdrop = nodes.new("ShaderNodeBackground")
backdrop.name = "Overview blue backdrop"
backdrop.inputs["Color"].default_value = (0.22, 0.30, 0.42, 1)
backdrop.inputs["Strength"].default_value = 0.6
backdrop.location = (-100, -160)
light_path = nodes.new("ShaderNodeLightPath")
light_path.location = (-100, 200)
mix = nodes.new("ShaderNodeMixShader")
mix.location = (250, 0)
links.new(light_path.outputs["Is Camera Ray"], mix.inputs[0])
links.new(background.outputs["Background"], mix.inputs[1])
links.new(backdrop.outputs["Background"], mix.inputs[2])
links.new(mix.outputs[0], output.inputs["Surface"])
world["description"] = "Embedded procedural sky; ambient fill with a separate Sun for direct lighting"
world["external_textures_required"] = False
lighting["description"] = "Daylight presentation lighting. Sky fill is stored in the scene World."

scene.render.engine = "CYCLES"
scene.cycles.samples = 48
scene.cycles.use_denoising = True
scene.view_settings.view_transform = "AgX"
scene.view_settings.exposure = 0.0
scene.view_settings.gamma = 1.0
scene["lighting_setup"] = "Daylight Sun + procedural sky; Material Preview uses scene lights and World"
for screen in bpy.data.screens:
    for area in screen.areas:
        if area.type == "VIEW_3D":
            space = area.spaces.active
            space.shading.type = "MATERIAL"
            space.shading.use_scene_lights = True
            space.shading.use_scene_world = True
            space.shading.use_scene_lights_render = True
            space.shading.use_scene_world_render = True
            space.overlay.show_extras = False
scene.render.image_settings.file_format = "PNG"
scene.render.filepath = str(path.with_name("KSTL_daylight_preview.png"))
scene.render.resolution_x = 1600
scene.render.resolution_y = 1100
scene.render.resolution_percentage = 100

note = bpy.data.texts.get("KSTL lighting - daylight setup") or bpy.data.texts.new("KSTL lighting - daylight setup")
note.clear()
note.write(
    "Basic daylight lighting for the main KSTL scene.\n"
    "07_LIGHTING > KSTL Daylight Sun: strength 3.0, angle 1 degree, slightly warm colour.\n"
    "World > KSTL Daylight Sky: procedural sky at 35-degree sun elevation, ambient strength 0.015.\n"
    "Camera rays use a blue backdrop; ambient lighting continues to come from the sky.\n"
    "Sun disk is disabled in the sky to avoid doubling the direct sunlight.\n"
    "Material Preview uses Scene Lights and Scene World; Solid mode uses studio lighting.\n"
    "No HDRI/image downloads are needed; all lighting lives in this .blend.\n"
    "This is presentation daylight, not a date-specific sun-position simulation.\n"
    "Terrain and all imported geometry retain their previous positions and scale.\n"
    f"Backup of the previous scene: {backup.name}\n"
)
assert original_geometry == {
    obj.name: (len(obj.data.vertices), len(obj.data.polygons), tuple(obj.location), tuple(obj.scale))
    for obj in bpy.data.objects if obj.type == "MESH"
}
assert tuple(terrain.scale) == (1,1,1)
assert path.stat().st_mtime_ns == original_time, "Main file changed during work; refusing to overwrite another edit"
bpy.ops.wm.save_as_mainfile(filepath=str(path))
print("SAVED daylight lighting to", path, "BACKUP", backup, flush=True)
bpy.ops.render.render(write_still=True)
print("PREVIEW", scene.render.filepath, flush=True)
