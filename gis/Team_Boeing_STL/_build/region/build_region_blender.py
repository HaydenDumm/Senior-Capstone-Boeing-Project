"""Build an airfield's 15 NM outer ring as its own Blender file: terrain with the blended ground, and buildings.

Run: blender --background --factory-startup --python build_region_blender.py -- <ICAO>
Needs prepare_region_terrain.py, prepare_region_ground.py and prepare_region_buildings.py.
Writes blender/<ICAO>/<ICAO>_region.blend (replacing it), one collection "<ICAO> region (15 NM)":
  - "<ICAO>_Terrain_15NM_ring": the ring mesh (shares its inner edge with the 10 km terrain), with
    "Ground - region land cover", the 10 km scene's blended material (ground_shader.py) on the ring's 10 m weights
    (packed into the file);
  - "<ICAO> region buildings": one merged low-poly mesh per 8 km tile, each face coloured ("rgb") by its building.
link_region_blender.py links this collection into blender/<ICAO>/<ICAO>.blend, so the main scene stays small.
"""
import json
import sys
from pathlib import Path

import bpy
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "terrain"))
from airfield import PROJECT, ROOT, parse_args  # noqa: E402

args, field = parse_args(__doc__)
folder = ROOT / "_working/region" / field.icao
target = PROJECT / "blender" / field.icao / f"{field.icao}_region.blend"
bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.ops.wm.save_as_mainfile(filepath=str(target))   # saved first, so texture paths can be relative to it
from ground_shader import ground_material  # noqa: E402  (needs bpy.data.filepath set for relative textures)

scene = bpy.context.scene
root = bpy.data.collections.new(f"{field.icao} region (15 NM)")
scene.collection.children.link(root)
region = json.loads((folder / f"{field.icao}_region.json").read_text(encoding="utf-8"))
root["description"] = (f"15 NM gaming-area circle round {field.icao} (St_Louis/Gaming_Area_15NM.gpkg) beyond the 10 km "
                       "scene: USGS terrain, ESA WorldCover/NLCD/OSM ground, OSM buildings. build_region_blender.py")

# ---- Terrain
with np.load(folder / f"{field.icao}_region_mesh.npz") as data:
    vertices, triangles = data["vertices"], data["triangles"]
mesh = bpy.data.meshes.new(f"{field.icao}_Terrain_15NM_ring mesh")
mesh.vertices.add(len(vertices))
mesh.vertices.foreach_set("co", vertices.ravel())
mesh.loops.add(triangles.size)
mesh.loops.foreach_set("vertex_index", triangles.ravel())
mesh.polygons.add(len(triangles))
mesh.polygons.foreach_set("loop_start", np.arange(0, triangles.size, 3, dtype=np.int32))
mesh.update()
mesh.validate()
mesh.shade_smooth()
extent = json.loads((folder / f"{field.icao}_region_weights.json").read_text(encoding="utf-8"))
mesh.materials.append(ground_material(
    "Ground - region land cover", folder, f"{field.icao}_region_weights", extent,
    "Land cover: ESA WorldCover 2021 v200 (CC BY 4.0), USGS NLCD 2021, OSM roads and water (ODbL); "
    "the 10 km scene's classes inside its square. Weights from prepare_region_ground.py."))
terrain = bpy.data.objects.new(f"{field.icao}_Terrain_15NM_ring", mesh)
root.objects.link(terrain)
terrain["source"] = "USGS 1/3 arc-second DEM (public domain), prepare_region_terrain.py: 50/100/200 m triangles"

# ---- Buildings
walls = bpy.data.materials.new("Region buildings - painted by building")
walls.use_nodes = True
nodes, links = walls.node_tree.nodes, walls.node_tree.links
attr = nodes.new("ShaderNodeAttribute")
attr.attribute_name = "rgb"
links.new(attr.outputs["Color"], nodes["Principled BSDF"].inputs["Base Color"])
nodes["Principled BSDF"].inputs["Roughness"].default_value = 0.85
walls.diffuse_color = (0.6, 0.6, 0.58, 1)
buildings = bpy.data.collections.new(f"{field.icao} region buildings")
root.children.link(buildings)
count = 0
for path in sorted((folder / "buildings").glob(f"{field.icao}_buildings_r*_c*.npz")):
    with np.load(path) as data:
        v, t, rgb = data["vertices"], data["triangles"], data["face_rgb"].astype(np.float32)
    m = bpy.data.meshes.new(path.stem)
    m.vertices.add(len(v))
    m.vertices.foreach_set("co", v.ravel())
    m.loops.add(t.size)
    m.loops.foreach_set("vertex_index", t.ravel())
    m.polygons.add(len(t))
    m.polygons.foreach_set("loop_start", np.arange(0, t.size, 3, dtype=np.int32))
    m.update()
    colour = m.color_attributes.new("rgb", "FLOAT_COLOR", "FACE")
    colour.data.foreach_set("color", np.column_stack((rgb**2.2, np.ones(len(rgb), np.float32))).ravel())
    m.materials.append(walls)
    obj = bpy.data.objects.new(path.stem.replace("_buildings_", " buildings "), m)
    obj.cycles.use_camera_cull = True   # renders skip tiles outside the camera view (Simplify > Culling)
    buildings.objects.link(obj)
    count += len(t)
buildings["description"] = "OSM buildings (ODbL, unverified) as flat-roofed boxes; heights from tags or placeholders."
bpy.ops.wm.save_as_mainfile(filepath=str(target), relative_remap=True, compress=True)
print("SAVED", target, "| terrain", len(triangles), "triangles | buildings", count, "triangles in",
      len(buildings.objects), "tiles", flush=True)
