"""Replace a hero model's detailed geometry with a low-poly shell and bake the detail into one texture atlas.

Run: blender --background blender/assets/<ICAO>/<slug>.blend --python lowpoly_bake_blender.py -- <ICAO> <recipe>
Boeing's feedback was that our hero models had far too many polygons and weak textures; their own demo models are
12-160 faces with one 512 px texture. This keeps the silhouette, moves windows, joints, railings and trim into a
1024 px atlas baked from the detailed model (Cycles, selected-to-active, diffuse colour), and keeps the detailed
objects in a hidden "<slug> high detail (bake source)" collection outside the exported model collection.
Recipes (one per model) say which detailed parts become which low-poly pieces. Backs the .blend up first.
"""
import math
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path

import bmesh
import bpy
from mathutils import Vector

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from airfield import parse_args  # noqa: E402

args, field = parse_args(__doc__, lambda p: p.add_argument("recipe"))
path = Path(bpy.data.filepath)
backup = path.parent / "backups" / f"{path.stem}_before_lowpoly_{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}.blend"
backup.parent.mkdir(exist_ok=True)
shutil.copy2(path, backup)
model = next(c for c in bpy.data.collections if "placement" in c)
slug = model.name.split(" ")[0]


def bounds(names):
    pts = [o.matrix_world @ v.co for n in names for o in [bpy.data.objects[n]] for v in o.data.vertices]
    return (Vector((min(p.x for p in pts), min(p.y for p in pts), min(p.z for p in pts))),
            Vector((max(p.x for p in pts), max(p.y for p in pts), max(p.z for p in pts))))


def ring(obj_name, z=None, top=True):
    """The outline of an n-sided prism part at its top (or bottom), as world XY points in order around Z."""
    o = bpy.data.objects[obj_name]
    pts = [o.matrix_world @ v.co for v in o.data.vertices]
    level = max(p.z for p in pts) if top else min(p.z for p in pts)
    rim = [p for p in pts if abs(p.z-level) < 1e-3]
    c = sum(rim, Vector())/len(rim)
    rim.sort(key=lambda p: math.atan2(p.y-c.y, p.x-c.x))
    unique = []
    for p in rim:
        if not unique or (p.xy-unique[-1].xy).length > 1e-3:
            unique.append(p)
    return [(p.x, p.y) for p in unique]


class Builder:
    def __init__(self):
        self.bm = bmesh.new()
        self.mats = []

    def mat(self, name):
        m = bpy.data.materials[name]
        if m not in self.mats:
            self.mats.append(m)
        return self.mats.index(m)

    def face(self, pts, material):
        f = self.bm.faces.new([self.bm.verts.new(p) for p in pts])
        f.material_index = self.mat(material)
        return f

    def prism(self, xy, z0, z1, material, top=True, bottom=False, sides=True, xy_top=None):
        xy_top = xy_top or xy
        n = len(xy)
        if sides:
            for i in range(n):
                j = (i+1) % n
                self.face([(*xy[i], z0), (*xy[j], z0), (*xy_top[j], z1), (*xy_top[i], z1)], material)
        if top:
            self.face([(*p, z1) for p in xy_top], material)
        if bottom:
            self.face([(*p, z0) for p in reversed(xy)], material)

    def box(self, lo, hi, material, bottom=False):
        xy = [(lo.x, lo.y), (hi.x, lo.y), (hi.x, hi.y), (lo.x, hi.y)]
        self.prism(xy, lo.z, hi.z, material, bottom=bottom)


