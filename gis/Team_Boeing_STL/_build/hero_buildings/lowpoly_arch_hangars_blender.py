"""Low-poly remodel of arched (fabric) hangars on Andrew's repeater-tiler texture system, baked to one atlas each.

Run inside the asset file (Blarvis run_python: exec(open(<this file>).read())) or with
blender --background blender/assets/<ICAO>/<slug>.blend --python lowpoly_arch_hangars_blender.py
Boeing's feedback was that our models had far too many polygons and weak textures. For each collection with a
"placement" (one hangar each) the detailed model gives the measurements only:
  arch     the highest point in ARCH_STEPS strips across the span (the axis across which the height changes), made
           symmetric; the shell is that profile run along the hangar with the end walls as one face each (50 tris)
  door     where the detailed model's hangar door is (which end, how wide, how tall)
The shell is built with its length along its own X (and turned into place), so one material serves every hangar.
The material is Andrew's system (blender/textures/boeing/repeater_tiler_material.blend): a base texture tiled by
position (CC0 Poly Haven polystyrene: weathered white PVC) with decals stamped by his decal group: welded panel
seams every PANEL metres (decals/membrane_seam.png) and rib covers every bay across the arch (decals/fabric_rib.png),
the hangar door (box-profile steel sheeting, CC0 Poly Haven box_profile_metal_sheet, under decals/hangar_door.png's
frame) and his personnel door (single_door_full.png) on the door end, rain streaks and grime toward the foot, and a
concrete kerb (CC0 Concrete034). His group reads world
position; here a copy reads object coordinates, so the stamps follow each hangar's own axes. The material is baked
(Cycles, diffuse colour) into textures/<slug>_<n>_atlas.png and the shell exported with that atlas. The detailed
meshes move to a hidden "<slug> high detail (bake source)" collection. Backs the .blend up first and saves it.
"""
import math
import shutil
from datetime import datetime, timezone
from pathlib import Path

import bmesh
import bpy
import numpy as np

ARCH_STEPS = 10           # strips across the span (5 a side)
BAY = 5.5                 # target rib spacing along the hangar, metres
PANEL = 1.4               # membrane panel width between welded seams, metres
MEMBRANE_TINT = (0.96, 0.94, 0.88, 1.0)   # aged white PVC, slightly warm (NAIP: the roofs read bright, neutral white)
RIB_TINT = (0.80, 0.82, 0.84, 1.0)        # galvanised steel rib covers
DOOR_TINT = (0.80, 0.85, 0.92, 1.0)       # blue-grey painted door sheeting
ATLAS = 2048             # per hangar: the door sheeting and panel seams need the pixels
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
source = bpy.data.collections.get(f"{slug} high detail (bake source)")
if source is None:
    source = bpy.data.collections.new(f"{slug} high detail (bake source)")
    bpy.context.scene.collection.children.link(source)
scene = bpy.context.scene
scene.render.engine = "CYCLES"
scene.cycles.device = "CPU"
scene.cycles.samples = 4

# ---- Andrew's decal group, and a copy reading object coordinates instead of world position
if "NodeGroup" not in bpy.data.node_groups:
    with bpy.data.libraries.load(str(TEX / "boeing/repeater_tiler_material.blend"), link=False) as (src, dst):
        dst.node_groups = ["NodeGroup"]
DECAL_OBJECT = bpy.data.node_groups.get("NodeGroup (object space)")
if DECAL_OBJECT is None:
    DECAL_OBJECT = bpy.data.node_groups["NodeGroup"].copy()
    DECAL_OBJECT.name = "NodeGroup (object space)"
    geo = next(n for n in DECAL_OBJECT.nodes if n.bl_idname == "ShaderNodeNewGeometry")
    tc = DECAL_OBJECT.nodes.new("ShaderNodeTexCoord")
    for link in list(geo.outputs["Position"].links):
        DECAL_OBJECT.links.new(tc.outputs["Object"], link.to_socket)
    DECAL_OBJECT.nodes.remove(geo)


def andrew_image(name):
    """An image packed in Andrew's repeater-tiler file (his door and window decals)."""
    if name not in bpy.data.images:
        with bpy.data.libraries.load(str(TEX / "boeing/repeater_tiler_material.blend"), link=False) as (src, dst):
            dst.images = [name]
    return bpy.data.images[name]


