"""Build the native Missouri tree models that the region's trees are drawn with (prepare_region_trees.py species).

Run: blender --background --factory-startup --python build_vegetation_assets_blender.py
Needs make_leaf_textures.py (blender/textures/vegetation/<species>_leaves.png, referenced relative).
Writes blender/assets/vegetation/MO_native_trees.blend. Each species is two collections, "<Name> medium" (tapered trunk
and limbs, crown clumps made of a dozen or so alpha-cutout leaf cards each, console-game style) and "<Name> far"
(trunk and a few big cards per clump),
gathered in the parent collections "MO native trees - medium" and "MO native trees - far" in prepare_region_trees.py's
species order, so a Geometry Nodes "Pick Instance" by species index finds them. Every model stands on its origin
(trunk foot at 0, 0, 0) and is its species' typical mature height ("height_m" on each collection); the scatter scales
it to each tree's measured height. Leaf cards are textured with the species' leaf-cluster image (alpha cut out,
dithered in EEVEE), let some light through (translucency), and are shaded with rounded normals pointing out of their
clump and crown ("leaf_normal"), so a crown reads as a lit volume, not flat cards; each instance a little lighter or
darker, yellower or bluer (Object Info random).
  white oak          20 m  short stout trunk, broad spreading crown wider than tall, dark green
  sugar maple        22 m  dense upright oval crown
  eastern red cedar  10 m  narrow dark blue-green cone, evergreen
  American sycamore  27 m  tall leaning trunk, white mottled upper bark, open irregular crown
  flowering dogwood   7 m  small, low-branching, flat horizontal tiers
Seeded, so a rebuild gives the same trees. Rebuilding replaces the file (hand edits to it are lost).
"""
import math
import random
import sys
from pathlib import Path

import bmesh
import bpy
from mathutils import Matrix, Vector

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from airfield import PROJECT  # noqa: E402

TEXTURES = PROJECT / "blender/textures/vegetation"

OUT = PROJECT / "blender/assets/vegetation/MO_native_trees.blend"
SPECIES = ("white_oak", "sugar_maple", "eastern_red_cedar", "american_sycamore", "flowering_dogwood")
NAMES = {"white_oak": "White oak", "sugar_maple": "Sugar maple", "eastern_red_cedar": "Eastern red cedar",
         "american_sycamore": "American sycamore", "flowering_dogwood": "Flowering dogwood"}
LEAF = {"white_oak": (0.055, 0.085, 0.030), "sugar_maple": (0.065, 0.110, 0.035), "eastern_red_cedar": (0.028, 0.055, 0.040),
        "american_sycamore": (0.090, 0.130, 0.045), "flowering_dogwood": (0.070, 0.115, 0.040)}


def material(name, rgb, rough=0.8, mottled=None):
    m = bpy.data.materials.new(name)
    m.use_nodes = True
    nodes, links = m.node_tree.nodes, m.node_tree.links
    bsdf = nodes["Principled BSDF"]
    bsdf.inputs["Roughness"].default_value = rough
    bsdf.inputs["Specular IOR Level"].default_value = 0.25
    colour = nodes.new("ShaderNodeRGB")
    colour.outputs[0].default_value = (*rgb, 1)
    out = colour.outputs[0]
    if mottled:   # sycamore: grey-brown bark flaking to white patches
        tex = nodes.new("ShaderNodeTexNoise")
        tex.inputs["Scale"].default_value = 2.5
        tex.inputs["Detail"].default_value = 4
        ramp = nodes.new("ShaderNodeValToRGB")
        ramp.color_ramp.elements[0].position, ramp.color_ramp.elements[1].position = 0.56, 0.62
        ramp.color_ramp.elements[0].color = (*rgb, 1)
        ramp.color_ramp.elements[1].color = (*mottled, 1)
        links.new(tex.outputs["Fac"], ramp.inputs["Fac"])
        out = ramp.outputs["Color"]
    links.new(out, bsdf.inputs["Base Color"])
    bump = nodes.new("ShaderNodeBump")
    grain = nodes.new("ShaderNodeTexNoise")
    grain.inputs["Scale"].default_value = 4.0
    bump.inputs["Strength"].default_value = 0.4
    links.new(grain.outputs["Fac"], bump.inputs["Height"])
    links.new(bump.outputs["Normal"], bsdf.inputs["Normal"])
    m.diffuse_color = (*rgb, 1)
    return m


