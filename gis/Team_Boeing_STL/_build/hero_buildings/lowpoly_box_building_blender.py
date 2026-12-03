"""Low-poly remodel of box buildings (metal-clad terminals and hangars, gable or flat roof) on Andrew's repeater-tiler
system, baked to one atlas each.

Run inside the asset file (Blarvis run_python: exec(open(<this file>).read())) or with
blender --background blender/assets/<ICAO>/<slug>.blend --python lowpoly_box_building_blender.py
Boeing's feedback was that our models had far too many polygons and weak textures. For each collection with a
"placement" in the file, the detailed procedural model gives the measurements (and stays hidden in
"<slug> high detail (bake source)"):
  walls    the extent of its wall material(s); eave and ridge from its roof material(s), the ridge along whichever axis
           the roof's top runs (a flat roof when they differ by under 0.15 m)
  openings every window (glass), door, hangar door, sign and lettering patch: the faces of those materials grouped
           into rectangles, each on the wall it lies against
The shell is four walls (gables as one face each) and a two-slope roof with eaves and fascia (about a dozen faces),
its walls reaching the lowest ground under it (prepare_hero_footprints.py's base). The material is Andrew's system,
read in the model's own coordinates (a copy of his decal group reading object coordinates): CC0 box-profile steel
sheet (Poly Haven) tiled by position for the cladding and roof, in light grey, and one stamp of his decal group per opening: his
warehouse_commercial_window.png and single_door_full.png, the hangar-door frame over CC0 box-profile sheeting
(decals/hangar_door.png), lettering and signs (decals/sign_<...>.png; Blender's box projection
flips per facing, so wall text reads right on every wall). Baked (Cycles, diffuse colour) to textures/<slug>_<n>_atlas.png. Backs the .blend up first and saves it.
SIGNS maps a slug to its lettering and sign images.
"""
import json
import math
import shutil
from datetime import datetime, timezone
from pathlib import Path

import bmesh
import bpy
import numpy as np
from mathutils import Vector

ATLAS = 512               # Boeing's standard: one 512 px texture per model
OVERHANG, GABLE_OVERHANG, FASCIA = 0.35, 0.25, 0.22
WALL_TINT = (0.96, 0.97, 1.0, 1.0)         # light grey painted cladding (references/K1H0/main_building.png)
ROOF_TINT = (1.0, 1.0, 1.0, 1.0)
# only lettering the reference photos show (references/K1H0/main_building.png); unconfirmed names are left off
SIGNS = {"1H0_terminal": {"letters": "decals/sign_1h0_letters.png", "sign": "decals/sign_1h0_office.png"}}
DOOR_TINT = (0.80, 0.85, 0.92, 1.0)        # blue-grey painted hangar-door sheeting (as the fabric hangars)
P = Path(r"C:\Dev\Capstone\Senior-Capstone-Boeing-Project")
TEX = P / "blender/textures"
path = Path(bpy.data.filepath)
backup = path.parent / "backups" / f"{path.stem}_before_lowpoly_{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}.blend"
backup.parent.mkdir(exist_ok=True)
shutil.copy2(path, backup)
slug = path.stem
icao = path.parent.name
records = json.loads((P / "gis/Team_Boeing_STL/_working/terrain" / icao / f"{icao}_hero_footprints.json").read_text(encoding="utf-8"))
source = bpy.data.collections.get(f"{slug} high detail (bake source)")
if source is None:
    source = bpy.data.collections.new(f"{slug} high detail (bake source)")
    bpy.context.scene.collection.children.link(source)
scene = bpy.context.scene
scene.render.engine = "CYCLES"
scene.cycles.device = "CPU"
scene.cycles.samples = 4

# ---- Andrew's decal group, and a copy reading object coordinates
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


def load(rel):
    return bpy.data.images.load(str(TEX / rel), check_existing=True)


# ---- measuring the detailed model
KIND = (("hangar door", "hangar"), ("sectional", "hangar"), ("letters", "letters"), ("sign", "sign"),
        ("glass", "window"), ("door", "door"))


def kind_of(material):
    n = material.lower()
    return next((k for key, k in KIND if key in n), None)


