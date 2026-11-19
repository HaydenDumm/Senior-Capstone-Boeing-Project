"""Low-poly remodel of the KSTL fire station (OSM way/384130591) on Andrew's repeater-tiler system, baked to one atlas.

Run inside blender/assets/KSTL/KSTL_fire_station.blend (Blarvis run_python: exec(open(<this file>).read())) or with
blender --background <that file> --python <this file>.
The detailed procedural model gives the measurements (and stays hidden as "<slug> high detail (bake source)"):
  blocks   one per roof level of its black roof membrane (the apparatus hall about 6.5 m, the office wing 3.8 m),
           walls to the top of its metal coping, a 0.3 m parapet, the roof inside it
  doors    the sectional apparatus doors (both long sides: drive-through bays), from its door faces
  canopy   the entrance canopy on two posts at the east end; the radio mast beside it
The material is Andrew's system: CC0 Bricks085 tiled by position; his decal group (a copy reading object
coordinates) stamping the apparatus doors in their red frames (decals/sectional_door.png), the office windows (his
warehouse_commercial_window.png) and the entrance (his double doors_full.png); the charcoal roof membrane (the
terminal's roof035 charcoal), light metal coping, the roof marking (decals/roof_30.png). Baked (Cycles, diffuse
colour) to textures/<slug>_atlas.png. Backs the .blend up first and saves it.
"""
import math
import shutil
from datetime import datetime, timezone
from pathlib import Path

import bmesh
import bpy
import numpy as np
from mathutils import Vector

ATLAS = 2048
PARAPET_T = 0.3
P = Path(r"C:\Dev\Capstone\Senior-Capstone-Boeing-Project")
TEX = P / "blender/textures"


def recorded_base(osm_id):
    """The ground depth prepare_hero_footprints.py measured for this building (lowest terrain under it less 0.3 m,
    relative to its floor), so walls reach the ground everywhere; -0.3 m if it has no record."""
    import json as _json
    rec = _json.loads((P / "gis/Team_Boeing_STL/_working/terrain/KSTL/KSTL_hero_footprints.json").read_text(encoding="utf-8"))
    return min(-0.3, float(rec.get(osm_id, {}).get("base", -0.3)))
path = Path(bpy.data.filepath)
backup = path.parent / "backups" / f"{path.stem}_before_lowpoly_{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}.blend"
backup.parent.mkdir(exist_ok=True)
shutil.copy2(path, backup)
slug = path.stem
model = next(c for c in bpy.data.collections if "placement" in c and not c.library)
BASE = recorded_base(model["osm_id"])
source = bpy.data.collections.get(f"{slug} high detail (bake source)")
if source is None:
    source = bpy.data.collections.new(f"{slug} high detail (bake source)")
    bpy.context.scene.collection.children.link(source)
for o in [o for o in model.objects if o.type == "MESH" and not o.get("lowpoly")]:
    model.objects.unlink(o)
    source.objects.link(o)
for o in [o for o in model.objects if o.get("lowpoly")]:
    bpy.data.objects.remove(o, do_unlink=True)
bpy.context.view_layer.update()
detail = next(o for o in source.objects if o.type == "MESH")
dme = detail.data
names = [m.name for m in dme.materials]


def verts_of(material, keep=lambda p: True):
    mi = names.index(material)
    return np.array([tuple(detail.matrix_world @ dme.vertices[v].co) for p in dme.polygons
                     if p.material_index == mi and keep(p) for v in p.vertices])


# ---- measurements
blocks = []
roof_faces = [p for p in dme.polygons if p.material_index == names.index("Hero - black roof membrane") and p.normal.z > 0.9]
for z in sorted({round(p.center.z, 1) for p in roof_faces}, reverse=True):
    co = np.array([tuple(dme.vertices[v].co) for p in roof_faces if round(p.center.z, 1) == z for v in p.vertices])
    x0, x1, y0, y1 = co[:, 0].min(), co[:, 0].max(), co[:, 1].min(), co[:, 1].max()
    coping = verts_of("Hero - metal coping")
    # coping strips are long single faces: their corners sit on the block's corners
    inside = coping[(coping[:, 0] > x0-0.2) & (coping[:, 0] < x1+0.2) & (coping[:, 2] > z) & (coping[:, 2] < z+1.5)]
    top = float(inside[:, 2].max()) if len(inside) else z+0.6
    blocks.append({"x0": x0, "x1": x1, "y0": y0, "y1": y1, "roof": z, "top": top})
