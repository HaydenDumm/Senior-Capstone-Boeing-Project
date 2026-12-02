"""Bring a hero model down to the polygon and texture standard: a light shell carrying one 512 px baked atlas.

Run: blender --background blender/assets/<ICAO>/<slug>.blend --python lowpoly_standardize_blender.py -- <mode> [ratio]
Boeing's feedback: their demo models are 12-160 faces with one 512 px texture. Polygons are judged per volume (a
big terminal may keep more faces than a small hangar), so detail that only reads as colour (window bands, door
panels, trim, coping, bollards, mullions) moves into the texture and the geometry keeps the silhouette. For every
collection with a "placement" in the file:
  shell     multi-volume box buildings (hangar plus office wings, lean-tos, flat or pitched roofs): the roof faces
            (materials named "roof", facing up), coplanar ones merged, and from every outer roof edge a wall straight
            down to the model's lowest point. Each volume keeps its own height and roof pitch.
  simplify  shapes that are not boxes (control tower, open shade hangar): the model itself with coplanar faces
            merged across materials, and every thin upright piece (pole, antenna, post: under POLE m across) as two
            crossed quads. An optional ratio (e.g. 0.4) then collapses curved parts to that share of their faces.
  tiled     big metal hangars (the shell above), not baked: a baked 512 px atlas spread over a 300 m hangar is a
            grey smear, so walls and roofs repeat 512 px tiles in metres instead (blender/textures/derived/
            make_hangar_tiles.py: corrugated cladding with weathering at the foot, white membrane roof), and every hangar
            door and glass band of the detailed model becomes one quad 3 cm proud of the shell wall carrying the door or
            glass tile. Four shared 512 px textures, crisp at any size.
The detailed model moves, unchanged, to a hidden "<slug> high detail (bake source)" collection, and its diffuse
colour is baked onto the new mesh (Cycles, selected-to-active) into textures/<slug>_<n>_atlas.png at SIZE px; the
new mesh carries one material, "<slug> <n> - baked atlas" (flagged baked_atlas, which the exporter keeps). Running
again re-bakes from the kept source. Backs the .blend up first and saves it.
"""
import math
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path

import bmesh
import bpy
from mathutils import Vector
from mathutils.bvhtree import BVHTree

argv = sys.argv[sys.argv.index("--")+1:] if "--" in sys.argv else []
MODE = globals().get("MODE") or argv[0]
assert MODE in ("shell", "simplify", "tiled"), "mode: shell, simplify or tiled"
RATIO = float(argv[1]) if len(argv) > 1 else 1.0    # simplify: also decimate the curved parts to this share of faces
SIZE = 512
POLE = 0.6           # m: thinner upright pieces than this become crossed quads (simplify)
path = Path(bpy.data.filepath)
backup = path.parent / "backups" / f"{path.stem}_before_standard_{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}.blend"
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
scene.cycles.samples = 64     # rays past an overhang graze the door header: enough samples to average, not speckle


def world_bmesh(objs, keep=None):
    """One bmesh of the objects in world coordinates; keep(material name, face) filters faces."""
    bm = bmesh.new()
    for o in objs:
        tmp = bmesh.new()
        tmp.from_mesh(o.data)
        tmp.transform(o.matrix_world)
        names = [m.name if m else "" for m in o.data.materials]
        if keep is not None:
            bmesh.ops.delete(tmp, geom=[f for f in tmp.faces if not keep(names[f.material_index] if names else "", f)],
                             context="FACES")
        me = bpy.data.meshes.new("tmp")
        tmp.to_mesh(me)
        tmp.free()
        bm.from_mesh(me)
        bpy.data.meshes.remove(me)
    return bm


def islands(bm):
    seen, out = set(), []
    for v in bm.verts:
        if v in seen:
            continue
        stack, group = [v], []
        while stack:
            w = stack.pop()
            if w in seen:
                continue
            seen.add(w)
            group.append(w)
            stack.extend(e.other_vert(w) for e in w.link_edges)
        out.append(group)
    return out