def leaf_material(name, species):
    """Alpha-cutout leaf cards: the species' leaf-cluster texture, translucent, with rounded crown normals."""
    m = bpy.data.materials.new(name)
    m.use_nodes = True
    nodes, links = m.node_tree.nodes, m.node_tree.links
    nodes.clear()
    out = nodes.new("ShaderNodeOutputMaterial")
    tex = nodes.new("ShaderNodeTexImage")
    tex.image = bpy.data.images.load(str(TEXTURES / f"{species}_leaves.png"), check_existing=True)
    tex.image.alpha_mode = "STRAIGHT"
    tex.interpolation = "Cubic"
    info = nodes.new("ShaderNodeObjectInfo")
    hsv = nodes.new("ShaderNodeHueSaturation")
    for socket, lo, hi in (("Hue", 0.47, 0.53), ("Value", 0.8, 1.2)):
        span = nodes.new("ShaderNodeMapRange")
        span.inputs["To Min"].default_value, span.inputs["To Max"].default_value = lo, hi
        links.new(info.outputs["Random"], span.inputs["Value"])
        links.new(span.outputs["Result"], hsv.inputs[socket])
    links.new(tex.outputs["Color"], hsv.inputs["Color"])
    # Rounded normals: the stored clump/crown direction (object space) to world, blended with the card's own.
    attr = nodes.new("ShaderNodeAttribute")
    attr.attribute_name = "leaf_normal"
    to_world = nodes.new("ShaderNodeVectorTransform")
    to_world.vector_type, to_world.convert_from, to_world.convert_to = "NORMAL", "OBJECT", "WORLD"
    links.new(attr.outputs["Vector"], to_world.inputs["Vector"])
    geometry = nodes.new("ShaderNodeNewGeometry")
    blend = nodes.new("ShaderNodeMix")
    blend.data_type = "VECTOR"
    blend.inputs["Factor"].default_value = 0.7
    links.new(geometry.outputs["Normal"], blend.inputs["A"])
    links.new(to_world.outputs["Vector"], blend.inputs["B"])
    normal = nodes.new("ShaderNodeVectorMath")
    normal.operation = "NORMALIZE"
    links.new(blend.outputs["Result"], normal.inputs[0])
    bsdf = nodes.new("ShaderNodeBsdfPrincipled")
    bsdf.inputs["Roughness"].default_value = 0.7
    bsdf.inputs["Specular IOR Level"].default_value = 0.3
    links.new(hsv.outputs["Color"], bsdf.inputs["Base Color"])
    links.new(normal.outputs[0], bsdf.inputs["Normal"])
    glow = nodes.new("ShaderNodeBsdfTranslucent")
    links.new(hsv.outputs["Color"], glow.inputs["Color"])
    links.new(normal.outputs[0], glow.inputs["Normal"])
    leaf = nodes.new("ShaderNodeMixShader")
    leaf.inputs["Fac"].default_value = 0.3
    links.new(bsdf.outputs["BSDF"], leaf.inputs[1])
    links.new(glow.outputs["BSDF"], leaf.inputs[2])
    cut = nodes.new("ShaderNodeMixShader")   # alpha cut-out: transparent between the leaves
    links.new(tex.outputs["Alpha"], cut.inputs["Fac"])
    links.new(nodes.new("ShaderNodeBsdfTransparent").outputs["BSDF"], cut.inputs[1])
    links.new(leaf.outputs["Shader"], cut.inputs[2])
    links.new(cut.outputs["Shader"], out.inputs["Surface"])
    if hasattr(m, "surface_render_method"):
        m.surface_render_method = "DITHERED"
    if hasattr(m, "use_transparent_shadow"):
        m.use_transparent_shadow = True
    m.diffuse_color = (*LEAF[species], 1)
    return m