def image(path_, colour=True):
    if path_ is None:
        return None
    im = bpy.data.images.load(str(path_), check_existing=True)
    if not colour:
        im.colorspace_settings.name = "Non-Color"
    return im


def hangar_material(name, r0, r1, door_end, door_y0, door_y1, door_h):
    """Andrew-style material in the shell's own frame (X along the hangar, Y across the span, Z up)."""
    m = bpy.data.materials.get(name) or bpy.data.materials.new(name)
    m.use_nodes = True
    nt = m.node_tree
    nt.nodes.clear()
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
    nt.links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])
    bsdf.inputs["Roughness"].default_value = 0.75
    tc = nt.nodes.new("ShaderNodeTexCoord")
    sep_n = nt.nodes.new("ShaderNodeSeparateXYZ")
    nt.links.new(tc.outputs["Normal"], sep_n.inputs[0])
    sep_p = nt.nodes.new("ShaderNodeSeparateXYZ")
    nt.links.new(tc.outputs["Object"], sep_p.inputs[0])

    def math_(op, a, b):
        n = nt.nodes.new("ShaderNodeMath")
        n.operation = op
        for sock, v in zip(n.inputs, (a, b)):
            nt.links.new(v, sock) if not isinstance(v, (int, float)) else setattr(sock, "default_value", v)
        return n.outputs[0]

    def tiled_(path_, size):                    # Andrew's base layer: an image tiled by position, box projected
        mp = nt.nodes.new("ShaderNodeMapping")
        mp.vector_type = "TEXTURE"
        mp.inputs["Scale"].default_value = (size, size, size)
        nt.links.new(tc.outputs["Object"], mp.inputs["Vector"])
        tx = nt.nodes.new("ShaderNodeTexImage")
        tx.image = image(path_)
        tx.projection, tx.projection_blend = "BOX", 0.2
        nt.links.new(mp.outputs["Vector"], tx.inputs["Vector"])
        return tx

    def decal_(path_, location, size, spacing):  # Andrew's decal group (object-space copy)
        g = nt.nodes.new("ShaderNodeGroup")
        g.node_tree = DECAL_OBJECT
        g.inputs[0].default_value, g.inputs[1].default_value, g.inputs[2].default_value = location, size, spacing
        tx = nt.nodes.new("ShaderNodeTexImage")
        tx.image = image(path_)
        tx.projection, tx.extension = "BOX", "CLIP"
        nt.links.new(g.outputs["Vector"], tx.inputs["Vector"])
        return tx

    def wall_of(sep):
        return math_("LESS_THAN", math_("ABSOLUTE", sep.outputs["Z"], 0), 0.5)

    def over(base, colour, factor):
        mx = nt.nodes.new("ShaderNodeMix")
        mx.data_type, mx.blend_type = "RGBA", "MIX"
        nt.links.new(factor, mx.inputs["Factor"])
        nt.links.new(base, mx.inputs[6])
        nt.links.new(colour, mx.inputs[7])
        return mx.outputs[2]

    # membrane: weathered white PVC (CC0 Poly Haven polystyrene) tiled every 3 m
    membrane = tiled_(TEX / "polyhaven/polystyrene/polystyrene_diff_1k.jpg", 3.0)
    ivory = nt.nodes.new("ShaderNodeMix")         # NAIP shows the roofs bright and neutral; aged PVC reads a touch warm
    ivory.data_type, ivory.blend_type = "RGBA", "MULTIPLY"
    ivory.inputs["Factor"].default_value = 1.0
    nt.links.new(membrane.outputs["Color"], ivory.inputs[6])
    ivory.inputs[7].default_value = MEMBRANE_TINT
    colour = ivory.outputs[2]
    not_end = math_("LESS_THAN", math_("ABSOLUTE", sep_n.outputs["X"], 0), 0.5)
    # welded panel seams every PANEL along the hangar, parallel to the ribs (off the end walls)
    panels = max(1, round((r1-r0)/PANEL))
    seam = decal_(TEX / "decals/membrane_seam.png", (r0-0.25, -500.0, -500.0), (0.5, 1000.0, 1000.0),
                  ((r1-r0)/panels/0.5, 1.0, 1.0))
    colour = over(colour, seam.outputs["Color"], math_("MULTIPLY", seam.outputs["Alpha"], not_end))
    # rib covers: one every bay along X, the full height and span (off the end walls)
    bays = max(2, round((r1-r0)/BAY))
    bay = (r1-r0)/bays
    rib = decal_(TEX / "decals/fabric_rib.png", (r0-0.35, -500.0, -500.0), (0.7, 1000.0, 1000.0), (bay/0.7, 1.0, 1.0))
    steel = nt.nodes.new("ShaderNodeMix")         # galvanised steel rib covers, a little darker and cooler
    steel.data_type, steel.blend_type = "RGBA", "MULTIPLY"
    steel.inputs["Factor"].default_value = 1.0
    nt.links.new(rib.outputs["Color"], steel.inputs[6])
    steel.inputs[7].default_value = RIB_TINT
    colour = over(colour, steel.outputs[2], math_("MULTIPLY", rib.outputs["Alpha"], not_end))
    # weathering: rain streaks down the walls (noise stretched vertically) and grime rising from the foot
    streaks = nt.nodes.new("ShaderNodeTexNoise")
    streaks.inputs["Scale"].default_value = 1.0
    streaks.inputs["Detail"].default_value = 4.0
    stretch = nt.nodes.new("ShaderNodeMapping")
    stretch.inputs["Scale"].default_value = (1.6, 1.6, 0.12)
    nt.links.new(tc.outputs["Object"], stretch.inputs["Vector"])
    nt.links.new(stretch.outputs["Vector"], streaks.inputs["Vector"])
    streak = math_("MULTIPLY", math_("MAXIMUM", math_("SUBTRACT", streaks.outputs["Fac"], 0.50), 0.0), 2.2)
    foot = math_("MAXIMUM", math_("SUBTRACT", 1.0, math_("DIVIDE", sep_p.outputs["Z"], 2.2)), 0.0)
    grime = math_("MINIMUM", math_("ADD", math_("MULTIPLY", foot, 0.45), math_("MULTIPLY", streak, wall_of(sep_n))), 0.5)
    dirt = nt.nodes.new("ShaderNodeMix")
    dirt.data_type, dirt.blend_type = "RGBA", "MULTIPLY"
    nt.links.new(grime, dirt.inputs["Factor"])
    nt.links.new(colour, dirt.inputs[6])
    dirt.inputs[7].default_value = (0.62, 0.60, 0.55, 1.0)
    colour = dirt.outputs[2]
    # concrete kerb along the foot of the walls
    kerb = tiled_(TEX / "ambientcg/Concrete034/Concrete034_2K-JPG_Color.jpg", 3.0)
    low = math_("LESS_THAN", sep_p.outputs["Z"], 0.45)
    colour = over(colour, kerb.outputs["Color"], math_("MULTIPLY", low, wall_of(sep_n)))
    # the hangar door on the door end: box-profile steel sheeting (CC0 Poly Haven box_profile_metal_sheet, its red
    # paint taken to light grey) wherever the door decal lies, its frame (track, rails, leaf seams) drawn over it
    at_door = math_("GREATER_THAN", math_("MULTIPLY", sep_n.outputs["X"], door_end), 0.5)
    door = decal_(TEX / "decals/hangar_door.png", (-500.0, door_y0, 0.0), (1000.0, door_y1-door_y0, door_h),
                  (1.0, 1000.0, 1000.0))
    sheet = tiled_(TEX / "polyhaven/box_profile_metal_sheet/box_profile_metal_sheet_diff_1k.jpg", 2.0)
    grey = nt.nodes.new("ShaderNodeRGBToBW")
    nt.links.new(sheet.outputs["Color"], grey.inputs["Color"])
    lift = nt.nodes.new("ShaderNodeMapRange")
    lift.inputs["From Min"].default_value, lift.inputs["From Max"].default_value = 0.036, 0.054   # its measured range
    lift.inputs["To Min"].default_value, lift.inputs["To Max"].default_value = 0.45, 0.92
    nt.links.new(grey.outputs["Val"], lift.inputs["Value"])
    in_door = math_("MULTIPLY", math_("GREATER_THAN", door.outputs["Alpha"], 0.05), at_door)
    sheet_rgb = nt.nodes.new("ShaderNodeCombineColor")
    for socket in ("Red", "Green", "Blue"):
        nt.links.new(lift.outputs["Result"], sheet_rgb.inputs[socket])
    door_paint = nt.nodes.new("ShaderNodeMix")    # the door leaves: cool blue-grey painted steel
    door_paint.data_type, door_paint.blend_type = "RGBA", "MULTIPLY"
    door_paint.inputs["Factor"].default_value = 1.0
    nt.links.new(sheet_rgb.outputs["Color"], door_paint.inputs[6])
    door_paint.inputs[7].default_value = DOOR_TINT
    colour = over(colour, door_paint.outputs[2], in_door)
    colour = over(colour, door.outputs["Color"], math_("MULTIPLY", door.outputs["Alpha"], at_door))
    single = decal_(None, (-500.0, door_y1+1.2, 0.0), (1000.0, 1.0, 2.2), (1.0, 1000.0, 1000.0))
    single.image = andrew_image("single_door_full.png")
    colour = over(colour, single.outputs["Color"], math_("MULTIPLY", single.outputs["Alpha"], at_door))
    nt.links.new(colour, bsdf.inputs["Base Color"])
    return m