def shell(details):
    roofs = world_bmesh(details, lambda n, f: "roof" in n.lower() and "door" not in n.lower() and f.normal.z > 0.2)
    base = min((o.matrix_world @ v.co).z for o in details for v in o.data.vertices)
    bmesh.ops.remove_doubles(roofs, verts=roofs.verts, dist=0.02)
    bmesh.ops.dissolve_limit(roofs, angle_limit=math.radians(2), verts=roofs.verts, edges=roofs.edges, delimit=set())
    walls = []
    for e in [e for e in roofs.edges if e.is_boundary]:
        a, b = e.verts
        c = e.link_faces[0].calc_center_median()
        d = (b.co-a.co).xy
        mid = (a.co.xy+b.co.xy)/2
        if Vector((-d.y, d.x)).dot(mid-c.xy) < 0:     # wind the wall so it faces away from its roof
            a, b = b, a
        walls.append([a.co.copy(), b.co.copy(), Vector((b.co.x, b.co.y, base)), Vector((a.co.x, a.co.y, base))])
    for w in walls:
        roofs.faces.new([roofs.verts.new(p) for p in w])
    bmesh.ops.remove_doubles(roofs, verts=roofs.verts, dist=0.01)
    for f in roofs.faces:
        if f.normal.z < -0.2:
            f.normal_flip()
    return roofs


def simplify(details):
    bm = world_bmesh(details)
    bmesh.ops.remove_doubles(bm, verts=bm.verts, dist=0.005)
    poles = []
    for group in islands(bm):
        xs, ys, zs = [v.co.x for v in group], [v.co.y for v in group], [v.co.z for v in group]
        if max(max(xs)-min(xs), max(ys)-min(ys)) < POLE and max(zs)-min(zs) > 1.0:
            poles.append(((min(xs)+max(xs))/2, (min(ys)+max(ys))/2, min(zs), max(zs),
                          max(0.05, (max(max(xs)-min(xs), max(ys)-min(ys)))/2)))
            bmesh.ops.delete(bm, geom=list(group), context="VERTS")
    bmesh.ops.dissolve_limit(bm, angle_limit=math.radians(1), verts=bm.verts, edges=bm.edges, delimit=set())
    for x, y, z0, z1, r in poles:                     # two crossed quads, each seen from both sides
        for dx, dy in ((r, 0), (0, r)):
            bm.faces.new([bm.verts.new(p) for p in ((x-dx, y-dy, z0), (x+dx, y+dy, z0), (x+dx, y+dy, z1), (x-dx, y-dy, z1))])
    return bm


def seat(me):
    """After simplifying: nothing left floating (check_hero_buildings_blender.py). Loose vertices go; thin horizontal
    strips (roof rails, wires: no surface to bake onto, unreadable at a distance) go; every other separate piece
    whose underside stops short of the piece below it (merging and decimating move surfaces by a few cm) is dropped
    straight down onto it, when the gap is under 0.5 m."""
    bm = bmesh.new()
    bm.from_mesh(me)
    bmesh.ops.delete(bm, geom=[v for v in bm.verts if not v.link_faces], context="VERTS")
    for group in islands(bm):
        xs, ys, zs = [v.co.x for v in group], [v.co.y for v in group], [v.co.z for v in group]
        if max(zs)-min(zs) < 0.3 and min(max(xs)-min(xs), max(ys)-min(ys)) < 0.3:
            bmesh.ops.delete(bm, geom=list(group), context="VERTS")
    groups = sorted(islands(bm), key=lambda g: min(v.co.z for v in g))
    bm.verts.index_update()
    for group in groups[1:]:                          # the lowest piece stands on the ground
        members = set(group)
        others = [f for f in bm.faces if f.verts[0] not in members]
        tree = BVHTree.FromPolygons([v.co for v in bm.verts], [[v.index for v in f.verts] for f in others])
        z0 = min(v.co.z for v in group)
        gaps = []
        for v in [v for v in group if v.co.z < z0+0.05]:
            hit = tree.ray_cast(v.co+Vector((0, 0, 0.001)), Vector((0, 0, -1)), 0.5)
            if hit[0] is not None:
                gaps.append(hit[3])
        # nothing under it to a downward ray: a piece resting on mast tops (upright quads, which a downward ray
        # misses) drops to the highest vertex of anything under its footprint
        if not gaps:
            x0_, x1_ = min(v.co.x for v in group)-0.1, max(v.co.x for v in group)+0.1
            y0_, y1_ = min(v.co.y for v in group)-0.1, max(v.co.y for v in group)+0.1
            under = [v.co.z for v in bm.verts if v not in members and x0_ <= v.co.x <= x1_ and y0_ <= v.co.y <= y1_
                     and z0-0.5 <= v.co.z <= z0+0.001]
            if under:
                gaps.append(z0-max(under))
        if gaps and 0.03 < min(gaps):
            for v in group:
                v.co.z -= min(gaps)-0.005
    bm.to_mesh(me)
    bm.free()


