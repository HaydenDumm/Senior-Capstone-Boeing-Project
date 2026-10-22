"""Rebuild an airfield scene's buildings as simple architectural models with a shared material kit, in place.

Run: blender --background blender/<ICAO>/<ICAO>.blend --python apply_building_models_blender.py -- <ICAO> [--preview DIR]
Run after apply_building_textures_blender.py, which picks each building's style and its facade/roof textures.
Every model is rebuilt from the original OSM footprint in _working/terrain/<ICAO>/<ICAO>_scene_additions.json and
the building's current height_metres, so re-running is safe (re-run it after apply_building_heights_blender.py).
  house       Footprints filling >= 75 % of their minimum rectangle become that rectangle: walls up to the eaves and a
              gable or hip roof (22-32 degrees); height_metres is the ridge. Windows are painted on every wall by the
              wall material (two rows when two storeys tall), never modelled. Walls are painted lap siding, red brick
              or stucco; roofs asphalt shingles. Irregular houses keep their footprint, flat-roofed.
  commercial, brick, office   Footprint walls (their facade texture), a parapet and rooftop HVAC units.
  warehouse, industrial       A low parapet, rooftop units and loading-dock doors along the longest wall.
  hangar      Rectangular hangars get an 8 degree gable roof and a large door on one gable end.
  roof, carport (OSM building type) Open roofs: a 0.3 m roof slab on posts at the footprint's corners, no walls.
  glass (terminals), tower and parking structures are left as they are.
Level of detail: only buildings on the airport (category "airport") get roof overhangs, front doors, chimneys,
parapets, rooftop units and dock doors. Everything else is seen only from the air, where those details can't be
told apart, so it stays low-poly: house walls plus a plain roof (about 20 triangles), other buildings their
extruded footprint.
Roofs vary per building too: metal roofs (hangars, warehouses, industrial, canopies) take one of eight colours
measured from the 1H0 reference photos (references/K1H0: dark grey to near-white galvanised, one tan, one rust
brown), flat roofs are white, grey or black membrane or gravel ballast, shingles one of eleven colours; each also gets
a little brightness jitter and faint weathering streaks down the slope.
Flat roofs on the airport are darker grey than their walls (from references/KSTL/kstl_birds_eye.png), including the
roofs of terminals and concourses, which otherwise keep their own models.
Colours vary per building from small palettes, so streets don't look cloned: each model carries a face attribute
'building_random' (stable per OSM id) that the kit materials read, so it survives merge_buildings_blender.py. Shapes vary
by a stable hash of the OSM id. Kit materials are named "Kit - ..."; image ones use the CC0 textures in
blender/textures/ambientcg. UV map 'Building metres' follows apply_building_textures_blender.py: metres divided by
the material's tile_metres, walls u along the wall and v up, roofs in the roof plane. Backs the .blend up first.
"""
import hashlib
import json
import math
import random
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path

import bmesh
import bpy
import numpy as np
from mathutils import Vector
from mathutils.geometry import intersect_point_tri_2d

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from airfield import PROJECT, parse_args  # noqa: E402

args, field = parse_args(__doc__, lambda p: p.add_argument("--preview", help="Render the scene cameras into this folder"))
path = Path(bpy.data.filepath)
assert path.name == f"{field.icao}.blend", f"Open blender/{field.icao}/{field.icao}.blend, not {path.name}"
LIBRARY = PROJECT / "blender/textures/ambientcg"
UV = "Building metres"
OPENINGS = "Openings"
RANDOM = "building_random"
Z = Vector((0, 0, 1))
FLAT = {"commercial":0.9, "brick":0.9, "office":1.0, "warehouse":0.6, "industrial":0.6, "house":0.4, "hangar":0.4}
records = {(b["osm_id"], b["part"]):b for b in
           json.loads(field.working("scene_additions.json").read_text(encoding="utf-8"))["buildings"]}

original_time = path.stat().st_mtime_ns
backup = path.parent / "backups" / f"{field.icao}_before_models_{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}.blend"
backup.parent.mkdir(exist_ok=True)
assert not backup.exists()
shutil.copy2(path, backup)


# ---- Material kit
def image(file, colour=True):
    loaded = bpy.data.images.load(str(file), check_existing=True)
    loaded.filepath = bpy.path.relpath(str(file))
    if not colour:
        loaded.colorspace_settings.name = "Non-Color"
    return loaded


def new_material(name, tile=1.0):
    existing = bpy.data.materials.get(name)
    if existing:
        bpy.data.materials.remove(existing)  # rebuild so changes to this script take effect
    mat = bpy.data.materials.new(name)
    mat.use_nodes = True
    mat["tile_metres"] = tile
    nodes, links = mat.node_tree.nodes, mat.node_tree.links
    return mat, nodes, links, nodes.get("Principled BSDF")


def palette(nodes, links, colours, salt):
    """Per-building colour: the 'building_random' attribute, scrambled by `salt`, picks one of `colours`."""
    info = nodes.new("ShaderNodeAttribute")
    info.attribute_name = RANDOM
    scramble = nodes.new("ShaderNodeMath")
    scramble.operation = "MULTIPLY"
    scramble.inputs[1].default_value = salt
    links.new(info.outputs["Fac"], scramble.inputs[0])
    wrap = nodes.new("ShaderNodeMath")
    wrap.operation = "FRACT"
    links.new(scramble.outputs[0], wrap.inputs[0])
    ramp = nodes.new("ShaderNodeValToRGB")
    ramp.color_ramp.interpolation = "CONSTANT"
    elements = ramp.color_ramp.elements
    elements.remove(elements[1])   # stops re-sort when moved, so add each at its final position instead
    elements[0].position = 0.0
    elements[0].color = (*colours[0], 1)
    for i, colour in enumerate(colours[1:], start=1):
        elements.new(i/len(colours)).color = (*colour, 1)
    links.new(wrap.outputs[0], ramp.inputs["Fac"])
    return ramp