doors_v = verts_of("Hero - sectional door", lambda p: abs(p.normal.y) > 0.5)
door_mi = names.index("Hero - sectional door")
extents = sorted({(round(min(dme.vertices[v].co.x for v in p.vertices), 2), round(max(dme.vertices[v].co.x for v in p.vertices), 2))
                  for p in dme.polygons if p.material_index == door_mi and abs(p.normal.y) > 0.5})
spans = []                                                  # each door: the merged x extent of its faces
for a, b in extents:
    if b-a < 0.5:
        continue
    if spans and a <= spans[-1][1]+0.2:
        spans[-1] = (spans[-1][0], max(spans[-1][1], b))
    else:
        spans.append((a, b))
door_h = float(doors_v[:, 2].max())
door_w = float(np.mean([b-a for a, b in spans]))
pitch = float(np.mean(np.diff([a for a, _ in spans]))) if len(spans) > 1 else 100.0
steel = verts_of("Hero - dark steel", lambda p: p.center.x > blocks[-1]["x1"]+1.0)
mast = verts_of("Hero - antenna steel")
hall = max(blocks, key=lambda b: b["roof"])
split = min(b["x1"] for b in blocks)                        # where the office wing starts

# ---- geometry
bm = bmesh.new()


def quad(points):
    bm.faces.new([bm.verts.new(p) for p in points])


def block(b, skip_x=None):
    ring = [(b["x0"], b["y0"]), (b["x1"], b["y0"]), (b["x1"], b["y1"]), (b["x0"], b["y1"])]
    t = PARAPET_T
    inner = [(b["x0"]+t, b["y0"]+t), (b["x1"]-t, b["y0"]+t), (b["x1"]-t, b["y1"]-t), (b["x0"]+t, b["y1"]-t)]
    for i in range(4):
        j = (i+1) % 4
        (ax, ay), (bx, by) = ring[i], ring[j]
        if skip_x is not None and abs(ax-skip_x) < 0.05 and abs(bx-skip_x) < 0.05:
            continue                                       # against the taller hall: hidden
        quad([(ax, ay, BASE), (bx, by, BASE), (bx, by, b["top"]), (ax, ay, b["top"])])
        (cx, cy), (dx, dy) = inner[i], inner[j]
        quad([(ax, ay, b["top"]), (bx, by, b["top"]), (dx, dy, b["top"]), (cx, cy, b["top"])])
        quad([(cx, cy, b["top"]), (dx, dy, b["top"]), (dx, dy, b["roof"]), (cx, cy, b["roof"])])
    quad([(x, y, b["roof"]) for x, y in inner])


for b in blocks:
    block(b, skip_x=split if b is not hall else None)
if len(steel):                                             # entrance canopy and its posts
    cy0, cy1 = float(steel[:, 1].min()), float(steel[:, 1].max())
    cx1, cz = float(steel[:, 0].max()), float(steel[:, 2].max())
    cx0 = max(b["x1"] for b in blocks)
    slab = [(cx0, cy0-0.2), (cx1+0.2, cy0-0.2), (cx1+0.2, cy1+0.2), (cx0, cy1+0.2)]
    quad([(x, y, cz+0.25) for x, y in slab])
    quad([(x, y, cz) for x, y in reversed(slab)])
    for (ax, ay), (bx, by) in zip(slab, slab[1:]+slab[:1]):
        quad([(ax, ay, cz), (bx, by, cz), (bx, by, cz+0.25), (ax, ay, cz+0.25)])
    for py in (cy0, cy1):
        r = 0.12
        sq = [(cx1-r, py-r), (cx1+r, py-r), (cx1+r, py+r), (cx1-r, py+r)]
        for (ax, ay), (bx, by) in zip(sq, sq[1:]+sq[:1]):
            quad([(ax, ay, BASE), (bx, by, BASE), (bx, by, cz), (ax, ay, cz)])