class Tree:
    """One model: a bmesh with faces tagged bark (0) or leaves (1)."""

    def __init__(self, seed):
        self.bm = bmesh.new()
        self.uv = self.bm.loops.layers.uv.verify()
        self.rng = random.Random(seed)
        self.seed = seed
        self.leaves = []    # (vert, clump centre) for the rounded normals
        self.clumps = []    # (centre, radius)

    def _tag(self, verts, index):
        for f in {f for v in verts for f in v.link_faces}:
            f.material_index = index

    def limb(self, a, b, r0, r1, sides=8):
        a, b = Vector(a), Vector(b)
        d = b-a
        rot = d.normalized().to_track_quat("Z", "Y").to_matrix().to_4x4()
        out = bmesh.ops.create_cone(self.bm, cap_ends=True, segments=sides, radius1=r0, radius2=r1, depth=d.length,
                                    matrix=Matrix.Translation((a+b)/2) @ rot)
        self._tag(out["verts"], 0)

    def clump(self, centre, radius, squash=1.0, cards=None, size=0.95):
        """A leaf clump as cards scattered through an ellipsoid, each facing roughly outward, twigs pointing out."""
        c = Vector(centre)
        self.clumps.append((c, radius))
        count = cards or max(6, int(round(radius*3.2)))
        for _ in range(count):
            while True:
                d = Vector((self.rng.uniform(-1, 1), self.rng.uniform(-1, 1), self.rng.uniform(-1, 1)))
                if d.length <= 1:
                    break
            p = c+Vector((d.x, d.y, d.z*squash))*radius*0.6
            rand = Vector((self.rng.gauss(0, 1), self.rng.gauss(0, 1), self.rng.gauss(0, 1))).normalized()
            out = (p-c).normalized() if (p-c).length > 1e-3 else rand
            n = (out*0.6+rand*0.8).normalized()
            up = out-n*out.dot(n)   # the card's "up" (twig tips) along the outward direction
            up = up.normalized() if up.length > 1e-3 else n.orthogonal().normalized()
            side = n.cross(up)
            span = radius*size*self.rng.uniform(0.8, 1.15)
            flip = self.rng.random() < 0.5
            corners = [p-side*span/2-up*span*0.35, p+side*span/2-up*span*0.35,
                       p+side*span/2+up*span*0.65, p-side*span/2+up*span*0.65]
            verts = [self.bm.verts.new(q) for q in corners]
            face = self.bm.faces.new(verts)
            face.material_index = 1
            for loop, (u, v) in zip(face.loops, ((0, 0), (1, 0), (1, 1), (0, 1))):
                loop[self.uv].uv = (1-u if flip else u, v)
            self.leaves += [(v, c) for v in verts]

    def finish(self, name, collection, bark, leaves):
        mesh = bpy.data.meshes.new(name)
        self.bm.normal_update()
        self.bm.verts.index_update()
        weight = sum(r**3 for _, r in self.clumps) or 1.0
        crown = sum((c*r**3 for c, r in self.clumps), Vector())/weight
        rounded = [(0.0, 0.0, 1.0)]*len(self.bm.verts)
        for v, c in self.leaves:   # half towards its clump's surface, half towards the crown's
            rounded[v.index] = tuple(((v.co-c).normalized()*0.5+(v.co-crown).normalized()*0.5).normalized())
        self.bm.to_mesh(mesh)
        self.bm.free()
        mesh.attributes.new("leaf_normal", "FLOAT_VECTOR", "POINT").data.foreach_set("vector", [x for t in rounded for x in t])
        mesh.materials.append(bark)
        mesh.materials.append(leaves)
        obj = bpy.data.objects.new(name, mesh)
        obj.cycles.use_camera_cull = True   # renders skip instances outside the camera view (Simplify > Culling)
        collection.objects.link(obj)
        return len([t for p in mesh.polygons for t in range(len(p.vertices)-2)])