def ksus_tower():
    b = Builder()
    lo, hi = bounds(["shaft_metal_panels"])
    b.box(lo, hi, "KSUS tower - metal panel")                                   # shaft: windows, joints baked
    slo, shi = bounds(["shaft_roof_slab"])
    b.box(slo, shi, "KSUS tower - precast", bottom=True)                        # roof slab with its overhang
    rlo, rhi = bounds(["shaft_roof_railing"])                                   # railing: one band, baked bars
    band = [(rlo.x, rlo.y), (rhi.x, rlo.y), (rhi.x, rhi.y), (rlo.x, rhi.y)]
    b.prism(band, rlo.z, rhi.z, "KSUS tower - antenna", top=False)
    for part, material, top, bottom in (("cab_neck", "KSUS tower - dark reveal", False, False),
                                        ("cab_collar", "KSUS tower - precast", False, True),
                                        ("cab_glass", "KSUS tower - cab glass", False, False),
                                        ("cab_roof", "KSUS tower - roof black", True, True),
                                        ("cab_roof_plinth", "KSUS tower - frame", True, False)):
        plo, phi = bounds([part])
        b.prism(ring(part, top=False), plo.z, phi.z, material, top=top, bottom=bottom, xy_top=ring(part, top=True))
    # Antennas: one thin upright quad per mast, from each mast's own bounds
    o = bpy.data.objects["cab_antennas"]
    me = o.data
    bm = bmesh.new(); bm.from_mesh(me); bm.transform(o.matrix_world)
    islands, seen = [], set()
    for v in bm.verts:
        if v.index in seen: continue
        stack, island = [v], []
        while stack:
            w = stack.pop()
            if w.index in seen: continue
            seen.add(w.index); island.append(w.co.copy())
            stack.extend(e.other_vert(w) for e in w.link_edges)
        islands.append(island)
    bm.free()
    for island in islands:
        x = sum(p.x for p in island)/len(island); y = sum(p.y for p in island)/len(island)
        z0, z1 = min(p.z for p in island), max(p.z for p in island)
        r = max(0.04, max(max(abs(p.x-x), abs(p.y-y)) for p in island))
        b.face([(x-r, y, z0), (x+r, y, z0), (x+r, y, z1), (x-r, y, z1)], "KSUS tower - antenna")
    # Compound: wall boxes up to the cap's top (piers and cap baked onto them), gate as one quad
    wall = bpy.data.objects["compound_wall"]
    cap_top = bounds(["compound_wall_cap"])[1].z
    bm = bmesh.new(); bm.from_mesh(wall.data); bm.transform(wall.matrix_world)
    for v in bm.verts:
        if v.co.z > 1.0: v.co.z = cap_top
    for f in bm.faces:
        if f.normal.z < -0.5: continue
        nf = b.face([v.co.copy() for v in f.verts], "KSUS tower - dark brick")
    bm.free()
    glo, ghi = bounds(["compound_gate"])
    gy = (glo.y+ghi.y)/2
    b.face([(glo.x, gy, glo.z), (ghi.x, gy, glo.z), (ghi.x, gy, ghi.z), (glo.x, gy, ghi.z)], "KSUS tower - frame")
    # Yard: equipment as boxes per piece, pads as their tops
    for name, material, as_box in (("yard_equipment", "KSUS tower - equipment", True), ("yard_pads", "KSUS tower - wall cap", False)):
        o = bpy.data.objects[name]
        bm = bmesh.new(); bm.from_mesh(o.data); bm.transform(o.matrix_world)
        seen = set()
        for v in bm.verts:
            if v.index in seen: continue
            stack, island = [v], []
            while stack:
                w = stack.pop()
                if w.index in seen: continue
                seen.add(w.index); island.append(w.co.copy())
                stack.extend(e.other_vert(w) for e in w.link_edges)
            lo = Vector((min(p.x for p in island), min(p.y for p in island), min(p.z for p in island)))
            hi = Vector((max(p.x for p in island), max(p.y for p in island), max(p.z for p in island)))
            if as_box:
                b.box(lo, hi, material)
            else:
                b.face([(lo.x, lo.y, hi.z), (hi.x, lo.y, hi.z), (hi.x, hi.y, hi.z), (lo.x, hi.y, hi.z)], material)
        bm.free()
    return b