TILES = path.parents[3] / "blender/textures/derived"
# (material, tile image, roughness, metallic) in material-slot order; the tiles are ours (make_hangar_tiles.py)
TILE_MATERIALS = (("Hangar tile - cladding", "hangar_cladding_512.png", 0.5, 0.25),
                  ("Hangar tile - roof membrane", "hangar_roof_512.png", 0.7, 0.0),
                  ("Hangar tile - hangar door", "hangar_door_512.png", 0.45, 0.25),
                  ("Hangar tile - glass band", "hangar_glass_512.png", 0.08, 0.0))
OPENING = (("hangar door", "door"), ("sectional", "door"), ("glass", "glass"))


def tile_materials():
    mats = []
    for name, image, rough, metal in TILE_MATERIALS:
        m = bpy.data.materials.get(name) or bpy.data.materials.new(name)
        m.use_nodes = True
        m["baked_atlas"] = True                      # the exporter keeps it as it is (one 512 px image)
        nt = m.node_tree
        nt.nodes.clear()
        bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
        out = nt.nodes.new("ShaderNodeOutputMaterial")
        tex = nt.nodes.new("ShaderNodeTexImage")
        tex.image = bpy.data.images.load(str(TILES / image), check_existing=True)
        tex.image.filepath = bpy.path.relpath(str(TILES / image))
        nt.links.new(tex.outputs["Color"], bsdf.inputs["Base Color"])
        nt.links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])
        bsdf.inputs["Roughness"].default_value, bsdf.inputs["Metallic"].default_value = rough, metal
        mats.append(m)
    return mats


def openings(details):
    """Hangar doors and glass of the detailed model as wall rectangles: (kind, outward normal, plane offset, along
    from-to, z from-to), overlapping ones of a kind on one wall merged."""
    rects = []
    allco = [o.matrix_world @ v.co for o in details for v in o.data.vertices]
    middle = Vector(((min(c.x for c in allco)+max(c.x for c in allco))/2, (min(c.y for c in allco)+max(c.y for c in allco))/2))
    for o in details:
        names = [m.name.lower() if m else "" for m in o.data.materials]
        rot = o.matrix_world.to_3x3()
        by_kind = {}
        for p in o.data.polygons:
            kind = next((k for key, k in OPENING if names and key in names[p.material_index]), None)
            if kind:
                by_kind.setdefault(kind, []).append(p.index)
        for kind, faces in by_kind.items():
            parent = {}

            def find(a):
                while parent.setdefault(a, a) != a:
                    parent[a] = parent[parent[a]]
                    a = parent[a]
                return a
            for i in faces:
                vs = o.data.polygons[i].vertices
                for v in vs[1:]:
                    parent[find(vs[0])] = find(v)
            groups = {}
            for i in faces:
                groups.setdefault(find(o.data.polygons[i].vertices[0]), []).append(i)
            for group in groups.values():
                # the opening's facing: its largest face's normal (door panels are boxes, front and back faces cancel
                # in a sum), turned to point away from the building
                big = max(group, key=lambda i: o.data.polygons[i].area)
                normal = rot @ o.data.polygons[big].normal
                if abs(normal.normalized().z) > 0.3:
                    continue
                nrm = Vector((normal.x, normal.y)).normalized()
                co = [o.matrix_world @ o.data.vertices[v].co for i in group for v in o.data.polygons[i].vertices]
                centre = sum(co, Vector())/len(co)
                if (centre.xy-middle).dot(nrm) < 0:
                    nrm = -nrm
                along = Vector((-nrm.y, nrm.x))
                us, zs = [c.xy.dot(along) for c in co], [c.z for c in co]
                if max(us)-min(us) < 0.3 or max(zs)-min(zs) < 0.3:
                    continue
                rects.append([kind, nrm, max(c.xy.dot(nrm) for c in co), min(us), max(us), min(zs), max(zs)])
    merged = True
    while merged:
        merged = False
        for a in rects:
            for b in rects:
                if a is b or a[0] != b[0] or a[1].dot(b[1]) < 0.98 or abs(a[2]-b[2]) > 0.6:
                    continue
                if b[3] < a[4]+0.4 and a[3] < b[4]+0.4 and b[5] < a[6]+0.2 and a[5] < b[6]+0.2:
                    a[2], a[3], a[4], a[5], a[6] = max(a[2], b[2]), min(a[3], b[3]), max(a[4], b[4]), min(a[5], b[5]), max(a[6], b[6])
                    rects.remove(b)
                    merged = True
                    break
            if merged:
                break
    return rects