if len(mast):                                              # radio mast: a slim square post
    mx, my, mz = float(mast[:, 0].mean()), float(mast[:, 1].mean()), float(mast[:, 2].max())
    r = 0.15
    sq = [(mx-r, my-r), (mx+r, my-r), (mx+r, my+r), (mx-r, my+r)]
    for (ax, ay), (bx, by) in zip(sq, sq[1:]+sq[:1]):
        quad([(ax, ay, BASE), (bx, by, BASE), (bx, by, mz), (ax, ay, mz)])
bmesh.ops.remove_doubles(bm, verts=bm.verts, dist=0.01)
bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
for f in bm.faces:                                         # roofs and caps face up; recalc can flip open parts
    if abs(f.normal.z) > 0.5 and f.normal.z < 0 and f.calc_center_median().z > 0.5 and \
            not any(abs(f.calc_center_median().z-(cz if len(steel) else -9)) < 0.01 for _ in [0]):
        f.normal_flip()
me = bpy.data.meshes.new(f"{model.name} low poly")
bm.to_mesh(me)
bm.free()
low = bpy.data.objects.new(f"{model.name} low poly", me)
low["lowpoly"] = "Two brick blocks, canopy and mast on Andrew's tiler, baked (remodel/kstl_fire_station.py)"
model.objects.link(low)

# ---- material: Andrew's system in the model's own frame
if "NodeGroup" not in bpy.data.node_groups:
    with bpy.data.libraries.load(str(TEX / "boeing/repeater_tiler_material.blend"), link=False) as (src, dst):
        dst.node_groups = ["NodeGroup"]
DECAL_OBJECT = bpy.data.node_groups.get("NodeGroup (object space)")
if DECAL_OBJECT is None:
    DECAL_OBJECT = bpy.data.node_groups["NodeGroup"].copy()
    DECAL_OBJECT.name = "NodeGroup (object space)"
    geo = next(n for n in DECAL_OBJECT.nodes if n.bl_idname == "ShaderNodeNewGeometry")
    tcg = DECAL_OBJECT.nodes.new("ShaderNodeTexCoord")
    for link in list(geo.outputs["Position"].links):
        DECAL_OBJECT.links.new(tcg.outputs["Object"], link.to_socket)
    DECAL_OBJECT.nodes.remove(geo)


def andrew_image(name):
    if name not in bpy.data.images:
        with bpy.data.libraries.load(str(TEX / "boeing/repeater_tiler_material.blend"), link=False) as (src, dst):
            dst.images = [name]
    return bpy.data.images[name]


m = bpy.data.materials.get(f"{slug} - Andrew tiler") or bpy.data.materials.new(f"{slug} - Andrew tiler")
m.use_nodes = True
nt = m.node_tree
nt.nodes.clear()
out = nt.nodes.new("ShaderNodeOutputMaterial")
bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
nt.links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])
bsdf.inputs["Roughness"].default_value = 0.8
tc = nt.nodes.new("ShaderNodeTexCoord")
sep_n = nt.nodes.new("ShaderNodeSeparateXYZ")
nt.links.new(tc.outputs["Normal"], sep_n.inputs[0])
sep_p = nt.nodes.new("ShaderNodeSeparateXYZ")
nt.links.new(tc.outputs["Object"], sep_p.inputs[0])
NX, NY, NZ = sep_n.outputs["X"], sep_n.outputs["Y"], sep_n.outputs["Z"]
PX, PY, PZ = sep_p.outputs["X"], sep_p.outputs["Y"], sep_p.outputs["Z"]