def uv_parts(nodes, links):
    uv = nodes.new("ShaderNodeUVMap")
    uv.uv_map = UV
    split = nodes.new("ShaderNodeSeparateXYZ")
    links.new(uv.outputs["UV"], split.inputs["Vector"])
    return uv, split


def math_node(nodes, links, operation, a, b=None):
    node = nodes.new("ShaderNodeMath")
    node.operation = operation
    for i, value in enumerate((a, b)):
        if value is None:
            continue
        if isinstance(value, (int, float)):
            node.inputs[i].default_value = value
        else:
            links.new(value, node.inputs[i])
    return node.outputs[0]


def bands(nodes, links, coordinate, spacing, strength, distance, shader):
    """Repeating ridges every `spacing` metres along `coordinate`, as a bump (siding boards, door ribs)."""
    ramp = math_node(nodes, links, "FRACT", math_node(nodes, links, "DIVIDE", coordinate, spacing))
    bump = nodes.new("ShaderNodeBump")
    bump.inputs["Strength"].default_value = strength
    bump.inputs["Distance"].default_value = distance
    links.new(ramp, bump.inputs["Height"])
    links.new(bump.outputs["Normal"], shader.inputs["Normal"])
    return ramp


def siding():
    mat, nodes, links, shader = new_material("Kit - painted lap siding")
    _, split = uv_parts(nodes, links)
    colour = palette(nodes, links, [(0.80, 0.78, 0.72), (0.62, 0.60, 0.52), (0.42, 0.47, 0.50), (0.70, 0.64, 0.46),
                                    (0.36, 0.42, 0.36), (0.83, 0.82, 0.80), (0.55, 0.45, 0.35)], 1.0)
    board = bands(nodes, links, split.outputs["Y"], 0.18, 0.35, 0.02, shader)
    # Darken the shadow line under each board's lip.
    shade = nodes.new("ShaderNodeMapRange")
    shade.inputs["From Max"].default_value = 0.15
    shade.inputs["To Min"].default_value = 0.6
    links.new(board, shade.inputs["Value"])
    mix = nodes.new("ShaderNodeMixRGB")
    mix.blend_type = "MULTIPLY"
    mix.inputs["Fac"].default_value = 1.0
    links.new(colour.outputs["Color"], mix.inputs["Color1"])
    links.new(shade.outputs["Result"], mix.inputs["Color2"])
    links.new(mix.outputs["Color"], shader.inputs["Base Color"])
    shader.inputs["Roughness"].default_value = 0.55
    mat["source"] = "Procedural lap siding, 0.18 m boards; colour per building"
    return mat


def weathered(nodes, links, colour, uv, salt, jitter=0.12, streaks=0.15):
    """Per-building brightness jitter (+-`jitter`) and faint streaks running down the roof slope (UV v)."""
    info = nodes.new("ShaderNodeAttribute")
    info.attribute_name = RANDOM
    pick = math_node(nodes, links, "FRACT", math_node(nodes, links, "MULTIPLY", info.outputs["Fac"], salt))
    bright = nodes.new("ShaderNodeMapRange")
    bright.inputs["To Min"].default_value = 1-jitter
    bright.inputs["To Max"].default_value = 1+jitter
    links.new(pick, bright.inputs["Value"])
    stretch = nodes.new("ShaderNodeMapping")
    stretch.inputs["Scale"].default_value = (2.0, 0.12, 1.0)   # long along the slope, narrow across it
    links.new(uv.outputs["UV"], stretch.inputs["Vector"])
    streak = nodes.new("ShaderNodeTexNoise")
    streak.inputs["Detail"].default_value = 3.0
    links.new(stretch.outputs["Vector"], streak.inputs["Vector"])
    stain = nodes.new("ShaderNodeMapRange")
    stain.inputs["From Min"].default_value = 0.45
    stain.inputs["From Max"].default_value = 0.7
    stain.inputs["To Min"].default_value = 1.0
    stain.inputs["To Max"].default_value = 1-streaks
    links.new(streak.outputs["Fac"], stain.inputs["Value"])
    value = nodes.new("ShaderNodeHueSaturation")
    links.new(math_node(nodes, links, "MULTIPLY", bright.outputs["Result"], stain.outputs["Result"]), value.inputs["Value"])
    links.new(colour, value.inputs["Color"])
    return value.outputs["Color"]


def detailed_roof(name, texture, tile, mean, colours, salt, roughness, metallic=0.0, normal=True):
    """A roof whose colour comes from `colours` per building, with the ambientCG texture (divided by its average,
    `mean`) adding half its light and dark detail, weathering, and the texture's normal map."""
    mat, nodes, links, shader = new_material(name, tile)
    uv = nodes.new("ShaderNodeUVMap")
    uv.uv_map = UV
    folder = LIBRARY / texture
    base = nodes.new("ShaderNodeTexImage")
    base.image = image(next(folder.glob("*_Color.jpg")))
    links.new(uv.outputs["UV"], base.inputs["Vector"])
    relative = nodes.new("ShaderNodeVectorMath")
    relative.operation = "SCALE"
    relative.inputs["Scale"].default_value = 1/mean
    links.new(base.outputs["Color"], relative.inputs[0])
    detail = nodes.new("ShaderNodeMixRGB")
    detail.inputs["Fac"].default_value = 0.5
    detail.inputs["Color1"].default_value = (1, 1, 1, 1)
    links.new(relative.outputs["Vector"], detail.inputs["Color2"])
    tinted = nodes.new("ShaderNodeMixRGB")
    tinted.blend_type = "MULTIPLY"
    tinted.inputs["Fac"].default_value = 1.0
    links.new(palette(nodes, links, colours, salt).outputs["Color"], tinted.inputs["Color1"])
    links.new(detail.outputs["Color"], tinted.inputs["Color2"])
    links.new(weathered(nodes, links, tinted.outputs["Color"], uv, salt*1.7), shader.inputs["Base Color"])
    shader.inputs["Roughness"].default_value = roughness
    shader.inputs["Metallic"].default_value = metallic
    if normal:
        node = nodes.new("ShaderNodeTexImage")
        node.image = image(next(folder.glob("*_NormalGL.jpg")), False)
        links.new(uv.outputs["UV"], node.inputs["Vector"])
        normal_map = nodes.new("ShaderNodeNormalMap")
        normal_map.uv_map = UV
        links.new(node.outputs["Color"], normal_map.inputs["Color"])
        links.new(normal_map.outputs["Normal"], shader.inputs["Normal"])
    mat["source"] = f"ambientCG {texture} (CC0 1.0), colour per building: https://ambientcg.com/view?id={texture}"
    return mat


