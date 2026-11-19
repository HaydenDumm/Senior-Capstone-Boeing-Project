"""Bake a hand-made hero model's procedural materials (Andrew's repeater tiler and friends) into one texture atlas.

Run inside the open asset file (Blarvis run_python: exec(open(<this file>).read())) after setting SIZE (and TILED:
{source material: (image, metres per tile)} for faces that should repeat a texture instead of using atlas
space, e.g. roofs), or with
blender --background blender/assets/<ICAO>/<slug>.blend --python bake_atlas_blender.py -- <ICAO> [--size 2048]
The model collection's meshes are copied, joined into one mesh "<slug>" with one UV map (smart UV project, islands
at their real size), and their diffuse colour baked (Cycles) into blender/assets/<ICAO>/textures/<slug>_atlas.png.
The joined mesh then carries one material, "<slug> - baked atlas" (flagged baked_atlas, which the exporter keeps as
it is). The procedural parts move to a hidden "<slug> procedural source" collection: edit those and run this again
to re-bake. Saves the file.
"""
import math
import sys
from pathlib import Path

import bmesh
import bpy
from mathutils import Vector

argv = sys.argv[sys.argv.index("--")+1:] if "--" in sys.argv else []
SIZE = globals().get("SIZE") or (int(argv[argv.index("--size")+1]) if "--size" in argv else 2048)
path = Path(bpy.data.filepath)
model = next(c for c in bpy.data.collections if "placement" in c)
slug = model.name.split(" ")[0]
source = bpy.data.collections.get(f"{slug} procedural source")
if source is None:                                # first bake: the model's procedural parts become the source
    source = bpy.data.collections.new(f"{slug} procedural source")
    bpy.context.scene.collection.children.link(source)
    for o in [o for o in model.objects if o.type == "MESH"]:
        model.objects.unlink(o)
        source.objects.link(o)
for o in [o for o in model.objects if o.get("baked_atlas")]:   # re-bake: drop the previous joined mesh
    bpy.data.objects.remove(o, do_unlink=True)
for o in [o for o in model.objects if o.type == "MESH"]:      # parts made since the first bake belong to the source;
    model.objects.unlink(o)                                     # empty leftovers (a part with no faces) go
    if len(o.data.polygons):
        source.objects.link(o)
    else:
        bpy.data.objects.remove(o, do_unlink=True)
parts = [o for o in source.objects if o.type == "MESH" and len(o.data.polygons)]   # empty parts cannot be joined
for o in parts:
    o.hide_set(False)
    o.hide_render = False

# Join copies of the parts into one mesh (keeping their materials for the bake)
copies = []
for o in parts:
    c = o.copy()
    c.data = o.data.copy()
    model.objects.link(c)
    copies.append(c)
bpy.ops.object.select_all(action="DESELECT")
for c in copies:
    c.select_set(True)
bpy.context.view_layer.objects.active = copies[0]
bpy.ops.object.join()
joined = bpy.context.view_layer.objects.active
joined.name = joined.data.name = slug
for layer in list(joined.data.uv_layers):
    joined.data.uv_layers.remove(layer)
joined.data.uv_layers.new(name="Atlas")
# Faces left out of the atlas: up-facing faces of the materials in TILED (roofs, parapet caps) get their own small
# repeating texture instead, so the atlas only holds what is unique (walls, doors, windows, bridges, units).
TILED = globals().get("TILED") or {}          # {source material name: (image name, metres per tile[, options])}
# options {"project": "plan"} (default): up-facing faces, UV = plan x, y / tile
#         {"project": "plan_all", "angle": a}: every face, plan coordinates turned by -a (curved roofs: a seamed
#             texture stays straight down the slope, the steep parts just compress along the seams)
#         {"project": "wall"}: walls, UV = (along the wall, height) / tile (curtain walls, any shape of wall)


def tiled_options(name):
    entry = TILED[name]
    return entry[2] if len(entry) > 2 else {}


def tiled_takes(name, normal):
    project = tiled_options(name).get("project", "plan")
    return {"plan": normal.z > 0.5, "plan_all": True, "wall": abs(normal.z) < 0.5}[project]

# FACADE: walls of these materials repeat one baked facade tile instead of using atlas space:
# {source material name: (tile width m, bottom z, top z, start x of a bay in world X, tile px or (px wide, px high))}
FACADE = globals().get("FACADE") or {}
slot_names = [s.material.name for s in joined.material_slots]
tiled_faces = {p.index: slot_names[p.material_index] for p in joined.data.polygons
               if slot_names[p.material_index] in TILED and tiled_takes(slot_names[p.material_index], p.normal)}
facade_faces = {p.index: slot_names[p.material_index] for p in joined.data.polygons
                if abs(p.normal.z) < 0.5 and slot_names[p.material_index] in FACADE}