def dress(bm, details):
    """Tile UVs in metres on the shell (cladding on walls, membrane on roofs) and door / glass quads on the walls."""
    base = min(v.co.z for v in bm.verts)
    bm.normal_update()
    tree = BVHTree.FromBMesh(bm)
    for layer in list(bm.loops.layers.uv.values()):   # the detailed model's own UV maps came along: the tiles' only
        bm.loops.layers.uv.remove(layer)
    uv = bm.loops.layers.uv.new("UV")
    for f in list(bm.faces):
        if f.normal.z > 0.2:
            f.material_index = 1
            for loop in f.loops:
                loop[uv].uv = (loop.vert.co.x/6.0, loop.vert.co.y/6.0)
        else:
            f.material_index = 0
            along = Vector((-f.normal.y, f.normal.x)).normalized() if f.normal.xy.length > 1e-6 else Vector((1, 0))
            top = max(v.co.z for v in f.verts)
            for loop in f.loops:              # 6 m of wall per tile across, the wall's full height up
                loop[uv].uv = (loop.vert.co.xy.dot(along)/6.0, (loop.vert.co.z-base)/max(1.0, top-base))
    rects = openings(details)
    for kind, nrm, c, u0, u1, z0, z1 in rects:
        along = Vector((-nrm.y, nrm.x))
        out = Vector((nrm.x, nrm.y, 0.0))
        mid = Vector((*(nrm*c+along*((u0+u1)/2)), (z0+z1)/2))
        hit = tree.ray_cast(mid-out*1.0, out, 4.0)    # the shell wall may stand out at the roof edge
        plane = c+(hit[3]-1.0 if hit[0] is not None else 0.0)+0.03
        pts = [(u0, z0), (u1, z0), (u1, z1), (u0, z1)]
        face = bm.faces.new([bm.verts.new((*(nrm*plane+along*u), z)) for u, z in pts])
        face.material_index = 2 if kind == "door" else 3
        width = (z1-z0)*2.0 if kind == "door" else 3.0     # a 2:1 door bay, a 3 m glazing bay
        for loop, (u, z) in zip(face.loops, pts):
            loop[uv].uv = ((u-u0)/width, (z-z0)/(z1-z0))
    return len(rects)