def math_(op, a, b=0.0):
    n = nt.nodes.new("ShaderNodeMath")
    n.operation = op
    for sock, v in zip(n.inputs, (a, b)):
        nt.links.new(v, sock) if not isinstance(v, (int, float)) else setattr(sock, "default_value", v)
    return n.outputs[0]


def all_(*masks):
    out_ = masks[0]
    for m_ in masks[1:]:
        out_ = math_("MULTIPLY", out_, m_)
    return out_


def tiled_(image, size):
    mp = nt.nodes.new("ShaderNodeMapping")
    mp.vector_type = "TEXTURE"
    mp.inputs["Scale"].default_value = (size, size, size)
    nt.links.new(tc.outputs["Object"], mp.inputs["Vector"])
    tx = nt.nodes.new("ShaderNodeTexImage")
    tx.image = image
    tx.projection, tx.projection_blend = "BOX", 0.2
    nt.links.new(mp.outputs["Vector"], tx.inputs["Vector"])
    return tx


def decal_(image, location, size, spacing):
    g = nt.nodes.new("ShaderNodeGroup")
    g.node_tree = DECAL_OBJECT
    g.inputs[0].default_value, g.inputs[1].default_value, g.inputs[2].default_value = location, size, spacing
    tx = nt.nodes.new("ShaderNodeTexImage")
    tx.image = image
    tx.projection, tx.extension = "BOX", "CLIP"
    nt.links.new(g.outputs["Vector"], tx.inputs["Vector"])
    return tx


def over(base, colour, factor):
    mx = nt.nodes.new("ShaderNodeMix")
    mx.data_type = "RGBA"
    nt.links.new(factor, mx.inputs["Factor"])
    nt.links.new(base, mx.inputs[6])
    if isinstance(colour, tuple):
        mx.inputs[7].default_value = colour
    else:
        nt.links.new(colour, mx.inputs[7])
    return mx.outputs[2]


load = lambda p: bpy.data.images.load(str(p), check_existing=True)
wall = math_("LESS_THAN", math_("ABSOLUTE", NZ), 0.5)
up = math_("GREATER_THAN", NZ, 0.5)
side_y = math_("GREATER_THAN", math_("ABSOLUTE", NY), 0.5)
east = math_("GREATER_THAN", NX, 0.5)
in_hall = math_("LESS_THAN", PX, split+0.1)       # the hall's east wall (at the split) belongs to the hall
in_office = math_("GREATER_THAN", PX, split+0.4)
outside = math_("GREATER_THAN", PX, max(b["x1"] for b in blocks)+0.05)
colour = tiled_(load(TEX / "ambientcg/Bricks085/Bricks085_2K-JPG_Color.jpg"), 2.0).outputs["Color"]
# roofs: the terminal's charcoal membrane; coping caps and the band under them light metal
roof_img = tiled_(load(P / "blender/textures/derived/roof035_charcoal.png"), 8.0)
colour = over(colour, roof_img.outputs["Color"], up)
coping_top = math_("ADD", math_("MULTIPLY", in_hall, hall["top"]),
                   math_("MULTIPLY", math_("SUBTRACT", 1.0, in_hall), min(b["top"] for b in blocks)))
near_top = math_("GREATER_THAN", PZ, math_("SUBTRACT", coping_top, 0.28))
colour = over(colour, (0.70, 0.71, 0.72, 1.0), near_top)
# apparatus doors in their red frames, both long sides of the hall
frame = door_w*0.06/0.88                                       # the decal's frame margin each side
dw = door_w+2*frame
first = spans[0][0]-frame
doors = decal_(load(TEX / "decals/sectional_door.png"), (first, -500.0, -0.3), (dw, 1000.0, door_h+0.3+door_h*0.08),
               (pitch/dw, 1.0, 1000.0))