def metal_roof():
    # Linear colours of the roof clusters in references/K1H0 (far_out_view.png, fly_in.png), haze removed, plus the
    # tan and rust-brown roofs that appear among the T-hangars.
    return detailed_roof("Kit - metal roof (CC0 CorrugatedSteel005)", "CorrugatedSteel005", 1.5, 0.26,
                         [(0.11, 0.125, 0.13), (0.16, 0.18, 0.185), (0.20, 0.225, 0.235), (0.30, 0.33, 0.34),
                          (0.42, 0.45, 0.47), (0.55, 0.58, 0.59), (0.40, 0.33, 0.22), (0.15, 0.11, 0.08)],
                         2.3, 0.45, 0.35)


def airport_roof():
    # Flat airport roofs are darker than their walls: dark greys measured on the terminal and concourse roofs in
    # references/KSTL/kstl_birds_eye.png (linear 0.11-0.19).
    return detailed_roof("Kit - airport flat roof (CC0 Gravel023)", "Gravel023", 2.0, 0.68,
                         [(0.11, 0.12, 0.135), (0.14, 0.15, 0.16), (0.165, 0.17, 0.175), (0.18, 0.19, 0.19),
                          (0.125, 0.13, 0.13)], 5.3, 0.85, normal=False)


def flat_roof():
    # White and grey membrane, black rubber, grey and tan gravel ballast.
    return detailed_roof("Kit - flat roof (CC0 Gravel023)", "Gravel023", 2.0, 0.68,
                         [(0.62, 0.62, 0.6), (0.38, 0.38, 0.37), (0.035, 0.035, 0.035), (0.22, 0.22, 0.21),
                          (0.30, 0.27, 0.22), (0.5, 0.5, 0.48)], 4.1, 0.9, normal=False)


def shingles():
    mat, nodes, links, shader = new_material("Kit - asphalt shingles")
    uv, _ = uv_parts(nodes, links)
    colour = palette(nodes, links, [(0.10, 0.10, 0.10), (0.22, 0.22, 0.21), (0.20, 0.15, 0.11), (0.16, 0.18, 0.20),
                                    (0.28, 0.27, 0.25), (0.14, 0.12, 0.10), (0.30, 0.29, 0.27), (0.24, 0.16, 0.10),
                                    (0.07, 0.07, 0.075), (0.20, 0.21, 0.18), (0.27, 0.12, 0.08)], 3.7)
    darker = nodes.new("ShaderNodeHueSaturation")
    darker.inputs["Value"].default_value = 0.75
    links.new(colour.outputs["Color"], darker.inputs["Color"])
    brick = nodes.new("ShaderNodeTexBrick")
    brick.offset = 0.5
    brick.inputs["Scale"].default_value = 1.0
    brick.inputs["Brick Width"].default_value = 0.33
    brick.inputs["Row Height"].default_value = 0.14
    brick.inputs["Mortar Size"].default_value = 0.006
    brick.inputs["Bias"].default_value = 0.0
    brick.inputs["Mortar"].default_value = (0.03, 0.03, 0.03, 1)
    links.new(uv.outputs["UV"], brick.inputs["Vector"])
    links.new(colour.outputs["Color"], brick.inputs["Color1"])
    links.new(darker.outputs["Color"], brick.inputs["Color2"])
    links.new(weathered(nodes, links, brick.outputs["Color"], uv, 6.1), shader.inputs["Base Color"])
    bump = nodes.new("ShaderNodeBump")
    bump.inputs["Strength"].default_value = 0.4
    bump.inputs["Distance"].default_value = 0.01
    links.new(brick.outputs["Fac"], bump.inputs["Height"])
    links.new(bump.outputs["Normal"], shader.inputs["Normal"])
    shader.inputs["Roughness"].default_value = 0.85
    mat["source"] = "Procedural asphalt shingles, 0.33 x 0.14 m tabs; colour per building"
    return mat


def textured(name, texture, tile, aspect=1.0, tints=None):
    """ambientCG image material. `aspect` = tile width / height (Bricks085 is 2.4 x 1.2 m); `tints` multiply the colour."""
    mat, nodes, links, shader = new_material(name, tile)
    uv = nodes.new("ShaderNodeUVMap")
    uv.uv_map = UV
    scale = nodes.new("ShaderNodeMapping")
    scale.inputs["Scale"].default_value = (1, aspect, 1)
    links.new(uv.outputs["UV"], scale.inputs["Vector"])
    folder = LIBRARY / texture
    maps = {}
    for kind in ("Color", "NormalGL", "Roughness"):
        node = nodes.new("ShaderNodeTexImage")
        node.image = image(next(folder.glob(f"*_{kind}.jpg")), kind == "Color")
        links.new(scale.outputs["Vector"], node.inputs["Vector"])
        maps[kind] = node
    colour = maps["Color"].outputs["Color"]
    if tints:
        tint = nodes.new("ShaderNodeMixRGB")
        tint.blend_type = "MULTIPLY"
        tint.inputs["Fac"].default_value = 1.0
        links.new(colour, tint.inputs["Color1"])
        links.new(palette(nodes, links, tints, 5.3).outputs["Color"], tint.inputs["Color2"])
        colour = tint.outputs["Color"]
    links.new(colour, shader.inputs["Base Color"])
    links.new(maps["Roughness"].outputs["Color"], shader.inputs["Roughness"])
    normal = nodes.new("ShaderNodeNormalMap")
    normal.uv_map = UV
    links.new(maps["NormalGL"].outputs["Color"], normal.inputs["Color"])
    links.new(normal.outputs["Normal"], shader.inputs["Normal"])
    mat["source"] = f"ambientCG {texture} (CC0 1.0): https://ambientcg.com/view?id={texture}"
    return mat