report = []
for n, model in enumerate(sorted((c for c in bpy.data.collections if "placement" in c and not c.library),
                                 key=lambda c: str(c.get("osm_id", c.name)))):
    key = str(model.get("osm_id", model.name))
    for o in [o for o in model.objects if o.type == "MESH" and not o.get("lowpoly")]:
        model.objects.unlink(o)
        source.objects.link(o)
        o["building"] = key
    for o in [o for o in model.objects if o.get("lowpoly")]:
        bpy.data.objects.remove(o, do_unlink=True)
    details = [o for o in source.objects if o.type == "MESH" and o.get("building") == key]
    for o in details:
        o.hide_set(False)
        o.hide_render = False
    before = sum(len(p.vertices)-2 for o in details for p in o.data.polygons)
    bm = simplify(details) if MODE == "simplify" else shell(details)
    quads = dress(bm, details) if MODE == "tiled" else 0
    me = bpy.data.meshes.new(f"{model.name} low poly")
    bm.to_mesh(me)
    bm.free()
    low = bpy.data.objects.new(f"{model.name} low poly", me)
    model.objects.link(low)
    if MODE == "tiled":
        low["lowpoly"] = "Shell with repeating 512 px tiles and door / glass quads (lowpoly_standardize_blender.py tiled)"
        for m in tile_materials():
            me.materials.append(m)
        for o in details:
            o.hide_set(True)
            o.hide_render = True
        after = sum(len(p.vertices)-2 for p in me.polygons)
        report.append(f"{key}: {before} -> {after} triangles, {len(me.polygons)} faces ({quads} door / glass quads), "
                      f"4 tiled materials, 512 px tiles")
        continue
    low["lowpoly"] = f"{MODE} with one {SIZE} px baked atlas (lowpoly_standardize_blender.py)"
    if MODE == "simplify" and RATIO < 1.0:          # curved shells (a flared tower shaft): collapse, keep the outline
        mod = low.modifiers.new("decimate", "DECIMATE")
        mod.decimate_type, mod.ratio, mod.use_collapse_triangulate = "COLLAPSE", RATIO, False
        bpy.context.view_layer.objects.active = low
        bpy.ops.object.modifier_apply(modifier=mod.name)
    if MODE == "simplify":
        seat(me)
    # UVs at real size, packed, then the bake from the detailed model
    for o in bpy.context.view_layer.objects:
        o.select_set(False)
    bpy.context.view_layer.objects.active = low
    low.select_set(True)
    bpy.ops.object.mode_set(mode="EDIT")
    bpy.ops.mesh.select_all(action="SELECT")
    bpy.ops.uv.smart_project(angle_limit=math.radians(66), island_margin=0.004, area_weight=1.0, scale_to_bounds=False)
    bpy.ops.uv.pack_islands(margin=0.004, rotate=True, rotate_method="AXIS_ALIGNED", shape_method="CONCAVE")
    bpy.ops.object.mode_set(mode="OBJECT")
    name = f"{slug}_{n}_atlas"
    img = bpy.data.images.get(name)
    if img is not None:
        bpy.data.images.remove(img)
    img = bpy.data.images.new(name, SIZE, SIZE)
    atlas = bpy.data.materials.get(f"{slug} {n} - baked atlas") or bpy.data.materials.new(f"{slug} {n} - baked atlas")
    atlas.use_nodes = True
    atlas["baked_atlas"] = True
    at = atlas.node_tree
    at.nodes.clear()
    bsdf = at.nodes.new("ShaderNodeBsdfPrincipled")
    out = at.nodes.new("ShaderNodeOutputMaterial")
    tex = at.nodes.new("ShaderNodeTexImage")
    tex.image = img
    at.links.new(tex.outputs["Color"], bsdf.inputs["Base Color"])
    at.links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])
    bsdf.inputs["Roughness"].default_value = 0.6
    at.nodes.active = tex
    me.materials.clear()
    me.materials.append(atlas)
    metallic = {}
    for m in {s.material for o in details for s in o.material_slots if s.material}:
        p = m.node_tree.nodes.get("Principled BSDF") if m.node_tree else None
        if p:                                       # metals bake as their base colour
            metallic[m.name] = p.inputs["Metallic"].default_value
            p.inputs["Metallic"].default_value = 0.0
    for o in details:
        o.select_set(True)
    low.select_set(True)
    bpy.context.view_layer.objects.active = low
    reach = (0.6, 1.5) if MODE == "shell" else (0.08, 0.3)   # shell walls stand at the roof edge, past the walls
    bpy.ops.object.bake(type="DIFFUSE", pass_filter={"COLOR"}, use_selected_to_active=True, cage_extrusion=reach[0],
                        max_ray_distance=reach[1], margin=2, use_clear=True)
    for mname, value in metallic.items():
        bpy.data.materials[mname].node_tree.nodes["Principled BSDF"].inputs["Metallic"].default_value = value
    out_path = path.parent / "textures" / f"{name}.png"
    out_path.parent.mkdir(exist_ok=True)
    img.filepath_raw = str(out_path)
    img.file_format = "PNG"
    img.save()
    img.filepath = bpy.path.relpath(str(out_path))
    for o in details:
        o.select_set(False)
        o.hide_set(True)
        o.hide_render = True
    after = sum(len(p.vertices)-2 for p in me.polygons)
    report.append(f"{key}: {before} -> {after} triangles, {len(me.polygons)} faces, 1 material, {SIZE} px atlas")
source.hide_render = True
bpy.ops.wm.save_mainfile()
print("STANDARD", slug, MODE, f"(backup {backup.name})")
for line in report:
    print("  ", line)