report = []
for n, model in enumerate(sorted((c for c in bpy.data.collections if "placement" in c and not c.library),
                                 key=lambda c: c["osm_id"])):
    key = model["osm_id"]
    for o in [o for o in model.objects if o.type == "MESH" and not o.get("lowpoly")]:
        model.objects.unlink(o)
        source.objects.link(o)
        o["hangar"] = key
    details = [o for o in source.objects if o.get("hangar") == key]
    for o in [o for o in model.objects if o.get("lowpoly")]:
        bpy.data.objects.remove(o, do_unlink=True)
    bpy.context.view_layer.update()
    co = np.array([tuple(o.matrix_world @ v.co) for o in details for v in o.data.vertices])
    before = sum(len(p.vertices)-2 for o in details for p in o.data.polygons)
    body = co[co[:, 2] > 0.3]

    def strip_tops(axis):
        lo, hi = float(np.percentile(body[:, axis], 0.3)), float(np.percentile(body[:, axis], 99.7))
        edges = np.linspace(lo, hi, ARCH_STEPS+1)
        tops = np.array([body[(body[:, axis] >= a) & (body[:, axis] <= b), 2].max()
                         if ((body[:, axis] >= a) & (body[:, axis] <= b)).any() else np.nan for a, b in zip(edges, edges[1:])])
        ok = ~np.isnan(tops)
        return lo, hi, edges, np.interp(np.arange(len(tops)), np.flatnonzero(ok), tops[ok])

    spans = {axis: strip_tops(axis) for axis in (0, 1)}
    span_axis = max((0, 1), key=lambda a: np.ptp(spans[a][3]))
    run_axis = 1-span_axis
    s0, s1, edges, tops = spans[span_axis]
    centre, half = (s0+s1)/2, (s1-s0)/2
    tops = (tops+tops[::-1])/2
    r0, r1 = float(np.percentile(body[:, run_axis], 0.2)), float(np.percentile(body[:, run_axis], 99.8))
    near = np.abs(body[:, span_axis]-centre) > half-0.4
    eave = float(np.max(body[near][:, 2])) if near.any() else float(tops[0])
    foot = recorded_base(key)                    # walls reach the lowest ground under the hangar
    profile = [(-half, foot), (-half, min(eave, tops[0]))]
    profile += [(float((a+b)/2-centre), float(t)) for a, b, t in zip(edges, edges[1:], tops)]
    profile += [(half, min(eave, tops[-1])), (half, foot)]
    # the shell's own frame: X along the run, Y across the span (centred), Z up; turned into place by the object
    turn = 0.0 if run_axis == 0 else math.pi/2

    def to_own(x, y):
        """Model-frame (x, y) to the shell's frame."""
        return (x, y-centre) if run_axis == 0 else (y, -(x-centre))

    # door: the detailed model's hangar-door faces
    door_pts = []
    for o in details:
        names = [m.name for m in o.data.materials]
        if "Hero - hangar door" in names:
            mi = names.index("Hero - hangar door")
            door_pts += [tuple(o.matrix_world @ o.data.vertices[v].co) for p in o.data.polygons if p.material_index == mi
                         for v in p.vertices]
    if door_pts:
        d = np.array(door_pts)
        own = np.array([to_own(x, y) for x, y, _ in d])
        door_end = 1.0 if own[:, 0].mean() > (r0+r1)/2 else -1.0
        dy0, dy1, dh = float(own[:, 1].min()), float(own[:, 1].max()), float(d[:, 2].max())
    else:
        door_end, dy0, dy1, dh = 1.0, -half*0.6, half*0.6, min(eave, 6.0)
    bm = bmesh.new()
    ring0 = [bm.verts.new((r0, s, z)) for s, z in profile]
    ring1 = [bm.verts.new((r1, s, z)) for s, z in profile]
    for i in range(len(profile)-1):
        bm.faces.new((ring0[i], ring0[i+1], ring1[i+1], ring1[i]))
    bm.faces.new(ring0[::-1])
    bm.faces.new(ring1)
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    me = bpy.data.meshes.new(f"{model.name} low poly")
    bm.to_mesh(me)
    bm.free()
    low = bpy.data.objects.new(f"{model.name} low poly", me)
    low.rotation_euler = (0.0, 0.0, turn)
    if run_axis == 1:     # local (X, Y) = (y, -(x-centre)) -> world x = centre - Y, y = X
        low.location = (centre, 0.0, 0.0)
    else:
        low.location = (0.0, centre, 0.0)
    low["lowpoly"] = "Arched shell on Andrew's tiler (fabric, rib and door decals), baked (lowpoly_arch_hangars_blender.py)"
    model.objects.link(low)
    procedural = hangar_material(f"{slug} {n} - Andrew tiler", r0, r1, door_end, dy0, dy1, dh)
    me.materials.append(procedural)
    # UVs and the bake of the procedural material into the atlas
    for o in bpy.context.view_layer.objects:
        if o is not None:
            o.select_set(False)
    bpy.context.view_layer.objects.active = low
    low.select_set(True)
    bpy.ops.object.mode_set(mode="EDIT")
    bpy.ops.mesh.select_all(action="SELECT")
    bpy.ops.uv.smart_project(angle_limit=math.radians(50), island_margin=0.01, scale_to_bounds=False)
    bpy.ops.uv.pack_islands(margin=0.01, rotate=True, rotate_method="AXIS_ALIGNED", shape_method="CONCAVE")
    bpy.ops.object.mode_set(mode="OBJECT")
    name = f"{slug}_{n}_atlas"
    atlas_img = bpy.data.images.get(name)
    if atlas_img is None or tuple(atlas_img.size) != (ATLAS, ATLAS):
        if atlas_img:
            bpy.data.images.remove(atlas_img)
        atlas_img = bpy.data.images.new(name, ATLAS, ATLAS)
    target = procedural.node_tree.nodes.new("ShaderNodeTexImage")
    target.image = atlas_img
    procedural.node_tree.nodes.active = target
    bpy.ops.object.bake(type="DIFFUSE", pass_filter={"COLOR"}, margin=8, use_clear=True)
    procedural.node_tree.nodes.remove(target)
    out_path = path.parent / "textures" / f"{name}.png"
    out_path.parent.mkdir(exist_ok=True)
    atlas_img.filepath_raw = str(out_path)
    atlas_img.file_format = "PNG"
    atlas_img.save()
    atlas_img.filepath = bpy.path.relpath(str(out_path))
    atlas = bpy.data.materials.get(f"{slug} {n} - baked atlas") or bpy.data.materials.new(f"{slug} {n} - baked atlas")
    atlas.use_nodes = True
    atlas["baked_atlas"] = True
    nt = atlas.node_tree
    nt.nodes.clear()
    bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    tex = nt.nodes.new("ShaderNodeTexImage")
    tex.image = atlas_img
    nt.links.new(tex.outputs["Color"], bsdf.inputs["Base Color"])
    nt.links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])
    bsdf.inputs["Roughness"].default_value = 0.75
    me.materials.clear()
    me.materials.append(atlas)
    for o in details:
        o.hide_set(True)
        o.hide_render = True
    after = sum(len(p.vertices)-2 for p in me.polygons)
    report.append(f"{key}: {before} -> {after} triangles, span {2*half:.1f} m, length {r1-r0:.1f} m, eave "
                  f"{profile[1][1]:.1f} m, crown {max(tops):.1f} m, {max(2, round((r1-r0)/BAY))} bays, door {dy1-dy0:.1f} x {dh:.1f} m at "
                  f"{'+' if door_end > 0 else '-'} end")
source.hide_render = True
bpy.ops.wm.save_mainfile()
print("LOWPOLY", slug, f"(backup {backup.name})")
for line in report:
    print("  ", line)