def add_windows(mat):
    """Paint framed windows onto a wall material where the 'Openings' UV map puts them: u counts window bays along
    the wall (a 1 m window centred in each ~3.2 m bay), v is metres above the floor (rows at 0.9-2.2 m and 3.9-5.2 m).
    Faces without bays have v far below the floor, so nothing is drawn there."""
    nodes, links = mat.node_tree.nodes, mat.node_tree.links
    shader = nodes.get("Principled BSDF")
    uv = nodes.new("ShaderNodeUVMap")
    uv.uv_map = OPENINGS
    split = nodes.new("ShaderNodeSeparateXYZ")
    links.new(uv.outputs["UV"], split.inputs["Vector"])

    def m(operation, a, b=None):
        return math_node(nodes, links, operation, a, b)

    x = m("DIVIDE", m("SUBTRACT", m("FRACT", split.outputs["X"]), 0.34), 0.32)
    above = m("SUBTRACT", split.outputs["Y"], 0.9)
    y = m("DIVIDE", m("FLOORED_MODULO", above, 3.0), 1.3)
    inside = m("MULTIPLY", m("MULTIPLY", m("GREATER_THAN", x, 0.0), m("LESS_THAN", x, 1.0)),
               m("MULTIPLY", m("LESS_THAN", y, 1.0), m("MULTIPLY", m("GREATER_THAN", above, 0.0), m("LESS_THAN", above, 6.0))))
    frame = None
    for coordinate, centre in ((x, 0.5), (y, 0.55)):
        border = m("LESS_THAN", m("MINIMUM", coordinate, m("SUBTRACT", 1.0, coordinate)), 0.08)
        muntin = m("LESS_THAN", m("ABSOLUTE", m("SUBTRACT", coordinate, centre)), 0.025)
        either = m("MAXIMUM", border, muntin)
        frame = either if frame is None else m("MAXIMUM", frame, either)
    pane = nodes.new("ShaderNodeMixRGB")
    pane.inputs["Color1"].default_value = (0.025, 0.035, 0.045, 1)
    pane.inputs["Color2"].default_value = (0.82, 0.82, 0.80, 1)
    links.new(frame, pane.inputs["Fac"])
    wall = next(link.from_socket for link in links if link.to_socket == shader.inputs["Base Color"])
    colour = nodes.new("ShaderNodeMixRGB")
    links.new(inside, colour.inputs["Fac"])
    links.new(wall, colour.inputs["Color1"])
    links.new(pane.outputs["Color"], colour.inputs["Color2"])
    links.new(colour.outputs["Color"], shader.inputs["Base Color"])
    rough = next((link.from_socket for link in links if link.to_socket == shader.inputs["Roughness"]), None)
    base = rough if rough is not None else shader.inputs["Roughness"].default_value
    pane_rough = m("ADD", 0.05, m("MULTIPLY", frame, 0.45))
    links.new(m("ADD", base, m("MULTIPLY", inside, m("SUBTRACT", pane_rough, base))), shader.inputs["Roughness"])
    mat["windows"] = "Painted from the 'Openings' UV map (apply_building_models_blender.py)"
    return mat


def plain(name, colour, roughness, metallic=0.0, colours=None):
    mat, nodes, links, shader = new_material(name)
    if colours:
        links.new(palette(nodes, links, colours, 7.9).outputs["Color"], shader.inputs["Base Color"])
    else:
        shader.inputs["Base Color"].default_value = (*colour, 1)
    shader.inputs["Roughness"].default_value = roughness
    shader.inputs["Metallic"].default_value = metallic
    mat.diffuse_color = (*colour, 1)
    return mat, nodes, links, shader


def ribbed(name, colour, axis, spacing, metallic):
    """Sectional or corrugated door: ribs every `spacing` m across `axis` of the wall UV."""
    mat, nodes, links, shader = plain(name, colour, 0.45, metallic)
    _, split = uv_parts(nodes, links)
    bands(nodes, links, split.outputs[axis], spacing, 0.5, 0.03, shader)
    return mat


KIT = {
    "siding":add_windows(siding()),
    "brick":add_windows(textured("Kit - red brick (CC0 Bricks085)", "Bricks085", 2.4, aspect=2.0)),
    "stucco":add_windows(textured("Kit - stucco (CC0 PaintedPlaster017)", "PaintedPlaster017", 2.0,
                                  tints=[(1.0, 0.95, 0.85), (0.92, 0.86, 0.74), (0.85, 0.85, 0.82), (1.0, 0.97, 0.80)])),
    "shingles":shingles(),
    "metal roof":metal_roof(),
    "flat roof":flat_roof(),
    "airport roof":airport_roof(),
    "trim":plain("Kit - white trim", (0.80, 0.80, 0.77), 0.5)[0],
    "door":plain("Kit - front door", (0.30, 0.06, 0.05), 0.4, colours=[
        (0.30, 0.06, 0.05), (0.05, 0.08, 0.18), (0.80, 0.80, 0.77), (0.20, 0.12, 0.07), (0.06, 0.15, 0.08)])[0],
    "metal":plain("Kit - galvanised metal", (0.50, 0.51, 0.52), 0.35, metallic=0.7)[0],
    "cap":plain("Kit - parapet coping", (0.45, 0.45, 0.43), 0.7)[0],
    "dock":ribbed("Kit - loading-dock door", (0.62, 0.64, 0.66), "Y", 0.5, 0.3),
    "hangar door":ribbed("Kit - hangar door", (0.42, 0.46, 0.50), "X", 0.3, 0.5),
}
for mat in KIT.values():
    mat["kit"] = True