tiled_faces.update({i: ("facade", n) for i, n in facade_faces.items()})
# KEEP: materials that stay their own material in the export instead of being baked (glass that should stay glossy:
# the atlas holds diffuse colour only, at one roughness); their faces take no atlas space either
KEEP = list(globals().get("KEEP") or [])
kept_faces = {p.index: slot_names[p.material_index] for p in joined.data.polygons if slot_names[p.material_index] in KEEP}
tiled_faces.update({i: ("keep", n) for i, n in kept_faces.items()})
bpy.ops.object.mode_set(mode="EDIT")
bm = bmesh.from_edit_mesh(joined.data)
bm.faces.ensure_lookup_table()
for f in bm.faces:
    f.select = f.index not in tiled_faces
bmesh.update_edit_mesh(joined.data)
bpy.ops.uv.smart_project(angle_limit=math.radians(60), island_margin=0.002, area_weight=1.0, scale_to_bounds=False)
bpy.ops.uv.align_rotation(method="AUTO")          # straighten islands (the building is skewed to the grid)
bpy.ops.uv.pack_islands(margin=0.002, rotate=True, rotate_method="AXIS_ALIGNED", shape_method="CONCAVE")
uv = bm.loops.layers.uv.active
for f in bm.faces:                                # tiled faces: collapsed to a point while baking (nothing baked)
    if f.index in tiled_faces:
        for loop in f.loops:
            loop[uv].uv = (0.0, 0.0)
bmesh.update_edit_mesh(joined.data)
bpy.ops.object.mode_set(mode="OBJECT")

# Bake the diffuse colour of every source material into the atlas
image = bpy.data.images.get(f"{slug}_atlas")
if image is None or tuple(image.size) != (SIZE, SIZE):
    if image:
        bpy.data.images.remove(image)
    image = bpy.data.images.new(f"{slug}_atlas", SIZE, SIZE)
targets = []
for slot in joined.material_slots:
    nt = slot.material.node_tree
    node = nt.nodes.new("ShaderNodeTexImage")
    node.image = image
    nt.nodes.active = node
    targets.append((nt, node))
scene = bpy.context.scene
scene.render.engine = "CYCLES"
scene.cycles.device = "CPU"
scene.cycles.samples = 4
for o in bpy.context.view_layer.objects:
    o.select_set(False)
joined.select_set(True)
bpy.context.view_layer.objects.active = joined
bpy.ops.object.bake(type="DIFFUSE", pass_filter={"COLOR"}, margin=4, use_clear=True)
for nt, node in targets:
    nt.nodes.remove(node)
out = path.parent / "textures" / f"{slug}_atlas.png"
out.parent.mkdir(exist_ok=True)
image.filepath_raw = str(out)
image.file_format = "PNG"
image.save()
image.filepath = bpy.path.relpath(str(out))

# One plain material on the joined mesh: the atlas
atlas = bpy.data.materials.get(f"{slug} - baked atlas") or bpy.data.materials.new(f"{slug} - baked atlas")
atlas.use_nodes = True
atlas["baked_atlas"] = True
nt = atlas.node_tree
nt.nodes.clear()
bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
output = nt.nodes.new("ShaderNodeOutputMaterial")
tex = nt.nodes.new("ShaderNodeTexImage")
tex.image = image
nt.links.new(tex.outputs["Color"], bsdf.inputs["Base Color"])
nt.links.new(bsdf.outputs["BSDF"], output.inputs["Surface"])
bsdf.inputs["Roughness"].default_value = 0.6
joined.data.materials.clear()
joined.data.materials.append(atlas)
# Facade tiles: a plane one bay wide facing -Y, baked with the source material, repeated along every wall
for name, (width, z0, z1, x0, px) in FACADE.items():
    me = bpy.data.meshes.new("facade bay")
    me.from_pydata([(x0, 0, z0), (x0+width, 0, z0), (x0+width, 0, z1), (x0, 0, z1)], [], [(0, 1, 2, 3)])
    me.uv_layers.new(name="UV")
    for li, uvco in zip(range(4), ((0, 0), (1, 0), (1, 1), (0, 1))):
        me.uv_layers[0].data[li].uv = uvco
    me.materials.append(bpy.data.materials[name])
    bay = bpy.data.objects.new("facade bay", me)
    bpy.context.scene.collection.objects.link(bay)
    pw, ph = px if isinstance(px, (tuple, list)) else (px, px)
    tile = bpy.data.images.get(f"{slug}_facade")
    if tile is not None and tuple(tile.size) != (pw, ph):
        bpy.data.images.remove(tile)
        tile = None
    tile = tile or bpy.data.images.new(f"{slug}_facade", pw, ph)
    nt_ = bpy.data.materials[name].node_tree
    node = nt_.nodes.new("ShaderNodeTexImage")
    node.image = tile
    nt_.nodes.active = node
    for o in bpy.context.view_layer.objects:
        o.select_set(False)
    bay.select_set(True)
    bpy.context.view_layer.objects.active = bay
    bpy.ops.object.bake(type="DIFFUSE", pass_filter={"COLOR"}, margin=0, use_clear=True)
    nt_.nodes.remove(node)
    bpy.data.objects.remove(bay, do_unlink=True)
    bpy.data.meshes.remove(me)
    tout = path.parent / "textures" / f"{slug}_facade.png"
    tile.filepath_raw = str(tout)
    tile.file_format = "PNG"
    tile.save()
    tile.filepath = bpy.path.relpath(str(tout))
    m = bpy.data.materials.get(f"{slug} - facade tiled") or bpy.data.materials.new(f"{slug} - facade tiled")
    m.use_nodes = True
    m["baked_atlas"] = True
    mt = m.node_tree
    mt.nodes.clear()
    b = mt.nodes.new("ShaderNodeBsdfPrincipled")
    o_ = mt.nodes.new("ShaderNodeOutputMaterial")
    t = mt.nodes.new("ShaderNodeTexImage")
    t.image = tile
    mt.links.new(t.outputs["Color"], b.inputs["Base Color"])
    mt.links.new(b.outputs["BSDF"], o_.inputs["Surface"])
    b.inputs["Roughness"].default_value = 0.6
    joined.data.materials.append(m)
    index = len(joined.data.materials)-1
    layer = joined.data.uv_layers["Atlas"]
    for p in joined.data.polygons:
        if tiled_faces.get(p.index) == ("facade", name):
            p.material_index = index
            along = Vector((-p.normal.y, p.normal.x)).normalized()
            for li in p.loop_indices:
                co = joined.data.vertices[joined.data.loops[li].vertex_index].co
                layer.data[li].uv = (co.xy.dot(along)/width, (co.z-z0)/(z1-z0))