def spread_limbs(t, base, count, length, tilt, r0, clump_r, squash=0.8, sub_clumps=1, droop=0.0):
    """Limbs fanning out from `base` at `tilt` (radians from vertical), a leaf clump at each end (and along it)."""
    for k in range(count):
        a = 2*math.pi*k/count+t.rng.uniform(-0.35, 0.35)
        tl = tilt+t.rng.uniform(-0.15, 0.15)
        L = length*t.rng.uniform(0.85, 1.15)
        end = Vector(base)+Vector((math.sin(tl)*math.cos(a), math.sin(tl)*math.sin(a), math.cos(tl)-droop))*L
        t.limb(base, end, r0, r0*0.35, 6)
        t.clump(end, clump_r*t.rng.uniform(0.85, 1.15), squash)
        for s in range(sub_clumps):
            f = t.rng.uniform(0.5, 0.75)
            mid = Vector(base).lerp(end, f)+Vector((0, 0, clump_r*0.4))
            t.clump(mid, clump_r*0.75, squash)


def white_oak(t, far):
    if far:
        t.limb((0, 0, 0), (0, 0, 9.5), 0.5, 0.25, 4)       # into the crown: no leaves floating off the wood
        for c, r in (((0, 0, 9.5), 8.5), ((4, 2, 8.5), 5.0), ((-4, -2, 9.0), 5.0)):
            t.clump(c, r, 0.7, cards=4, size=1.15)
        return
    t.limb((0, 0, -0.3), (0, 0, 5.5), 0.55, 0.40, 10)
    spread_limbs(t, (0, 0, 5.0), 5, 9.0, 0.95, 0.30, 4.3, squash=0.72, sub_clumps=1)
    t.limb((0, 0, 5.3), (0, 0, 15.0), 0.32, 0.10, 6)          # leader into the top clumps
    t.clump((0, 0, 13.5), 5.2, 0.75)
    t.clump((0, 0, 16.0), 3.6, 0.8)


def sugar_maple(t, far):
    if far:
        t.limb((0, 0, 0), (0, 0, 14.0), 0.4, 0.18, 5)
        t.clump((0, 0, 15.5), 7.0, 1.2, cards=6, size=1.15)
        return
    t.limb((0, 0, -0.3), (0, 0, 7.0), 0.42, 0.28, 10)
    t.limb((0, 0, 6.8), (0, 0, 17.5), 0.27, 0.08, 6)          # leader into the stacked clumps
    spread_limbs(t, (0, 0, 4.5), 6, 7.5, 0.48, 0.22, 3.4, squash=1.0, sub_clumps=1)
    for z, r in ((11.5, 5.2), (15.0, 4.6), (18.5, 3.2)):
        t.clump((t.rng.uniform(-0.6, 0.6), t.rng.uniform(-0.6, 0.6), z), r, 1.0)


def eastern_red_cedar(t, far):
    if far:
        t.limb((0, 0, 0), (0, 0, 9.0), 0.2, 0.04, 4)
        for z, r in ((2.6, 2.1), (5.0, 1.6), (7.4, 1.0), (9.2, 0.6)):
            t.clump((0, 0, z), r, 1.2, cards=3, size=1.6)
        return
    t.limb((0, 0, -0.2), (0, 0, 9.3), 0.20, 0.03, 8)          # up to the tip clump
    for z, r in ((2.0, 2.1), (3.6, 1.9), (5.1, 1.55), (6.5, 1.2), (7.8, 0.85), (8.9, 0.5)):
        t.clump((t.rng.uniform(-0.15, 0.15), t.rng.uniform(-0.15, 0.15), z), r, 1.15, cards=int(r*14), size=1.25)
    t.clump((0, 0, 9.5), 0.5, 1.4, cards=3, size=1.4)