# ---- Geometry
def rng_for(obj):
    return random.Random(int(hashlib.md5(str(obj["osm_id"]).encode()).hexdigest()[:8], 16)+int(obj.get("part", 0)))


class Model:
    """A bmesh plus a part name per face and the window bays of each house wall."""
    def __init__(self):
        self.bm = bmesh.new()
        self.parts = {}
        self.openings = {}   # wall face -> (start, unit vector along the wall, bay length)

    def box(self, centre, a, b, half, parts):
        """Box on orthonormal axes a, b, c = a x b with half sizes `half`; parts = (sides, +b face)."""
        c = a.cross(b)
        corner =[centre+a*sa*half[0]+b*sb*half[1]+c*sc*half[2] for sa in (-1, 1) for sb in (-1, 1) for sc in (-1, 1)]
        verts = [self.bm.verts.new(p) for p in corner]
        quads = [(0, 1, 3, 2), (4, 6, 7, 5), (0, 4, 5, 1), (2, 3, 7, 6), (0, 2, 6, 4), (1, 5, 7, 3)]
        for quad in quads:
            face = self.bm.faces.new([verts[i] for i in quad])
            self.parts[face] = parts[1] if quad == (2, 3, 7, 6) else parts[0]

    def prism(self, bottom, top, part_sides, part_bottom, part_top):
        """Closed solid between two rings with the same vertex count (top may repeat points for a ridge or apex)."""
        shared = []
        def vert(p):
            for v in shared:
                if (v.co-p).length < 1e-6:
                    return v
            shared.append(self.bm.verts.new(p))
            return shared[-1]
        lower, upper = [vert(p) for p in bottom], [vert(p) for p in top]
        def add(loop, part):
            loop = list(dict.fromkeys(loop))
            if len(loop) >= 3:
                face = self.bm.faces.new(loop)
                self.parts[face] = part
                return face
            return None
        sides = [add([lower[i], lower[(i+1) % len(lower)], upper[(i+1) % len(lower)], upper[i]], part_sides)
                 for i in range(len(lower))]
        add(lower, part_bottom)
        add(upper, part_top)
        return sides


def footprint(record):
    """Footprint vertices (xy, local), roof triangles and boundary edges from the scene_additions record."""
    xy = np.asarray(record["vertices"])[:, :2]
    count = len(xy)//2
    roof = [[i-count for i in f] for f in record["faces"][record["roof_start"]:record["roof_start"]+record["roof_count"]]]
    edges = [(f[0], f[1]) for f in record["faces"][:record["roof_start"]]]   # wall quads [i, j, count+j, count+i]
    return xy[:count], roof, edges, float(np.asarray(record["vertices"])[:, 2].min())


def min_rectangle(points):
    """Minimum-area rectangle of the convex hull: (area, centre, long axis, short axis, half long, half short)."""
    pts = sorted(set(map(tuple, np.round(points, 6))))
    def half(seq):
        out = []
        for p in seq:
            while len(out) >= 2 and (out[-1][0]-out[-2][0])*(p[1]-out[-2][1])-(out[-1][1]-out[-2][1])*(p[0]-out[-2][0]) <= 0:
                out.pop()
            out.append(p)
        return out
    hull = np.array(half(pts)[:-1]+half(pts[::-1])[:-1])
    best = None
    for a, b in zip(hull, np.roll(hull, -1, axis=0)):
        axis = (b-a)/np.linalg.norm(b-a)
        normal = np.array([-axis[1], axis[0]])
        u, v = hull@axis, hull@normal
        area = (u.max()-u.min())*(v.max()-v.min())
        if best is None or area < best[0]:
            best = (area, axis*(u.max()+u.min())/2+normal*(v.max()+v.min())/2, axis, normal,
                    (u.max()-u.min())/2, (v.max()-v.min())/2)
    area, centre, axis, normal, hu, hv = best
    if hv > hu:
        axis, normal, hu, hv = normal, -axis, hv, hu
    return area, centre, axis, normal, hu, hv


def roof_area(xy, roof):
    return sum(abs(np.cross(xy[b]-xy[a], xy[c]-xy[a]))/2 for a, b, c in roof)


def inside(xy, roof, point, margin):
    """Point and a ring of points `margin` around it all lie on the footprint."""
    probes = [point]+[point+margin*np.array([math.cos(t), math.sin(t)]) for t in np.linspace(0, 2*math.pi, 8, endpoint=False)]
    return all(any(intersect_point_tri_2d(Vector(p), *(Vector(xy[i]) for i in tri)) for tri in roof) for p in probes)