RECIPES = {"ksus_tower": ksus_tower}
details = [o for o in model.all_objects if o.type == "MESH"]
before = sum(len(p.vertices)-2 for o in details for p in o.data.polygons)
builder = RECIPES[args.recipe]()
low_me = bpy.data.meshes.new(f"{slug} low poly")
bmesh.ops.remove_doubles(builder.bm, verts=builder.bm.verts, dist=1e-4)
builder.bm.to_mesh(low_me)
builder.bm.free()
low = bpy.data.objects.new(f"{slug} low poly", low_me)
model.objects.link(low)

# Detailed parts move to a hidden bake-source collection outside the exported model
source = bpy.data.collections.new(f"{slug} high detail (bake source)")
bpy.context.scene.collection.children.link(source)
for o in details:
    for c in list(o.users_collection):
        c.objects.unlink(o)
    source.objects.link(o)

# UV atlas and bake: diffuse colour of the detailed model onto the low-poly shell
bpy.context.view_layer.objects.active = low
for o in bpy.context.view_layer.objects:
    o.select_set(False)
low.select_set(True)
bpy.ops.object.mode_set(mode="EDIT")
bpy.ops.mesh.select_all(action="SELECT")
bpy.ops.uv.smart_project(angle_limit=math.radians(66), island_margin=0.01, scale_to_bounds=True)
bpy.ops.object.mode_set(mode="OBJECT")
image = bpy.data.images.new(f"{slug}_atlas", 512, 512)    # Boeing: one 512 px texture
atlas = bpy.data.materials.new(f"{slug} - baked atlas")
atlas.use_nodes = True
tex = atlas.node_tree.nodes.new("ShaderNodeTexImage")
tex.image = image
bsdf = atlas.node_tree.nodes["Principled BSDF"]
atlas.node_tree.links.new(tex.outputs["Color"], bsdf.inputs["Base Color"])
bsdf.inputs["Roughness"].default_value = 0.6
# Bake into the atlas image through a temporary single-material setup on the low mesh
low_me.materials.clear()
low_me.materials.append(atlas)
atlas.node_tree.nodes.active = tex
metallic = {}
for m in {s.material for o in details for s in o.material_slots if s.material}:
    p = m.node_tree.nodes.get("Principled BSDF") if m.node_tree else None
    if p:   # metals have no diffuse colour; bake them as their base colour
        metallic[m.name] = p.inputs["Metallic"].default_value
        p.inputs["Metallic"].default_value = 0.0
scene = bpy.context.scene
scene.render.engine = "CYCLES"
scene.cycles.device = "CPU"
scene.cycles.samples = 16
for o in details:
    o.hide_render = False
    o.select_set(True)
low.select_set(True)
bpy.context.view_layer.objects.active = low
bpy.ops.object.bake(type="DIFFUSE", pass_filter={"COLOR"}, use_selected_to_active=True, cage_extrusion=0.3,
                    max_ray_distance=0.6, margin=4)
for name, value in metallic.items():
    bpy.data.materials[name].node_tree.nodes["Principled BSDF"].inputs["Metallic"].default_value = value
out_dir = path.parent / "textures"
out_dir.mkdir(exist_ok=True)
image.filepath_raw = str(out_dir / f"{slug}_atlas.png")
image.file_format = "PNG"
image.save()
image.filepath = bpy.path.relpath(str(out_dir / f"{slug}_atlas.png"))
for o in details:
    o.hide_set(True)
    o.hide_render = True
source.hide_render = True
low["lowpoly"] = "Detail baked from the hidden bake-source collection into the atlas (lowpoly_bake_blender.py)"
after = sum(len(p.vertices)-2 for p in low_me.polygons)
bpy.ops.wm.save_mainfile()
print(f"LOWPOLY {slug}: {before} -> {after} triangles ({len(low_me.polygons)} faces), atlas {image.filepath}, backup {backup.name}")