def american_sycamore(t, far):
    lean = Vector((0.6, 0.2, 0))
    if far:
        t.limb((0, 0, 0), lean+Vector((0, 0, 17)), 0.6, 0.25, 5)
        for c, r in (((1, 0, 18), 7.0), ((-3, 2, 15), 4.5), ((4, -2, 21), 4.0)):
            t.clump(c, r, 0.9, cards=4, size=1.15)
        return
    top = lean+Vector((0, 0, 9.0))
    t.limb((0, 0, -0.3), top, 0.62, 0.45, 10)
    for k, (a, tl, L) in enumerate(((0.3, 0.35, 12.0), (2.0, 0.6, 9.5), (3.4, 0.5, 10.5), (5.0, 0.7, 8.5))):
        end = top+Vector((math.sin(tl)*math.cos(a), math.sin(tl)*math.sin(a), math.cos(tl)))*L
        t.limb(top, end, 0.32, 0.12, 7)
        t.clump(end, t.rng.uniform(3.4, 4.2), 0.85)
        t.clump(top.lerp(end, 0.6)+Vector((0.8, 0.4, 0.6)), 2.6, 0.85)
    t.limb(top, top+Vector((0.5, 0, 12.5)), 0.4, 0.12, 6)       # leader into the top clump
    t.clump(top+Vector((0.5, 0, 14.0)), 3.2, 0.9)


def flowering_dogwood(t, far):
    if far:
        t.limb((0, 0, 0), (0, 0, 4.4), 0.14, 0.06, 5)
        t.clump((0, 0, 4.6), 3.6, 0.55, cards=5, size=1.15)
        return
    t.limb((0, 0, -0.2), (0, 0, 1.6), 0.14, 0.11, 8)
    spread_limbs(t, (0, 0, 1.5), 4, 2.8, 0.9, 0.08, 1.6, squash=0.45, sub_clumps=0)
    t.limb((0, 0, 1.5), (0, 0, 5.8), 0.1, 0.03, 5)            # leader into the upper tiers
    for z, r, spread in ((3.4, 2.0, 1.4), (4.9, 1.8, 0.9), (6.2, 1.2, 0.3)):
        for k in range(3 if spread > 0.5 else 1):
            a = 2*math.pi*k/3+t.rng.uniform(-0.4, 0.4)
            t.clump((spread*math.cos(a), spread*math.sin(a), z), r, 0.45)


BUILD = {"white_oak": (white_oak, 20.0), "sugar_maple": (sugar_maple, 22.0), "eastern_red_cedar": (eastern_red_cedar, 10.0),
         "american_sycamore": (american_sycamore, 27.0), "flowering_dogwood": (flowering_dogwood, 7.0)}

bpy.ops.wm.read_factory_settings(use_empty=True)
OUT.parent.mkdir(parents=True, exist_ok=True)
bpy.ops.wm.save_as_mainfile(filepath=str(OUT))   # saved first, so the leaf textures are referenced relative to it
scene = bpy.context.scene
bark = material("Tree - bark", (0.055, 0.045, 0.038), 0.92)
sycamore_bark = material("Tree - sycamore bark", (0.32, 0.30, 0.25), 0.85, mottled=(0.78, 0.77, 0.72))
parents = {}
for lod in ("medium", "far"):
    parents[lod] = bpy.data.collections.new(f"MO native trees - {lod}")
    scene.collection.children.link(parents[lod])
summary = []
for index, species in enumerate(SPECIES):
    build, height = BUILD[species]
    leaves = leaf_material(f"Tree - {NAMES[species].lower()} leaves", species)
    for lod in ("medium", "far"):
        collection = bpy.data.collections.new(f"{NAMES[species]} {lod}")
        parents[lod].children.link(collection)
        collection["species"], collection["species_index"], collection["height_m"] = species, index, height
        tree = Tree(1000+index)
        build(tree, lod == "far")
        tris = tree.finish(f"{NAMES[species]} [{lod}]", collection,
                           sycamore_bark if species == "american_sycamore" else bark, leaves)
        top = max(v.co.z for v in collection.objects[0].data.vertices)
        summary.append(f"{NAMES[species]} {lod}: {tris} triangles, top {top:.1f} m")
        collection["source"] = ("Procedural native-tree model (build_vegetation_assets_blender.py), proportions from "
                                "typical mature Missouri specimens.")
bpy.ops.wm.save_as_mainfile(filepath=str(OUT), compress=True, relative_remap=True)
print("SAVED", OUT, *summary, sep="\n  ", flush=True)