def components(obj, indices):
    """Groups of the given faces that share vertices."""
    parent = {}

    def find(a):
        while parent.setdefault(a, a) != a:
            parent[a] = parent[parent[a]]
            a = parent[a]
        return a
    for i in indices:
        vs = obj.data.polygons[i].vertices
        for v in vs[1:]:
            parent[find(vs[0])] = find(v)
    groups = {}
    for i in indices:
        groups.setdefault(find(obj.data.polygons[i].vertices[0]), []).append(i)
    return list(groups.values())


def measure(details):
    pts = {"wall": [], "roof": []}
    openings = []
    for o in details:
        names = [m.name if m else "" for m in o.data.materials]
        by_mat = {}
        for p in o.data.polygons:
            by_mat.setdefault(p.material_index, []).append(p.index)
        for mi, faces in by_mat.items():
            n = names[mi].lower()
            co = [tuple(o.matrix_world @ o.data.vertices[v].co) for i in faces for v in o.data.polygons[i].vertices]
            if "wall" in n and "light" not in n:
                pts["wall"] += co
            elif "roof" in n:
                pts["roof"] += co
            k = kind_of(names[mi])
            if k:
                for group in components(o, faces):
                    c = np.array([tuple(o.matrix_world @ o.data.vertices[v].co) for i in group for v in o.data.polygons[i].vertices])
                    openings.append((k, c.min(axis=0), c.max(axis=0)))
    return {k: np.array(v) for k, v in pts.items()}, openings