def wall_openings(model, face, start, end, outward, door):
    """Window bays ~3.2 m wide along a house wall (painted by the wall material); the front wall also gets a door."""
    along = Vector((*(end-start), 0))
    length = along.length
    if length < 2.5:
        return
    along.normalize()
    bays = max(1, int(length // 3.2))
    model.openings[face] = (Vector((*start, 0)), along, length/bays)
    if door:
        # The door covers the ground-floor window painted in the middle bay.
        out = Vector((*outward, 0))
        centre = Vector((*start, 0))+along*(length*(bays//2+0.5)/bays)
        model.box(centre+out*0.03+Z*1.13, along, out, (0.55, 0.05, 1.13), ("trim", "door"))


def house(model, obj, record, rng):
    xy, roof, _, bottom = footprint(record)
    area, centre, axis, normal, hu, hv = min_rectangle(xy)
    if roof_area(xy, roof)/area < 0.75 or hv < 1.5:
        return False
    pitch = math.radians(rng.choice((22, 27, 32)))
    hip = rng.random() < 0.4 and hu/hv < 2.2
    rise = hv*math.tan(pitch)
    ridge = float(obj["height_metres"])
    eave = max(2.6, ridge-rise)
    ridge = eave+rise
    c, a, b = Vector((*centre, 0)), Vector((*axis, 0)), Vector((*normal, 0))
    corners = [c+a*su*hu+b*sv*hv for su, sv in ((-1, -1), (1, -1), (1, 1), (-1, 1))]
    walls = model.prism([p+Z*bottom for p in corners], [p+Z*eave for p in corners], "wall", "wall", "wall")
    detailed = on_airport(obj)
    over, gable_over, thick = 0.45, 0.3, 0.15
    drop = over*math.tan(pitch)
    HV = hv+over
    if not detailed:
        # Seen only from the air: one closed roof solid on the wall top, no overhang, door or chimney.
        ridge_half = max(hu-hv, 0.0) if hip else hu
        top = [c-a*ridge_half+Z*ridge, c+a*ridge_half+Z*ridge, c+a*ridge_half+Z*ridge, c-a*ridge_half+Z*ridge]
        sides = model.prism([p+Z*eave for p in corners], top, "roof", "wall", "roof")
        if not hip:
            for gable in (sides[1], sides[3]):   # the short sides of a gable roof are wall triangles
                model.parts[gable] = "wall"
    elif hip:
        HU = hu+over
        ridge_half = max(HU-HV, 0.0)
        base = [c+a*su*HU+b*sv*HV+Z*(eave-drop) for su, sv in ((-1, -1), (1, -1), (1, 1), (-1, 1))]
        top = [c-a*ridge_half+Z*ridge, c+a*ridge_half+Z*ridge, c+a*ridge_half+Z*ridge, c-a*ridge_half+Z*ridge]
        model.prism(base, top, "roof", "trim", "roof")
    else:
        HU = hu+gable_over
        for side in (-1, 1):
            # One roof slab per slope, from the overhanging eave to the ridge, `thick` deep.
            eave_edge = [c+a*su*HU+b*side*HV+Z*(eave-drop) for su in (-1, 1)]
            ridge_edge = [c+a*su*HU+Z*ridge for su in (1, -1)]
            top = eave_edge+ridge_edge
            model.prism([p-Z*thick for p in top], top, "trim", "trim", "roof")
        for su in (-1, 1):
            # Gable wall: the triangle above the eave on each short side, flush with the wall below.
            triangle = [c+a*su*hu+b*sv*hv+Z*eave for sv in (-1, 1)]+[c+a*su*hu+Z*(ridge-0.05)]
            inner = [p-a*su*0.2 for p in triangle]
            model.prism(inner, triangle, "wall", "wall", "wall")
    if detailed and rng.random() < 0.35:
        spot = c+a*rng.choice((-1, 1))*hu*0.5+b*hv*0.35
        top = ridge+0.9
        model.box(spot+Z*(eave+top)/2, a, b, (0.35, 0.45, (top-eave)/2), ("chimney", "chimney"))
    front = rng.choice((-1, 1))
    for i in range(4):
        p, q = corners[i], corners[(i+1) % 4]
        start, end = np.array(p[:2]), np.array(q[:2])
        edge = end-start
        outward = np.array([edge[1], -edge[0]])/np.linalg.norm(edge)
        if outward@(start-np.array(c[:2])) < 0:
            outward = -outward
        is_front = abs(outward@normal) > 0.9 and np.sign(outward@normal) == front
        wall_openings(model, walls[i], start, end, outward, detailed and is_front)
    obj["roof_shape"] = "hip" if hip else "gable"
    obj["roof_pitch_degrees"] = round(math.degrees(pitch))
    obj["eave_metres"] = round(eave, 2)
    obj["ridge_metres"] = round(ridge, 2)
    return True


def hangar(model, obj, record, rng):
    xy, roof, _, bottom = footprint(record)
    area, centre, axis, normal, hu, hv = min_rectangle(xy)
    if roof_area(xy, roof)/area < 0.85 or hv < 3:
        return False
    pitch = math.radians(8)
    rise = hv*math.tan(pitch)
    eave = max(4.0, float(obj["height_metres"])-rise)
    ridge = eave+rise
    c, a, b = Vector((*centre, 0)), Vector((*axis, 0)), Vector((*normal, 0))
    corners = [c+a*su*hu+b*sv*hv for su, sv in ((-1, -1), (1, -1), (1, 1), (-1, 1))]
    model.prism([p+Z*bottom for p in corners], [p+Z*eave for p in corners], "wall", "wall", "wall")
    over, thick = 0.3, 0.25
    for side in (-1, 1):
        top = [c+a*su*(hu+over)+b*side*(hv+over)+Z*(eave-over*math.tan(pitch)) for su in (-1, 1)]+\
              [c+a*su*(hu+over)+Z*ridge for su in (1, -1)]
        model.prism([p-Z*thick for p in top], top, "trim", "trim", "roof")
    for su in (-1, 1):
        triangle = [c+a*su*hu+b*sv*hv+Z*eave for sv in (-1, 1)]+[c+a*su*hu+Z*(ridge-0.1)]
        model.prism([p-a*su*0.3 for p in triangle], triangle, "wall", "wall", "wall")
    # The big door: on the short (gable) wall, which faces the apron more often than not.
    end = rng.choice((-1, 1))
    width, height = min(2*hv*0.8, 45.0), min(eave*0.85, 16.0)
    model.box(c+a*end*(hu+0.08)+Z*height/2, b*end, a*end, (width/2, 0.1, height/2), ("trim", "hangar door"))
    obj["roof_shape"] = "gable"
    obj["roof_pitch_degrees"] = 8
    obj["eave_metres"] = round(eave, 2)
    obj["ridge_metres"] = round(ridge, 2)
    return True


def flat(model, obj, record, rng, style):
    """Footprint walls; on the airport also a parapet, rooftop units and (warehouses) loading-dock doors."""
    xy, roof, edges, bottom = footprint(record)
    height = float(obj["height_metres"])
    bm = model.bm
    lower = [bm.verts.new((*p, bottom)) for p in xy]
    upper = [bm.verts.new((*p, height)) for p in xy]
    for i, j in edges:
        model.parts[bm.faces.new([lower[i], lower[j], upper[j], upper[i]])] = "wall"
    tops = []
    for tri in roof:
        tops.append(bm.faces.new([upper[i] for i in tri]))
        model.parts[tops[-1]] = "roof"
        model.parts[bm.faces.new([lower[i] for i in reversed(tri)])] = "wall"
    obj["roof_shape"] = "flat"
    if not on_airport(obj):
        obj["parapet_metres"] = 0.0
        return True   # seen only from the air: the plain extruded footprint
    parapet = FLAT[style]
    bm.normal_update()   # inset_region offsets along face normals, which new faces don't have yet
    # A flat 0.3 m coping rim, then a vertical drop to the roof inside it.
    for face in bmesh.ops.inset_region(bm, faces=tops, thickness=0.3, depth=0, use_even_offset=True)["faces"]:
        model.parts[face] = "cap"
    bm.normal_update()
    for face in bmesh.ops.inset_region(bm, faces=tops, thickness=0, depth=-parapet)["faces"]:
        model.parts[face] = "wall"
    area = roof_area(xy, roof)
    _, _, axis, normal, _, _ = min_rectangle(xy)
    a, b = Vector((*axis, 0)), Vector((*normal, 0))
    if style != "house":
        units = min(6, int(area//400)) if style not in ("warehouse", "industrial") else min(4, int(area//1500))
        areas = np.array([abs(np.cross(xy[t[1]]-xy[t[0]], xy[t[2]]-xy[t[0]]))/2 for t in roof])
        placed = 0
        for _ in range(units*15):
            if placed == units:
                break
            tri = roof[rng.choices(range(len(roof)), weights=areas)[0]]
            r1, r2 = rng.random(), rng.random()
            if r1+r2 > 1:
                r1, r2 = 1-r1, 1-r2
            point = xy[tri[0]]+r1*(xy[tri[1]]-xy[tri[0]])+r2*(xy[tri[2]]-xy[tri[0]])
            size = (rng.uniform(0.8, 1.6), rng.uniform(0.6, 1.1), rng.uniform(0.5, 0.8))
            if not inside(xy, roof, point, max(size[:2])+1.0):
                continue
            base = height-parapet
            model.box(Vector((*point, base+size[2])), a, b, size, ("metal", "metal"))
            placed += 1
    if style in ("warehouse", "industrial"):
        i, j = max(edges, key=lambda e: np.linalg.norm(xy[e[1]]-xy[e[0]]))
        start, end = xy[i], xy[j]
        length = np.linalg.norm(end-start)
        if length >= 15:
            along = Vector((*((end-start)/length), 0))
            outward = Vector((along.y, -along.x, 0))
            centroid = xy.mean(axis=0)
            if outward.dot(Vector((*(start-centroid), 0))) < 0:
                outward = -outward
            doors = int((length-6)//4.5)
            for k in range(doors):
                centre = Vector((*start, 0))+along*(3+4.5*(k+0.5)+(length-6-4.5*doors)/2)
                model.box(centre+outward*0.08+Z*1.7, along, outward, (1.5, 0.1, 1.6), ("trim", "dock"))
    obj["parapet_metres"] = parapet
    return True


def canopy(model, obj, record):
    """OSM building=roof or carport: a roof slab on posts (porches, carports, fuel canopies), open underneath."""
    xy, roof, edges, bottom = footprint(record)
    height = float(obj["height_metres"])
    bm = model.bm
    lower = [bm.verts.new((*p, height-0.3)) for p in xy]
    upper = [bm.verts.new((*p, height)) for p in xy]
    for i, j in edges:
        model.parts[bm.faces.new([lower[i], lower[j], upper[j], upper[i]])] = "trim"   # fascia
    for tri in roof:
        model.parts[bm.faces.new([upper[i] for i in tri])] = "roof"
        model.parts[bm.faces.new([lower[i] for i in reversed(tri)])] = "trim"           # soffit
    centre = xy.mean(axis=0)
    corners = xy[np.linspace(0, len(xy)-1, min(len(xy), 8)).astype(int)]
    a, b = Vector((1, 0, 0)), Vector((0, 1, 0))
    for corner in corners:
        inward = centre-corner
        post = corner+inward/max(np.linalg.norm(inward), 1e-6)*0.3
        model.box(Vector((*post, (bottom+height-0.3)/2)), a, b, (0.1, 0.1, (height-0.3-bottom)/2), ("metal", "metal"))
    obj["roof_shape"] = "canopy"
    return True


def finish(obj, model, materials):
    """Fix normals, assign material slots and per-corner UVs, then replace the object's mesh."""
    bm = model.bm
    bmesh.ops.recalc_face_normals(bm, faces=list(bm.faces))
    bm.normal_update()
    slots = []
    for part in dict.fromkeys(model.parts.values()):
        if materials[part] not in slots:
            slots.append(materials[part])
    layer = bm.loops.layers.uv.new(UV)
    openings = bm.loops.layers.uv.new(OPENINGS)
    for face in bm.faces:
        start, along, bay = model.openings.get(face, (None, None, None))
        for loop in face.loops:
            loop[openings].uv = ((loop.vert.co-start).dot(along)/bay, loop.vert.co.z) if start else (0.0, -100.0)
        mat = materials[model.parts[face]]
        face.material_index = slots.index(mat)
        face.smooth = False
        n = face.normal
        t1 = Z.cross(n)
        t1 = Vector((1, 0, 0)) if t1.length < 1e-6 else t1.normalized()
        t2 = n.cross(t1)
        if t2.z < -1e-6:
            t1, t2 = -t1, -t2
        tile = float(mat.get("tile_metres", 1.0))
        for loop in face.loops:
            loop[layer].uv = (loop.vert.co.dot(t1)/tile, loop.vert.co.dot(t2)/tile)
    mesh = obj.data
    mesh.clear_geometry()
    for uv_layer in list(mesh.uv_layers):
        mesh.uv_layers.remove(uv_layer)
    mesh.materials.clear()
    bm.to_mesh(mesh)
    bm.free()
    for mat in slots:
        mesh.materials.append(mat)
    mesh.uv_layers.active = mesh.uv_layers[UV]
    pick = int(hashlib.md5(f"{obj['osm_id']} {obj.get('part', 0)}".encode()).hexdigest()[:8], 16)/16**8
    mesh.attributes.new(RANDOM, "FLOAT", "FACE").data.foreach_set("value", np.full(len(mesh.polygons), pick, np.float32))
    mesh.update()


AIRPORT = {"05_AIRPORT_BUILDINGS", "Additional OSM airport buildings"}


def on_airport(obj):
    """Airport buildings: tagged so, or in the airport collections (scenes built before the tag existed)."""
    return obj.get("category") == "airport" or any(c.name in AIRPORT for c in obj.users_collection)


counts, skipped = {}, 0
for obj in [o for o in bpy.data.objects if o.type == "MESH" and o.get("osm_id") and o.get("height_metres") is not None]:
    style = obj.get("texture_style")
    record = records.get((obj["osm_id"], obj.get("part", 0)))
    if style not in FLAT or record is None or obj.get("is_tower"):
        if on_airport(obj) and style == "glass" and len(obj.data.materials) > 1:
            obj.data.materials[1] = KIT["airport roof"]   # terminals and concourses keep their shape, darker roof
        skipped += 1
        continue
    rng = rng_for(obj)
    # Facade texture picked by apply_building_textures_blender.py; kept on re-runs in obj["facade"]. Roofs are kit.
    if "facade" not in obj:
        obj["facade"] = obj.data.materials[0].name if obj.data.materials else ""
    facade = bpy.data.materials.get(obj["facade"])
    materials = {"trim":KIT["trim"], "door":KIT["door"], "chimney":KIT["brick"],
                 "metal":KIT["metal"], "cap":KIT["cap"], "dock":KIT["dock"], "hangar door":KIT["hangar door"],
                 "wall":facade, "roof":KIT["metal roof" if style in ("hangar", "warehouse", "industrial") else "flat roof"]}
    model = Model()
    if obj.get("building_type") in ("roof", "carport"):
        materials["roof"] = KIT["metal roof"]
        kind = "canopy" if canopy(model, obj, record) else None
    elif style == "house":
        materials["wall"] = KIT[rng.choices(("siding", "brick", "stucco"), weights=(50, 35, 15))[0]]
        materials["roof"] = KIT["shingles"]
        kind = "house" if house(model, obj, record, rng) else None
        if kind is None:
            materials["roof"] = KIT["flat roof"]   # not shingles on a flat roof
            model = Model()
            kind = "house (flat)" if flat(model, obj, record, rng, style) else None
    elif style == "hangar":
        kind = "hangar" if hangar(model, obj, record, rng) else None
        if kind is None:
            model = Model()
            kind = "hangar (flat)" if flat(model, obj, record, rng, style) else None
    else:
        kind = style if flat(model, obj, record, rng, style) else None
    if kind is not None and kind != "canopy" and on_airport(obj) and obj.get("roof_shape") == "flat":
        materials["roof"] = KIT["airport roof"]
    if kind is None or any(m is None for m in materials.values()):
        model.bm.free()
        skipped += 1
        continue
    finish(obj, model, materials)
    obj["model"] = kind
    counts[kind] = counts.get(kind, 0)+1
    if sum(counts.values()) % 1000 == 0:
        print("Modelled", sum(counts.values()), "buildings", flush=True)

note = bpy.data.texts.get(f"{field.icao} building models") or bpy.data.texts.new(f"{field.icao} building models")
note.clear()
note.write(
    "Buildings rebuilt as simple models by apply_building_models_blender.py from their OSM footprints.\n"
    f"Models: {counts}. Left as they were: {skipped} (terminals, towers, parking, buildings without a footprint record).\n"
    "Houses: gable or hip roofs, windows painted by the wall material; height_metres is the ridge. Airport buildings\n"
    "also get overhangs, doors, chimneys, parapets, rooftop units and dock doors; the rest stays low-poly.\n"
    "Flat roofs: parapet and rooftop units; warehouses also loading-dock doors. Hangars: 8 degree gable and a large door.\n"
    "Materials 'Kit - ...' are shared; colours vary per building through the 'building_random' face attribute.\n"
    "Brick (Bricks085) and stucco (PaintedPlaster017) are CC0 1.0 from ambientCG; the rest is procedural.\n"
    "Re-run after apply_building_heights_blender.py. apply_building_textures_blender.py leaves modelled buildings alone.\n"
    f"Backup of the previous file: {backup.name}\n"
)
if path.stat().st_mtime_ns != original_time:
    raise RuntimeError("The .blend changed while updating; refusing to overwrite another edit")
bpy.ops.wm.save_as_mainfile(filepath=str(path), relative_remap=True)
print("SAVED", path, "BACKUP", backup, "MODELS", counts, "SKIPPED", skipped, flush=True)
if args.preview:
    scene = bpy.context.scene
    Path(args.preview).mkdir(parents=True, exist_ok=True)
    for cam in [o for o in bpy.data.objects if o.type == "CAMERA" and "detail" in o.name][:2]:
        scene.camera = cam
        scene.render.filepath = str(Path(args.preview) / f"{field.icao}_models_{cam.name.replace(' ', '_')}.png")
        bpy.ops.render.render(write_still=True)
        print("PREVIEW", scene.render.filepath, flush=True)