last = math_("LESS_THAN", PX, spans[-1][1]+frame+0.05)
colour = over(colour, doors.outputs["Color"], all_(doors.outputs["Alpha"], side_y, wall, in_hall, last))
# office windows on the wing's walls (his commercial window), every 3.2 m, sills at 0.9 m
win_img = andrew_image("warehouse_commercial_window.png")
windows = decal_(win_img, (split+1.0, -500.0, 0.9), (1.8, 1.8, 1.4), (3.2/1.8, 3.2/1.8, 1000.0))
colour = over(colour, windows.outputs["Color"], all_(windows.outputs["Alpha"], wall, in_office,
                                                     math_("LESS_THAN", PZ, min(b["roof"] for b in blocks)-0.3)))
# entrance: his double doors on the east end under the canopy
if len(steel):
    entrance = decal_(andrew_image("double doors_full.png"), (-500.0, (cy0+cy1)/2-1.4, -0.3), (1000.0, 2.8, 2.7),
                      (1.0, 1000.0, 1000.0))
    colour = over(colour, entrance.outputs["Color"], all_(entrance.outputs["Alpha"], east, wall))
# (the procedural model painted "30" on the hall roof; no reference shows it, so the remodel leaves it off)
# canopy and mast: grey painted steel
colour = over(colour, (0.42, 0.43, 0.45, 1.0), outside)
nt.links.new(colour, bsdf.inputs["Base Color"])
me.materials.append(m)

# ---- UVs and the bake
for o in bpy.context.view_layer.objects:
    if o is not None:
        o.select_set(False)
bpy.context.view_layer.objects.active = low
low.select_set(True)
bpy.ops.object.mode_set(mode="EDIT")
bpy.ops.mesh.select_all(action="SELECT")
bpy.ops.uv.smart_project(angle_limit=math.radians(50), island_margin=0.006, scale_to_bounds=False)
bpy.ops.uv.pack_islands(margin=0.006, rotate=True, rotate_method="AXIS_ALIGNED", shape_method="CONCAVE")
bpy.ops.object.mode_set(mode="OBJECT")
scene = bpy.context.scene
scene.render.engine = "CYCLES"
scene.cycles.device = "CPU"
scene.cycles.samples = 4
name = f"{slug}_atlas"
img = bpy.data.images.get(name)
if img is None or tuple(img.size) != (ATLAS, ATLAS):
    if img:
        bpy.data.images.remove(img)
    img = bpy.data.images.new(name, ATLAS, ATLAS)
target = nt.nodes.new("ShaderNodeTexImage")
target.image = img
nt.nodes.active = target
bpy.ops.object.bake(type="DIFFUSE", pass_filter={"COLOR"}, margin=8, use_clear=True)
nt.nodes.remove(target)
out_path = path.parent / "textures" / f"{name}.png"
out_path.parent.mkdir(exist_ok=True)
img.filepath_raw = str(out_path)
img.file_format = "PNG"
img.save()
img.filepath = bpy.path.relpath(str(out_path))
atlas = bpy.data.materials.get(f"{slug} - baked atlas") or bpy.data.materials.new(f"{slug} - baked atlas")
atlas.use_nodes = True
atlas["baked_atlas"] = True
at = atlas.node_tree
at.nodes.clear()
b_ = at.nodes.new("ShaderNodeBsdfPrincipled")
o_ = at.nodes.new("ShaderNodeOutputMaterial")
t_ = at.nodes.new("ShaderNodeTexImage")
t_.image = img
at.links.new(t_.outputs["Color"], b_.inputs["Base Color"])
at.links.new(b_.outputs["BSDF"], o_.inputs["Surface"])
b_.inputs["Roughness"].default_value = 0.8
me.materials.clear()
me.materials.append(atlas)
detail.hide_set(True)
detail.hide_render = True
source.hide_render = True
bpy.ops.wm.save_mainfile()
before = sum(len(p.vertices)-2 for p in dme.polygons)
after = sum(len(p.vertices)-2 for p in me.polygons)
print(f"FIRE STATION {before} -> {after} triangles; blocks {[(round(b['roof'], 1), round(b['top'], 2)) for b in blocks]}, "
      f"{len(spans)} apparatus doors {door_w:.1f} x {door_h:.1f} m every {pitch:.2f} m, backup {backup.name}")