# Repeating materials for the tiled faces, UVs in plan metres / tile size
for name in sorted(n for n in set(tiled_faces.values()) if not isinstance(n, tuple)):
    image_name, tile = TILED[name][:2]
    options = tiled_options(name)
    m = bpy.data.materials.get(f"{slug} - {image_name} tiled") or bpy.data.materials.new(f"{slug} - {image_name} tiled")
    m.use_nodes = True
    m["baked_atlas"] = True                       # the exporter keeps it as it is
    mt = m.node_tree
    mt.nodes.clear()
    b = mt.nodes.new("ShaderNodeBsdfPrincipled")
    o_ = mt.nodes.new("ShaderNodeOutputMaterial")
    t = mt.nodes.new("ShaderNodeTexImage")
    t.image = bpy.data.images[image_name]
    mt.links.new(t.outputs["Color"], b.inputs["Base Color"])
    mt.links.new(b.outputs["BSDF"], o_.inputs["Surface"])
    b.inputs["Roughness"].default_value = 0.8
    if m.name not in joined.data.materials:
        joined.data.materials.append(m)
    index = list(joined.data.materials).index(m)
    layer = joined.data.uv_layers["Atlas"]
    a = options.get("angle", 0.0)
    for p in joined.data.polygons:
        if tiled_faces.get(p.index) == name:
            p.material_index = index
            along = Vector((-p.normal.y, p.normal.x)).normalized() if p.normal.xy.length > 1e-6 else Vector((1, 0))
            for li in p.loop_indices:
                co = joined.data.vertices[joined.data.loops[li].vertex_index].co
                if options.get("project") == "wall":
                    layer.data[li].uv = (co.xy.dot(along)/tile, co.z/tile)
                else:
                    layer.data[li].uv = ((co.x*math.cos(a)+co.y*math.sin(a))/tile, (-co.x*math.sin(a)+co.y*math.cos(a))/tile)
for name in KEEP:                                 # kept materials: a copy flagged for the exporter to leave alone
    if name not in kept_faces.values():
        continue
    old = bpy.data.materials.get(f"{slug} - {name} (kept)")
    if old is not None:                           # refreshed from the source material every bake
        bpy.data.materials.remove(old)
    m = bpy.data.materials[name].copy()
    m.name = f"{slug} - {name} (kept)"
    m["baked_atlas"] = True
    if m.name not in joined.data.materials:
        joined.data.materials.append(m)
    index = list(joined.data.materials).index(m)
    for p in joined.data.polygons:
        if kept_faces.get(p.index) == name:
            p.material_index = index
for p in joined.data.polygons:
    if p.index not in tiled_faces:
        p.material_index = 0
joined["baked_atlas"] = True
for o in parts:
    o.hide_set(True)
    o.hide_render = True
bpy.ops.wm.save_mainfile()
tris = sum(len(p.vertices)-2 for p in joined.data.polygons)
print(f"BAKED {slug}: {len(parts)} parts -> 1 mesh, {len(joined.data.polygons)} faces, {tris} triangles, "
      f"{SIZE} px atlas {image.filepath}; {len(facade_faces)} wall faces on the facade tile, "
      f"{len(tiled_faces)-len(facade_faces)} faces on tiled roof materials")