report = []
for n, model in enumerate(sorted((c for c in bpy.data.collections if "placement" in c and not c.library),
                                 key=lambda c: c["osm_id"])):
    key = model["osm_id"]
    for o in [o for o in model.objects if o.type == "MESH" and not o.get("lowpoly")]:
        model.objects.unlink(o)
        source.objects.link(o)
        o["building"] = key
    details = [o for o in source.objects if o.get("building") == key]
    for o in [o for o in model.objects if o.get("lowpoly")]:
        bpy.data.objects.remove(o, do_unlink=True)
    bpy.context.view_layer.update()
    before = sum(len(p.vertices)-2 for o in details for p in o.data.polygons)
    pts, raw = measure(details)
    wall = pts["wall"] if len(pts["wall"]) else np.vstack([np.vstack((a, b)) for _, a, b in raw])
    x0, y0 = wall[:, 0].min(), wall[:, 1].min()
    x1, y1 = wall[:, 0].max(), wall[:, 1].max()
    roof = pts["roof"] if len(pts["roof"]) else wall
    eave, ridge = float(np.percentile(roof[:, 2], 2)), float(roof[:, 2].max())
    flat = ridge-eave < 0.15
    top = roof[roof[:, 2] > ridge-0.05]
    along_x = np.ptp(top[:, 0]) >= np.ptp(top[:, 1])          # the ridge runs along x
    base = min(-0.3, float(records.get(key, {}).get("base", -0.3)))
    sides = {"+x": (1, 0), "-x": (-1, 0), "+y": (0, 1), "-y": (0, -1)}
    planes = {"+x": x1, "-x": x0, "+y": y1, "-y": y0}

    def side_of(lo, hi):
        c = (lo+hi)/2
        d = {"+x": abs(c[0]-x1), "-x": abs(c[0]-x0), "+y": abs(c[1]-y1), "-y": abs(c[1]-y0)}
        return min(d, key=d.get)

    # openings as rectangles on their walls (u along the wall's projection axis, z up); merge overlapping ones,
    # lettering and signs to one patch per wall
    rects = []
    for kind, lo, hi in raw:
        s = side_of(lo, hi)
        u0, u1 = (lo[1], hi[1]) if s in ("+x", "-x") else (lo[0], hi[0])
        if u1-u0 < 0.2 or hi[2]-lo[2] < 0.2:
            continue
        rects.append([kind, s, u0, u1, lo[2], hi[2]])
    merged = []
    for r in sorted(rects, key=lambda r: (r[0], r[1], r[2])):
        m_ = next((m for m in merged if m[0] == r[0] and m[1] == r[1] and
                   (r[0] in ("letters", "sign") or (r[2] < m[3]+0.15 and r[4] < m[5]+0.15 and r[5] > m[4]-0.15))), None)
        if m_:
            m_[2], m_[3], m_[4], m_[5] = min(m_[2], r[2]), max(m_[3], r[3]), min(m_[4], r[4]), max(m_[5], r[5])
        else:
            merged.append(list(r))

    # ---- the shell
    bm = bmesh.new()

    def face(points):
        return bm.faces.new([bm.verts.new(p) for p in points])

    mid_x, mid_y = (x0+x1)/2, (y0+y1)/2
    if flat:
        ring = [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]
        for (ax, ay), (bx, by) in zip(ring, ring[1:]+ring[:1]):
            face([(ax, ay, base), (bx, by, base), (bx, by, ridge), (ax, ay, ridge)])
        face([(x, y, ridge) for x, y in ring])
    else:
        if along_x:      # gables at x0 and x1, slopes falling to y0 and y1
            face([(x0, y0, base), (x1, y0, base), (x1, y0, eave), (x0, y0, eave)])
            face([(x1, y1, base), (x0, y1, base), (x0, y1, eave), (x1, y1, eave)])
            face([(x1, y0, base), (x1, y1, base), (x1, y1, eave), (x1, mid_y, ridge), (x1, y0, eave)])
            face([(x0, y1, base), (x0, y0, base), (x0, y0, eave), (x0, mid_y, ridge), (x0, y1, eave)])
            slope = (ridge-eave)/((y1-y0)/2)
            ez = eave-OVERHANG*slope
            rx0, rx1 = x0-GABLE_OVERHANG, x1+GABLE_OVERHANG
            for ye, yo in ((y0-OVERHANG, y0), (y1+OVERHANG, y1)):
                face([(rx0, ye, ez), (rx1, ye, ez), (rx1, mid_y, ridge), (rx0, mid_y, ridge)])
                face([(rx0, ye, ez-FASCIA), (rx1, ye, ez-FASCIA), (rx1, ye, ez), (rx0, ye, ez)])
            for xg in (rx0, rx1):
                for ye in (y0-OVERHANG, y1+OVERHANG):
                    face([(xg, ye, ez-FASCIA), (xg, mid_y, ridge-FASCIA), (xg, mid_y, ridge), (xg, ye, ez)])
        else:            # gables at y0 and y1, slopes falling to x0 and x1
            face([(x1, y0, base), (x1, y1, base), (x1, y1, eave), (x1, y0, eave)])
            face([(x0, y1, base), (x0, y0, base), (x0, y0, eave), (x0, y1, eave)])
            face([(x1, y1, base), (x0, y1, base), (x0, y1, eave), (mid_x, y1, ridge), (x1, y1, eave)])
            face([(x0, y0, base), (x1, y0, base), (x1, y0, eave), (mid_x, y0, ridge), (x0, y0, eave)])
            slope = (ridge-eave)/((x1-x0)/2)
            ez = eave-OVERHANG*slope
            ry0, ry1 = y0-GABLE_OVERHANG, y1+GABLE_OVERHANG
            for xe in (x0-OVERHANG, x1+OVERHANG):
                face([(xe, ry0, ez), (xe, ry1, ez), (mid_x, ry1, ridge), (mid_x, ry0, ridge)])
                face([(xe, ry0, ez-FASCIA), (xe, ry1, ez-FASCIA), (xe, ry1, ez), (xe, ry0, ez)])
            for yg in (ry0, ry1):
                for xe in (x0-OVERHANG, x1+OVERHANG):
                    face([(xe, yg, ez-FASCIA), (mid_x, yg, ridge-FASCIA), (mid_x, yg, ridge), (xe, yg, ez)])
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    centre = Vector((mid_x, mid_y, (base+ridge)/2))
    for f in bm.faces:                                       # open roof: up faces up, the rest facing out
        c = f.calc_center_median()
        if abs(f.normal.z) > 0.3:
            if f.normal.z < 0:
                f.normal_flip()
        elif Vector(f.normal.xy).dot((c-centre).xy) < 0:
            f.normal_flip()
    me = bpy.data.meshes.new(f"{model.name} low poly")
    bm.to_mesh(me)
    bm.free()
    low = bpy.data.objects.new(f"{model.name} low poly", me)
    low["lowpoly"] = "Box shell on Andrew's tiler with decal openings, baked (lowpoly_box_building_blender.py)"
    model.objects.link(low)

    # ---- the material, in the model's own frame
    m = bpy.data.materials.get(f"{slug} {n} - Andrew tiler") or bpy.data.materials.new(f"{slug} {n} - Andrew tiler")
    m.use_nodes = True
    nt = m.node_tree
    nt.nodes.clear()
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
    nt.links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])
    tc = nt.nodes.new("ShaderNodeTexCoord")
    sep_n = nt.nodes.new("ShaderNodeSeparateXYZ")
    nt.links.new(tc.outputs["Normal"], sep_n.inputs[0])
    sep_p = nt.nodes.new("ShaderNodeSeparateXYZ")
    nt.links.new(tc.outputs["Object"], sep_p.inputs[0])

    def math_(op, a, b=0.0):
        node = nt.nodes.new("ShaderNodeMath")
        node.operation = op
        for sock, v in zip(node.inputs, (a, b)):
            nt.links.new(v, sock) if not isinstance(v, (int, float)) else setattr(sock, "default_value", v)
        return node.outputs[0]

    def tiled_(image, size, tint=None):
        mp = nt.nodes.new("ShaderNodeMapping")
        mp.vector_type = "TEXTURE"
        mp.inputs["Scale"].default_value = (size, size, size)
        nt.links.new(tc.outputs["Object"], mp.inputs["Vector"])
        tx = nt.nodes.new("ShaderNodeTexImage")
        tx.image = image
        tx.projection, tx.projection_blend = "BOX", 0.15
        nt.links.new(mp.outputs["Vector"], tx.inputs["Vector"])
        if tint is None:
            return tx.outputs["Color"]
        mx = nt.nodes.new("ShaderNodeMix")
        mx.data_type, mx.blend_type = "RGBA", "MULTIPLY"
        mx.inputs["Factor"].default_value = 1.0
        nt.links.new(tx.outputs["Color"], mx.inputs[6])
        mx.inputs[7].default_value = tint
        return mx.outputs[2]

    def decal_(image, location, size):
        g = nt.nodes.new("ShaderNodeGroup")
        g.node_tree = DECAL_OBJECT
        g.inputs[0].default_value, g.inputs[1].default_value = location, size
        g.inputs[2].default_value = (1000.0, 1000.0, 1000.0)     # one stamp
        tx = nt.nodes.new("ShaderNodeTexImage")
        tx.image = image
        tx.projection, tx.extension = "BOX", "CLIP"
        nt.links.new(g.outputs["Vector"], tx.inputs["Vector"])
        return tx

    def over(base_, colour, factor):
        mx = nt.nodes.new("ShaderNodeMix")
        mx.data_type = "RGBA"
        nt.links.new(factor, mx.inputs["Factor"])
        nt.links.new(base_, mx.inputs[6])
        if isinstance(colour, tuple):
            mx.inputs[7].default_value = colour
        else:
            nt.links.new(colour, mx.inputs[7])
        return mx.outputs[2]

    # cladding: box-profile steel sheet (CC0 Poly Haven box_profile_metal_sheet: vertical ribs, as the photos'
    # siding), its red paint taken to the light grey of the building (its brightness range remapped)
    box = load("polyhaven/box_profile_metal_sheet/box_profile_metal_sheet_diff_1k.jpg")

    def cladding(size, lo, hi, tint):
        mp = nt.nodes.new("ShaderNodeMapping")
        mp.vector_type = "TEXTURE"
        mp.inputs["Scale"].default_value = (size, size, size)
        nt.links.new(tc.outputs["Object"], mp.inputs["Vector"])
        tx = nt.nodes.new("ShaderNodeTexImage")
        tx.image = box
        tx.projection, tx.projection_blend = "BOX", 0.15
        nt.links.new(mp.outputs["Vector"], tx.inputs["Vector"])
        bw = nt.nodes.new("ShaderNodeRGBToBW")
        nt.links.new(tx.outputs["Color"], bw.inputs["Color"])
        rng = nt.nodes.new("ShaderNodeMapRange")
        rng.inputs["From Min"].default_value, rng.inputs["From Max"].default_value = 0.036, 0.054
        rng.inputs["To Min"].default_value, rng.inputs["To Max"].default_value = lo, hi
        nt.links.new(bw.outputs["Val"], rng.inputs["Value"])
        mx = nt.nodes.new("ShaderNodeMix")
        mx.data_type, mx.blend_type = "RGBA", "MULTIPLY"
        mx.inputs["Factor"].default_value = 1.0
        nt.links.new(rng.outputs["Result"], mx.inputs[6])
        mx.inputs[7].default_value = tint
        return mx.outputs[2]

    colour = cladding(1.6, 0.42, 0.66, WALL_TINT)
    up = math_("GREATER_THAN", sep_n.outputs["Z"], 0.3)
    colour = over(colour, cladding(1.6, 0.50, 0.72, ROOF_TINT), up)
    fascia = math_("MULTIPLY", math_("LESS_THAN", math_("ABSOLUTE", sep_n.outputs["Z"]), 0.3),
                   math_("GREATER_THAN", sep_p.outputs["Z"], eave-0.05-(OVERHANG*(ridge-eave)/max(1.0, (y1-y0)/2 if along_x else (x1-x0)/2))-FASCIA))
    outside = math_("MAXIMUM", math_("MAXIMUM", math_("LESS_THAN", sep_p.outputs["X"], x0-0.05), math_("GREATER_THAN", sep_p.outputs["X"], x1+0.05)),
                    math_("MAXIMUM", math_("LESS_THAN", sep_p.outputs["Y"], y0-0.05), math_("GREATER_THAN", sep_p.outputs["Y"], y1+0.05)))
    colour = over(colour, (0.88, 0.89, 0.88, 1.0), math_("MULTIPLY", fascia, outside))     # white trim fascia
    sheet = None
    signs = SIGNS.get(slug, {})
    panels = []                       # signs: their own small panels with their own image (sharp; not in the atlas)
    for kind, s, u0, u1, z0_, z1_ in merged:
        if kind == "sign" and "sign" in signs:
            panels.append((s, u0, u1, z0_, z1_, signs["sign"]))
            continue
        nx, ny = sides[s]
        facing = math_("GREATER_THAN", sep_n.outputs["X" if nx else "Y"], 0.5) if (nx > 0 or ny > 0) else \
            math_("LESS_THAN", sep_n.outputs["X" if nx else "Y"], -0.5)
        if kind == "window":
            img = andrew_image("warehouse_commercial_window.png")
        elif kind == "door":
            img = andrew_image("single_door_full.png")
        elif kind == "hangar":
            img = load("decals/hangar_door.png")
        elif kind in ("letters", "sign") and kind in signs:
            img = load(signs[kind])
        else:
            continue
        w_, h_ = u1-u0, z1_-z0_
        loc = (-500.0, u0, z0_) if nx else (u0, -500.0, z0_)
        size = (1000.0, w_, h_) if nx else (w_, 1000.0, h_)
        tx = decal_(img, loc, size)
        if kind == "hangar":                         # box-profile sheeting under the door frame
            if sheet is None:
                sheet = cladding(2.0, 0.45, 0.92, DOOR_TINT)
            colour = over(colour, sheet, math_("MULTIPLY", math_("GREATER_THAN", tx.outputs["Alpha"], 0.05), facing))
        colour = over(colour, tx.outputs["Color"], math_("MULTIPLY", tx.outputs["Alpha"], facing))
    nt.links.new(colour, bsdf.inputs["Base Color"])
    bsdf.inputs["Roughness"].default_value = 0.6
    me.materials.append(m)

    # ---- UVs and the bake
    for o in bpy.context.view_layer.objects:
        if o is not None:
            o.select_set(False)
    bpy.context.view_layer.objects.active = low
    low.select_set(True)
    bpy.ops.object.mode_set(mode="EDIT")
    bpy.ops.mesh.select_all(action="SELECT")
    bpy.ops.uv.smart_project(angle_limit=math.radians(50), island_margin=0.008, scale_to_bounds=False)
    bpy.ops.uv.pack_islands(margin=0.008, rotate=True, rotate_method="AXIS_ALIGNED", shape_method="CONCAVE")
    bpy.ops.object.mode_set(mode="OBJECT")
    name = f"{slug}_{n}_atlas"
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
    atlas = bpy.data.materials.get(f"{slug} {n} - baked atlas") or bpy.data.materials.new(f"{slug} {n} - baked atlas")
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
    b_.inputs["Roughness"].default_value = 0.6
    me.materials.clear()
    me.materials.append(atlas)
    # sign panels: a quad 2 cm off the wall, its image the right way round seen from outside
    for o in [o for o in model.objects if o.get("sign_panel")]:
        bpy.data.objects.remove(o, do_unlink=True)
    if panels:
        bm = bmesh.new()
        uv = bm.loops.layers.uv.new("UV")
        mats = []
        for s, u0, u1, z0_, z1_, rel in panels:
            nx, ny = sides[s]
            plane = planes[s]+0.02*(nx or ny)
            a_ = Vector((plane, u0)) if nx else Vector((u0, plane))
            b_ = Vector((plane, u1)) if nx else Vector((u1, plane))
            right = Vector((-ny, nx))                  # the viewer's right, facing the wall from outside
            left_, right_ = (a_, b_) if (b_-a_).dot(right) > 0 else (b_, a_)
            vs = [bm.verts.new((*left_, z0_)), bm.verts.new((*right_, z0_)), bm.verts.new((*right_, z1_)),
                  bm.verts.new((*left_, z1_))]
            f = bm.faces.new(vs)
            if Vector(f.normal.xy).dot(Vector((nx, ny))) < 0:
                f.normal_flip()
            for loop in f.loops:
                i = vs.index(loop.vert)
                loop[uv].uv = ((0, 0), (1, 0), (1, 1), (0, 1))[i]
            mname = f"{slug} - {Path(rel).stem} panel"
            pm = bpy.data.materials.get(mname) or bpy.data.materials.new(mname)
            pm.use_nodes = True
            pm["baked_atlas"] = True                   # the exporter keeps it as it is
            pt = pm.node_tree
            pt.nodes.clear()
            pb = pt.nodes.new("ShaderNodeBsdfPrincipled")
            po = pt.nodes.new("ShaderNodeOutputMaterial")
            ptx = pt.nodes.new("ShaderNodeTexImage")
            ptx.image = load(rel)
            ptx.image.reload()
            pt.links.new(ptx.outputs["Color"], pb.inputs["Base Color"])
            pt.links.new(pb.outputs["BSDF"], po.inputs["Surface"])
            pb.inputs["Roughness"].default_value = 0.45
            if pm not in mats:
                mats.append(pm)
            f.material_index = mats.index(pm)
        pme = bpy.data.meshes.new(f"{model.name} signs")
        bm.to_mesh(pme)
        bm.free()
        for pm in mats:
            pme.materials.append(pm)
        panel = bpy.data.objects.new(f"{model.name} signs", pme)
        panel["sign_panel"] = True
        panel["lowpoly"] = "Sign panels with their own images (lowpoly_box_building_blender.py)"
        model.objects.link(panel)
    for o in details:
        o.hide_set(True)
        o.hide_render = True
    after = sum(len(p.vertices)-2 for p in me.polygons)+2*len(panels)
    counts = {}
    for r in merged:
        counts[r[0]] = counts.get(r[0], 0)+1
    report.append(f"{key}: {before} -> {after} triangles, {x1-x0:.1f} x {y1-y0:.1f} m, eave {eave:.1f} ridge {ridge:.1f} "
                  f"({'flat' if flat else 'ridge along ' + ('x' if along_x else 'y')}), openings {counts}")
source.hide_render = True
bpy.ops.wm.save_mainfile()
print("LOWPOLY", slug, f"(backup {backup.name})")
for line in report:
    print("  ", line)
