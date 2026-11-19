"""Low-poly remodel of a KSTL concourse, rebuilt in place in blender/assets/KSTL/<slug>.blend.

Run inside that open file (Blarvis run_python: SLUG = "KSTL_concourse_c"; exec(open(<this file>).read())), or with
blender --background <file> --python <this file> -- <slug>. Set up the file first with setup_remodel_scene_blender.py.
Inputs: _working/hero_reference/KSTL/<slug>/ (export_hero_reference.py, massing_from_lidar.py): massing.json (footprint
simplified 2 m at the low roof, raised lidar sections), jet_bridges.json (OSM aeroway=jet_bridge lines), reference.json
(attached annex buildings).
Builds, in the model collection "<slug> <osm id>":
  "KSTL Concourse X"              shell with 0.9 m roof parapets, plus attached OSM annexes, on Andrew's
                                  repeater-tiler material (walls, glazing bands, doors, roof)
  "KSTL Concourse X jet bridges"  one per OSM jet bridge: 2.5 x 2.7 m tunnel, 4.0 m floor at the gate to 3.3 m at the
                                  door, rotunda boxes at bends, glass-fronted cab, drive column with a wheel bogie
  "KSTL Concourse X rooftop units" blue air-handling units and duct runs scattered (seeded) over the charcoal roofs,
                                  as in the reference photos
  "KSTL Terminal 1 vaults"        (when massing.json has "vaults", remodel/kstl_terminal_1_massing.py) Yamasaki's groin
                                  vaults: charcoal standing-seam shells, light concrete edge arches, glass curtain-wall
                                  lunettes, skylight strips between the vaults
BAKE_TILED names the materials whose faces repeat a texture instead of taking atlas space (for bake_atlas_blender.py).
"""
import json
import math
import sys
from pathlib import Path

import bmesh
import bpy
from mathutils import Vector

# Per concourse: its name, and OSM buildings attached to it that are modelled into it (annexes)
SETTINGS = {
    "KSTL_concourse_a": {"name": "Concourse A", "annexes": []},
    "KSTL_concourse_b": {"name": "Concourse B", "annexes": []},
    "KSTL_concourse_c": {"name": "Concourse C", "annexes": ["way/1384713354", "way/1384713355", "way/1384713356"]},
    "KSTL_concourse_d": {"name": "Concourse D", "annexes": []},
    # light grey roof: kstl_ge_t2.png shows Concourse E's roof light like Terminal 2's (the others are charcoal)
    "KSTL_concourse_e": {"name": "Concourse E", "annexes": [], "roof": "light"},
    # way/1024742744 (unnamed aeroway=terminal): Terminal 1's landside frontage along the upper drive, the long low
    # ticketing and curbside block in front of the vaults; storefront glazing at drive level, no gates
    "KSTL_t1_frontage": {"name": "Terminal 1 Frontage", "annexes": [], "window_z": 0.8, "unit_area": 1400},
    # way/25750752 plus the three vaults OSM maps separately (way/176906202, way/176906197, way/176906199)
    "KSTL_terminal_1": {"name": "Terminal 1", "annexes": [], "unit_area": 900},
    # way/478005691: the two-storey base building the tower stands in (Google Earth: light precast walls, ribbon
    # windows on both floors, no blue units; charcoal roof like the terminal)
    "KSTL_tower_base": {"name": "Tower Base", "annexes": [], "window_z": 1.2, "window_period": 4.0, "unit_area": None,
                        "tint": (0.92, 0.91, 0.88)},
    # relation/7887628 "Super Park Terminal 1 Garage" (OSM): one open level under a rooftop parking deck (lidar
    # 4.6 m): open bays between concrete spandrels (7.95 m structural bays), a striped deck with parked cars
    "KSTL_t1_garage": {"name": "Terminal 1 Garage", "annexes": [], "window_image": "decals/garage_opening.png",
                       "window_size": (7.6, 1.7), "window_pitch": 7.95, "window_z": 1.0, "window_period": 1000.0,
                       "roof_image": "decals/parking_deck.png", "roof_tile": 36.0, "unit_area": None,
                       "tint": (0.88, 0.87, 0.84)},
    # way/176906194 and seven more unnamed OSM buildings beside Concourse A's apron: ramp-side service buildings
    # (NAIP 2022: ground support equipment parked all round), one group model
    "KSTL_t1_west_ramp": {"name": "Terminal 1 West Ramp Services", "annexes": [], "window_size": (2.0, 1.4),
                          "window_z": 1.4, "window_period": 1000.0, "unit_area": None, "tint": (0.80, 0.80, 0.78)},
    # way/551829605 with its canopies (way/551823942, way/551832616) and booth (way/1024767397) in the surface lot
    # south of the garage: the lot's exit plaza and shelters
    # way/1024742642 (OSM building=roof): the platform canopy over the rail line at Terminal 1's east end (the
    # MetroLink Lambert Airport Terminal 1 station, judging by the tracks under it in NAIP), 11.2 m over the road
    "KSTL_t1_metrolink": {"name": "Terminal 1 MetroLink Canopy", "annexes": [], "window_z": 40.0, "unit_area": None,
                          "tint": (0.85, 0.85, 0.84), "roof": "light", "canopy": True},
    # way/1384713332 and seven more OSM building=roof outlines along Terminal 1's curbside drives: canopies and kiosk
    # roofs, one group model of open canopies, each on its own ground (upper drive or lower road)
    "KSTL_t1_curb_canopies": {"name": "Terminal 1 Curb Canopies", "annexes": [], "window_z": 40.0, "unit_area": None,
                              "tint": (0.85, 0.85, 0.84), "roof": "light", "canopy": True},
    # way/1024742753: Terminal 2's hall, one long curved roof (light grey) over concrete lower storeys and glass
    "KSTL_terminal_2": {"name": "Terminal 2", "annexes": [], "unit_area": None, "roof": "light"},
    # way/28925576 "Super Park Terminal 2 Garage" (OSM): two open levels under a rooftop deck (lidar 7.1 m)
    "KSTL_t2_garage": {"name": "Terminal 2 Garage", "annexes": [], "window_image": "decals/garage_opening.png",
                       "window_size": (7.6, 1.7), "window_pitch": 7.95, "window_z": 1.0, "window_period": 3.2,
                       "roof_image": "decals/parking_deck.png", "roof_tile": 36.0, "unit_area": None,
                       "tint": (0.88, 0.87, 0.84)},
    "KSTL_t1_lot_plaza": {"name": "Terminal 1 Lot Plaza", "annexes": [], "window_size": (2.4, 1.6), "window_z": 1.0,
                          "window_period": 1000.0, "unit_area": None, "tint": (0.90, 0.89, 0.86), "roof": "light"},
}
if "SLUG" not in globals():
    SLUG = sys.argv[sys.argv.index("--")+1] if "--" in sys.argv else "KSTL_concourse_c"
NAME, ANNEXES = SETTINGS[SLUG]["name"], SETTINGS[SLUG]["annexes"]
WINDOW_Z = SETTINGS[SLUG].get("window_z", 3.8)        # bottom of the (first) glazing band
WINDOW_PERIOD = SETTINGS[SLUG].get("window_period", 6.0)   # preferred spacing of the glazing bands up the wall
UNIT_AREA = SETTINGS[SLUG].get("unit_area", 700)       # roof m2 per blue rooftop unit (None: no units)
TINT = SETTINGS[SLUG].get("tint", (0.86, 0.80, 0.70))  # wall concrete colour
ROOF = SETTINGS[SLUG].get("roof", "charcoal")          # "charcoal" (terminal complex) or "light" (Andrew's grey)
ROOF_IMAGE = SETTINGS[SLUG].get("roof_image")          # or a texture of its own (blender/textures/...), tiled
ROOF_TILE_M = SETTINGS[SLUG].get("roof_tile", 8.0)     # metres per roof tile
WINDOW_IMAGE = SETTINGS[SLUG].get("window_image")      # the window decal (default: Andrew's commercial window)
WINDOW_W, WINDOW_H = SETTINGS[SLUG].get("window_size", (3.0, 2.6))
WINDOW_PITCH = SETTINGS[SLUG].get("window_pitch", 3.18)   # must divide the 47.7 m facade tile
P = Path(r"C:\Dev\Capstone\Senior-Capstone-Boeing-Project")
REF = P / "gis/Team_Boeing_STL/_working/hero_reference/KSTL" / SLUG
PARAPET_H, PARAPET_T = 0.9, 0.35
ANNEX_PARAPET_H, ANNEX_PARAPET_T = 0.5, 0.25

massing = json.loads((REF / "massing.json").read_text())
if SETTINGS[SLUG].get("canopy"):
    massing["base"]["canopy"] = True
bridges = json.loads((REF / "jet_bridges.json").read_text()) if (REF / "jet_bridges.json").exists() else []
reference = json.loads((REF / "reference.json").read_text())
model = next(c for c in bpy.data.collections if "placement" in c and c.name.startswith(SLUG+" "))
# Seated on the scene's terrain (scene_ground.py): the floor in the placement, walls down to BASE below it
model["placement"] = reference["placement"]
BASE = min(-0.3, reference.get("base", -0.3))


def area(r):
    return sum(r[i][0]*r[(i+1) % len(r)][1]-r[(i+1) % len(r)][0]*r[i][1] for i in range(len(r)))/2


def rdp(pts, tol):
    if len(pts) < 3:
        return pts
    a, b = Vector(pts[0]), Vector(pts[-1])
    ab = b-a
    def dist(p):
        p = Vector(p)
        return (p-a).length if ab.length == 0 else abs(ab.x*(p.y-a.y)-ab.y*(p.x-a.x))/ab.length
    i, d = max(((i, dist(p)) for i, p in enumerate(pts[1:-1], 1)), key=lambda t: t[1])
    return rdp(pts[:i+1], tol)[:-1]+rdp(pts[i:], tol) if d > tol else [pts[0], pts[-1]]


def simplify_ring(r, tol):
    far = max(range(len(r)), key=lambda i: (Vector(r[i])-Vector(r[0])).length)
    s = rdp(r[:far+1], tol)[:-1]+rdp(r[far:]+[r[0]], tol)[:-1]
    return s if len(s) >= 3 else r


def inset(r, d):
    """Offset a counter-clockwise ring inward by d with mitred corners (miters capped at 3 d)."""
    out = []
    n = len(r)
    for i in range(n):
        p, a, b = Vector(r[i]), Vector(r[i-1]), Vector(r[(i+1) % n])
        e1, e2 = (p-a).normalized(), (b-p).normalized()
        n1, n2 = Vector((-e1.y, e1.x)), Vector((-e2.y, e2.x))
        k = 1+n1.dot(n2)
        off = (n1+n2)*(d/k) if k > 0.2 else (n1+n2).normalized()*d*3
        if off.length > 3*d:
            off = off.normalized()*3*d
        out.append(tuple(p+off))
    return out


def point_in(ring, p):
    hit = False
    for (ax, ay), (bx, by) in zip(ring, ring[1:]+ring[:1]):
        if (ay > p.y) != (by > p.y) and p.x < ax+(p.y-ay)*(bx-ax)/(by-ay):
            hit = not hit
    return hit


def near_edge(ring, p, tol):
    for a, b in zip(ring, ring[1:]+ring[:1]):
        a, b = Vector(a), Vector(b)
        ab = b-a
        t = max(0.0, min(1.0, (p-a).dot(ab)/max(ab.dot(ab), 1e-9)))
        if (p-(a+ab*t)).length < tol:
            return True
    return False


def block(bm, ring, z0, z1, parapet_h, parapet_t, covers=()):
    """Walls from z0 to the parapet top, parapet cap and inner face, roof at z1 inside the parapet.
    An edge lying under or along one of `covers` (the raised blocks standing on this roof) gets no parapet and its
    wall stops at the roof: those faces would sit hidden inside the raised block, overlapping its walls."""
    if area(ring) < 0:
        ring = ring[::-1]
    inner = inset(ring, parapet_t)
    top = z1+parapet_h
    ob = [bm.verts.new((x, y, z0)) for x, y in ring]
    ot = [bm.verts.new((x, y, top)) for x, y in ring]
    oc = [bm.verts.new((x, y, z1)) for x, y in ring]
    it = [bm.verts.new((x, y, top)) for x, y in inner]
    ib = [bm.verts.new((x, y, z1)) for x, y in inner]
    k = len(ring)
    for i in range(k):
        j = (i+1) % k
        mid = (Vector(ring[i])+Vector(ring[j]))/2
        covered = any(point_in(c, mid) or near_edge(c, mid, 0.8) for c in covers)
        if covered:
            bm.faces.new((ob[i], ob[j], oc[j], oc[i]))
            bm.faces.new((oc[i], oc[j], ib[j], ib[i]))          # roof edge strip under the raised block
            continue
        bm.faces.new((ob[i], ob[j], ot[j], ot[i]))
        bm.faces.new((ot[i], ot[j], it[j], it[i]))
        bm.faces.new((it[i], it[j], ib[j], ib[i]))
    bm.faces.new(ib)


# ---- Shell: main concourse, raised sections, attached annexes
bm = bmesh.new()
low = massing["base"]["height"]
uppers = [(simplify_ring(u["ring"], 3.0), u["height"]) for u in massing["upper"]]
if not massing["base"].get("canopy") and "hall" not in massing:   # canopy and hall bases are built further down
    block(bm, massing["base"]["ring"], BASE, low, PARAPET_H, PARAPET_T, covers=[r for r, _ in uppers])
for ring, height in uppers:
    block(bm, ring, low, height, PARAPET_H, PARAPET_T)
# further wings / buildings of a group, standing on the apron; "canopy" ones are open roofs on posts
CANOPY_T, POST = 0.5, 0.35


def canopy(bm, ring, z1, z0=0.0, bottom=None):
    """An open canopy (OSM building=roof): a 0.5 m roof slab on 0.35 m square posts at its corners, from ground z0."""
    if area(ring) < 0:
        ring = ring[::-1]
    ring = simplify_ring(ring, 1.0)
    top = [bm.verts.new((x, y, z1)) for x, y in ring]
    bot = [bm.verts.new((x, y, z1-CANOPY_T)) for x, y in ring]
    bm.faces.new(top)
    bm.faces.new(bot[::-1])
    k = len(ring)
    for i in range(k):
        j = (i+1) % k
        bm.faces.new((bot[i], bot[j], top[j], top[i]))
    for x, y in ring:                              # posts just inside each corner
        c = Vector((x, y))+(Vector(sum((Vector(p) for p in ring), Vector((0, 0))))/k-Vector((x, y))).normalized()*0.6
        q = [(c.x-POST/2, c.y-POST/2), (c.x+POST/2, c.y-POST/2), (c.x+POST/2, c.y+POST/2), (c.x-POST/2, c.y+POST/2)]
        lo = [bm.verts.new((a, b, z0-0.3 if bottom is None else bottom)) for a, b in q]
        hi = [bm.verts.new((a, b, z1-CANOPY_T)) for a, b in q]
        for i in range(4):
            j = (i+1) % 4
            bm.faces.new((lo[i], lo[j], hi[j], hi[i]))


for b in massing.get("blocks", [])+([massing["base"]] if massing["base"].get("canopy") else []):
    z0 = b.get("z0", 0.0)                 # its own ground relative to the model's floor (group_massing.py)
    if b.get("canopy"):
        canopy(bm, b["ring"], z0+b["height"], z0, b.get("base", BASE if b is massing["base"] else None))
    else:
        block(bm, b["ring"], b.get("base", z0-0.3), z0+b["height"], PARAPET_H, PARAPET_T)
blocks = [(b["ring"], b.get("z0", 0.0)+b["height"]) for b in massing.get("blocks", []) if not b.get("canopy")]
neighbours = {n["osm_id"]:n for n in reference["neighbours"]}
for osm_id in ANNEXES:
    ring = simplify_ring(neighbours[osm_id]["footprint"], 1.0)
    buried = sum(any(point_in(r, Vector(p)) for r, _ in uppers) for p in ring)/len(ring)
    if uppers and buried > 0.6 and neighbours[osm_id]["height"] <= max(h for _, h in uppers):
        continue      # standing inside a raised section: every face would be hidden
    block(bm, ring, BASE, neighbours[osm_id]["height"], ANNEX_PARAPET_H, ANNEX_PARAPET_T)
bmesh.ops.delete(bm, geom=[v for v in bm.verts if not v.link_faces], context="VERTS")
shell = bpy.data.objects.get(f"KSTL {NAME}")
if shell is None:      # first build: the shell carries a copy of Andrew's repeater-tiler material
    shell = bpy.data.objects.new(f"KSTL {NAME}", bpy.data.meshes.new(f"KSTL {NAME}"))
    model.objects.link(shell)
    tiler_name = f"Repeater tiler - KSTL {NAME}"
    if tiler_name not in bpy.data.materials:
        bpy.data.materials["Repeater_tiler_material"].name = tiler_name
    shell.data.materials.append(bpy.data.materials[tiler_name])
materials = list(shell.data.materials)
bm.to_mesh(shell.data)
bm.free()
shell.data.materials.clear()
for m in materials:
    shell.data.materials.append(m)
shell["annexes"] = ANNEXES
# The annexes are part of the model now: hide their grey reference stand-ins
modelled = ANNEXES+massing.get("vaults", {}).get("osm", [])
for o in bpy.data.objects:
    if any(f"[{osm_id}]" in o.name for osm_id in modelled):
        o.hide_set(True)
        o.hide_render = True

# ---- Andrew's repeater-tiler material, tuned for the concourse
# His decals repeat with a truncated modulo, which goes negative (no decal) on the -X/-Y side of the origin, so the
# decal origins sit far out (OFFSET) to keep every coordinate positive. His roof used Generated coordinates (one
# tile over the whole object); here it tiles by position, ROOF_TILE metres per tile.
OFFSET, ROOF_TILE = -5000.0, ROOF_TILE_M
tiler = shell.data.materials[0]
nodes, links = tiler.node_tree.nodes, tiler.node_tree.links
nodes["Image Texture"].image = bpy.data.images.load(
    str(P / "blender/textures/ambientcg/Concrete034/Concrete034_2K-JPG_Color.jpg"), check_existing=True)
nodes["Mapping.001"].inputs["Scale"].default_value = (3.18, 3.18, 3.18)   # 5 tiles per 15.9 m facade bay
tint = nodes.get("Concourse tint")
if tint is None:
    tint = nodes.new("ShaderNodeMix")
    tint.name = tint.label = "Concourse tint"
    tint.data_type, tint.blend_type = "RGBA", "MULTIPLY"
    tint.inputs["Factor"].default_value = 1.0
    links.new(nodes["Image Texture"].outputs["Color"], tint.inputs[6])
    links.new(tint.outputs[2], nodes["Principled BSDF.001"].inputs["Base Color"])
tint.inputs[7].default_value = (*TINT, 1.0)
# Glazing bands: 3.0 x 2.6 m panes. One decal repeats the band up the wall every `period` metres, and every wall shares
# one facade tile, so the bands sit at the same heights on every wall. Each must stop WINDOW_CLEAR below every roof
# level and never run onto a parapet (a band wholly above a low wall's parapet is fine: that wall shows none). Try the
# preferred spacing, then nearby ones, moving the first band up to 0.6 m either way; failing that, keep one band.
WINDOW_CLEAR = 0.9
roof_levels = [low]+[h for _, h in uppers]+[h for _, h in blocks]
walls = [(t, PARAPET_H) for t in roof_levels]+[(neighbours[a]["height"], ANNEX_PARAPET_H) for a in ANNEXES]
roof_levels += [neighbours[a]["height"] for a in ANNEXES]


def bands_clear(z0, period):
    bands = [z0+k*period for k in range(8)]
    return all(not (b < t+parapet and b+WINDOW_H > t-WINDOW_CLEAR) for b in bands for t, parapet in walls)


shifts = [0.0]+[s*i/10 for i in range(1, 7) for s in (-1, 1)]
window_choice = None
for period in (WINDOW_PERIOD, WINDOW_PERIOD-0.4, WINDOW_PERIOD+0.4, WINDOW_PERIOD-0.8, WINDOW_PERIOD+0.8, 1000.0):
    for shift in (shifts if period < 1000 else [s*3 for s in shifts]+[-i/10 for i in range(19, 31)]):
        if window_choice is None and bands_clear(WINDOW_Z+shift, period):
            window_choice = (WINDOW_Z+shift, period)
if window_choice is None:
    window_choice = (WINDOW_Z, 1000.0)
    print("WARNING: no glazing band height clears every roof; using", window_choice)
window_z0, window_period = window_choice
windows = nodes["Group"]
windows.inputs[0].default_value = (OFFSET, OFFSET, window_z0)
windows.inputs[1].default_value = (WINDOW_W, WINDOW_W, WINDOW_H)
windows.inputs[2].default_value = (WINDOW_PITCH/WINDOW_W, WINDOW_PITCH/WINDOW_W, window_period/WINDOW_H)
window_node = next(n for n in nodes if n.bl_idname == "ShaderNodeTexImage" and n.inputs["Vector"].is_linked
                   and n.inputs["Vector"].links[0].from_node == windows)
if "Andrew window" not in window_node:
    window_node["Andrew window"] = window_node.image.name
window_node.image = (bpy.data.images.load(str(P / "blender/textures" / WINDOW_IMAGE), check_existing=True) if WINDOW_IMAGE
                     else bpy.data.images[window_node["Andrew window"]])
# Service doors at apron level, one per three window bays (47.7 m): the facade tile is FACADE_TILE wide, a whole
# number of panes (3.18 m) and of door spacings, so it repeats seamlessly.
FACADE_TILE = 47.7
doors = nodes["Group.002"]
doors.inputs[0].default_value = (OFFSET+4.0, OFFSET+4.0, -0.3)
doors.inputs[1].default_value = (1.2, 1.2, 2.6)
doors.inputs[2].default_value = (FACADE_TILE/1.2, FACADE_TILE/1.2, 50.0)
facade_top = max(roof_levels)+PARAPET_H
BAKE_FACADE = {tiler.name: (FACADE_TILE, BASE, facade_top, 0.0, (2048, max(256, round(2048*(facade_top-BASE)/FACADE_TILE/64)*64)))}
nodes["Menu Switch"].inputs[0].default_value = "Single Doors"
nodes["Menu Switch.001"].inputs[0].default_value = "Doors and Windows"
roof_map = nodes["Mapping.002"]
roof_map.vector_type = "TEXTURE"
roof_map.inputs["Location"].default_value = (0, 0, 0)
roof_map.inputs["Scale"].default_value = (ROOF_TILE, ROOF_TILE, ROOF_TILE)
roof_pos = nodes.get("Roof position") or nodes.new("ShaderNodeNewGeometry")
roof_pos.name = roof_pos.label = "Roof position"
for link in [l for l in links if l.to_node == roof_map and l.to_socket.name == "Vector"]:
    links.remove(link)
links.new(roof_pos.outputs["Position"], roof_map.inputs["Vector"])
nodes["Image Texture.002"].projection = "BOX"
# Roofs: the reference photos show dark charcoal membrane roofs across the terminal complex. Andrew's roof035 is a
# mid grey (sRGB mean 0.38), so a charcoal copy (mean ROOF_SRGB, its texture kept at 80 % contrast) is written once
# to blender/textures/derived/ and used instead; the bake tiles that image directly on the roofs.
import numpy as np
ROOF_SRGB = 0.15
charcoal_path = P / "blender/textures/derived/roof035_charcoal.png"
if not charcoal_path.exists():
    src = bpy.data.images["roof035.JPG"]
    px = np.array(src.pixels[:], dtype=np.float32).reshape(-1, 4)
    px[:, :3] = np.clip(ROOF_SRGB+(px[:, :3]-px[:, :3].mean(axis=0))*0.8, 0, 1)
    charcoal_path.parent.mkdir(parents=True, exist_ok=True)
    out = bpy.data.images.new("roof035_charcoal.png", *src.size)
    out.pixels.foreach_set(px.ravel())
    out.filepath_raw, out.file_format = str(charcoal_path), "PNG"
    out.save()
    bpy.data.images.remove(out)
charcoal = bpy.data.images.load(str(charcoal_path), check_existing=True)
charcoal.reload()                                  # pick up a regenerated file
if ROOF_IMAGE:
    charcoal = bpy.data.images.load(str(P / "blender/textures" / ROOF_IMAGE), check_existing=True)
elif ROOF == "light":
    if "roof035.JPG" not in bpy.data.images:      # packed with Andrew's material; purged from files that went charcoal
        with bpy.data.libraries.load(str(P / "blender/textures/boeing/repeater_tiler_material.blend"), link=False) as (src, dst):
            dst.images = ["roof035.JPG"]
    charcoal = bpy.data.images["roof035.JPG"]
nodes["Image Texture.002"].image = charcoal

# ---- Jet-bridge and HVAC materials in Andrew's style: a tiling base by world position (box projection) with
# transparent decals stamped by his decal group ("NodeGroup": position -> mapping -> modulo spacing), masked by
# face direction like his roof/wall split. Textures: Poly Haven CC0 (blender/textures/polyhaven), decals drawn for
# this project (blender/textures/decals, make_decals.py).
TEX = P / "blender/textures"
DECAL_GROUP = bpy.data.node_groups["NodeGroup"]   # Andrew's decal repeater, appended with his material


def image_node(nt, path, vector, colour=True, clip=False):
    tx = nt.nodes.new("ShaderNodeTexImage")
    tx.image = bpy.data.images.load(str(path), check_existing=True)
    if not colour:
        tx.image.colorspace_settings.name = "Non-Color"
    tx.projection, tx.projection_blend = "BOX", 0.15
    tx.extension = "CLIP" if clip else "REPEAT"
    nt.links.new(vector, tx.inputs["Vector"])
    return tx


def tiled(nt, path, size):
    """Base texture tiled by world position, `size` metres per tile (Andrew's base-layer mapping)."""
    geo = nt.nodes.new("ShaderNodeNewGeometry")
    mp = nt.nodes.new("ShaderNodeMapping")
    mp.vector_type = "TEXTURE"
    mp.inputs["Scale"].default_value = (size, size, size)
    nt.links.new(geo.outputs["Position"], mp.inputs["Vector"])
    return image_node(nt, path, mp.outputs["Vector"])


def decal(nt, path, location, size, spacing):
    """Andrew's decal repeater: one image `size` metres, repeated every size x spacing, from `location`."""
    group = nt.nodes.new("ShaderNodeGroup")
    group.node_tree = DECAL_GROUP
    group.inputs[0].default_value = location
    group.inputs[1].default_value = size
    group.inputs[2].default_value = spacing
    return image_node(nt, path, group.outputs["Vector"], clip=True)


def mix(nt, factor, a, b):
    m = nt.nodes.new("ShaderNodeMix")
    m.data_type, m.blend_type = "RGBA", "MIX"
    nt.links.new(factor, m.inputs["Factor"]) if not isinstance(factor, float) else None
    if isinstance(factor, float):
        m.inputs["Factor"].default_value = factor
    for socket, value in ((m.inputs[6], a), (m.inputs[7], b)):
        if isinstance(value, tuple):
            socket.default_value = value
        else:
            nt.links.new(value, socket)
    return m.outputs[2]


def facing(nt, up):
    """1 on faces pointing up (up=True) or on walls (up=False), from the normal's Z (Andrew's roof mask)."""
    geo = nt.nodes.new("ShaderNodeNewGeometry")
    sep = nt.nodes.new("ShaderNodeSeparateXYZ")
    nt.links.new(geo.outputs["Normal"], sep.inputs[0])
    m = nt.nodes.new("ShaderNodeMath")
    m.operation = "GREATER_THAN" if up else "LESS_THAN"
    m.inputs[1].default_value = 0.5
    nt.links.new(sep.outputs["Z"], m.inputs[0])
    return m.outputs[0]


def multiply(nt, a, b):
    m = nt.nodes.new("ShaderNodeMath")
    m.operation = "MULTIPLY"
    nt.links.new(a, m.inputs[0])
    nt.links.new(b, m.inputs[1])
    return m.outputs[0]


def fresh(name):
    old = bpy.data.materials.get(name)
    if old:
        bpy.data.materials.remove(old)
    m = bpy.data.materials.new(name)
    m.use_nodes = True
    return m


# Jet bridges: white painted panels, a seam every 1.2 m (blender/textures/decals/jet_bridge_panels.png, a 2.4 m tile
# drawn for this project, make_decals.py) with a band of windows (1.7 x 0.85 m, every 2.1 m, 4.55-5.4 m up) on the
# sides only; the cab front stays dark glass.
steel = fresh("Jet bridge - Andrew tiler")
nt = steel.node_tree
painted = tiled(nt, TEX / "decals/jet_bridge_panels.png", 2.4).outputs["Color"]
window = decal(nt, TEX / "decals/jet_bridge_window.png", (OFFSET, OFFSET, 4.55), (1.7, 1.7, 0.85), (1.25, 1.25, 50.0))
colour = mix(nt, multiply(nt, window.outputs["Alpha"], facing(nt, up=False)), painted, window.outputs["Color"])
bsdf = nt.nodes["Principled BSDF"]
nt.links.new(colour, bsdf.inputs["Base Color"])
bsdf.inputs["Roughness"].default_value = 0.45
# Rooftop units: the reference photos (references/KSTL/kstl_birds_eye.png) show the terminal roofs dotted with
# blue-painted mechanical equipment, packaged air-handling units and long low runs of ductwork, Lambert's trim blue.
# Units: louvred painted-shutter sides (Poly Haven painted_metal_shutter, 2.0 m) in that blue, fan decals (1.6 m,
# every 2.1 m) on the up-facing face. Ducts: the same blue sheet metal without fans.
BLUE = (0.026, 0.156, 0.51, 1.0)       # linear; sRGB about (45, 110, 190), the photos' blue with the haze taken out


def blue_sheet(nt):
    """The shutter's slats as light and shade (0.6-1.3 x) on the blue paint."""
    shutter = tiled(nt, TEX / "polyhaven/painted_metal_shutter/painted_metal_shutter_diff_1k.jpg", 2.0)
    contrast = nt.nodes.new("ShaderNodeBrightContrast")      # the slats are faint in the colour map; lift them
    contrast.inputs["Contrast"].default_value = 0.9
    nt.links.new(shutter.outputs["Color"], contrast.inputs["Color"])
    grey = nt.nodes.new("ShaderNodeRGBToBW")
    nt.links.new(contrast.outputs["Color"], grey.inputs["Color"])
    shade = nt.nodes.new("ShaderNodeMapRange")
    shade.inputs["From Min"].default_value, shade.inputs["From Max"].default_value = 0.0, 0.25
    shade.inputs["To Min"].default_value, shade.inputs["To Max"].default_value = 0.6, 1.3
    nt.links.new(grey.outputs["Val"], shade.inputs["Value"])
    paint = nt.nodes.new("ShaderNodeMix")
    paint.data_type, paint.blend_type = "RGBA", "MULTIPLY"
    paint.inputs["Factor"].default_value = 1.0
    nt.links.new(shade.outputs["Result"], paint.inputs[6])
    paint.inputs[7].default_value = BLUE
    return paint.outputs[2]


hvac_mat = fresh("Rooftop unit - blue (Andrew tiler)")
nt = hvac_mat.node_tree
sides = blue_sheet(nt)
FAN_SIZE, FAN_SPACING = 1.6, 1.3
FAN_PITCH, FAN_MARGIN = FAN_SIZE*FAN_SPACING, FAN_SIZE*(FAN_SPACING-1)/2
fan = decal(nt, TEX / "decals/hvac_fan.png", (OFFSET, OFFSET, 0.0), (FAN_SIZE,)*3, (FAN_SPACING, FAN_SPACING, 1000.0))
top = mix(nt, fan.outputs["Alpha"], BLUE, fan.outputs["Color"])
colour = mix(nt, facing(nt, up=True), sides, top)
nt.links.new(colour, nt.nodes["Principled BSDF"].inputs["Base Color"])
nt.nodes["Principled BSDF"].inputs["Roughness"].default_value = 0.5
duct_mat = fresh("Rooftop duct - blue (Andrew tiler)")
nt = duct_mat.node_tree
nt.links.new(blue_sheet(nt), nt.nodes["Principled BSDF"].inputs["Base Color"])
nt.nodes["Principled BSDF"].inputs["Roughness"].default_value = 0.5
for old_name in ("Jet bridge - ribbed steel", "HVAC - painted metal", "HVAC - Andrew tiler"):
    if bpy.data.materials.get(old_name):
        bpy.data.materials.remove(bpy.data.materials[old_name])
glass = bpy.data.materials.get("Jet bridge - cab glass") or bpy.data.materials.new("Jet bridge - cab glass")
glass.use_nodes = True
glass.node_tree.nodes["Principled BSDF"].inputs["Base Color"].default_value = (0.05, 0.08, 0.11, 1)
glass.node_tree.nodes["Principled BSDF"].inputs["Roughness"].default_value = 0.15
W, HGT, Z0, Z1 = 1.25, 2.7, 4.0, 3.3
bm = bmesh.new()


def quad(a, b, c, d, material=0):
    bm.faces.new([bm.verts.new(v) for v in (a, b, c, d)]).material_index = material


def tube(p0, p1, z0, z1, half_width, height, cap=False, glass_front=False):
    d = (p1-p0).normalized()
    s = Vector((-d.y, d.x))*half_width
    L0, R0, L1, R1 = p0+s, p0-s, p1+s, p1-s
    quad((*R0, z0), (*R1, z1), (*R1, z1+height), (*R0, z0+height))
    quad((*L1, z1), (*L0, z0), (*L0, z0+height), (*L1, z1+height))
    quad((*R0, z0+height), (*R1, z1+height), (*L1, z1+height), (*L0, z0+height))
    quad((*L0, z0), (*L1, z1), (*R1, z1), (*R0, z0))
    if cap:
        quad((*R1, z1), (*L1, z1), (*L1, z1+height), (*R1, z1+height), 1 if glass_front else 0)


def box(centre, d, half_len, half_w, z0, z1, top=True, bottom=True, front=None, material=0):
    """A closed box along direction d (front = the +d end; pass a material index to give it its own material)."""
    s = Vector((-d.y, d.x))*half_w
    c0, c1 = centre-d*half_len, centre+d*half_len
    L0, R0, L1, R1 = c0+s, c0-s, c1+s, c1-s
    quad((*R0, z0), (*R1, z0), (*R1, z1), (*R0, z1), material)
    quad((*L1, z0), (*L0, z0), (*L0, z1), (*L1, z1), material)
    quad((*L0, z0), (*R0, z0), (*R0, z1), (*L0, z1), material)             # back end
    quad((*R1, z0), (*L1, z0), (*L1, z1), (*R1, z1), material if front is None else front)   # front end
    if top:
        quad((*R0, z1), (*R1, z1), (*L1, z1), (*L0, z1), material)
    if bottom:
        quad((*L0, z0), (*L1, z0), (*R1, z0), (*R0, z0), material)


built = 0
base_ring = massing["base"]["ring"]
for bridge in bridges:
    path = [Vector(p) for p in bridge["path"]]
    # Start the tunnel inside the concourse: OSM gate points often sit a few metres off the simplified wall, so walk
    # the first point back along the bridge until it is 1.5 m inside the wall (the hidden end stays in the building).
    d0 = (path[1]-path[0]).normalized()
    for step in range(0, 81):
        p = path[0]-d0*(step*0.5)
        if point_in(base_ring, p) and not near_edge(base_ring, p, 1.5):
            path[0] = p
            break
    lengths = [0.0]
    for a, b in zip(path, path[1:]):
        lengths.append(lengths[-1]+(b-a).length)
    total = lengths[-1]
    if total < 6:
        continue
    zf = lambda s: Z0+(Z1-Z0)*s/total
    cab_start = total-3.5
    for (a, b), s0, s1 in zip(zip(path, path[1:]), lengths, lengths[1:]):
        e1 = min(s1, cab_start)
        if e1 > s0:
            tube(a, a+(b-a).normalized()*(e1-s0), zf(s0), zf(e1), W, HGT)   # open ends hide in the wall/cab
        if 0 < s0 < total:   # rotunda at a bend: closed box
            box(a, (b-a).normalized(), 1.7, 1.7, zf(s0)-0.1, zf(s0)+HGT+0.2)
    a, b = path[-2], path[-1]
    d = (b-a).normalized()
    box(b-d*1.75, d, 1.75, 1.7, Z1-0.1, Z1+2.9, front=1)                      # cab, glass front
    leg = b-d*5.5
    floor = zf(total-5.5)
    box(leg, d, 0.45, 0.45, 0.6, floor, top=False, bottom=False)              # drive column, 0.9 m square
    box(leg, Vector((-d.y, d.x)), 1.3, 0.5, 0.0, 0.9, top=False, bottom=False)  # wheel bogie (top hidden under the bridge)
    built += 1
jet = bpy.data.objects.get(f"KSTL {NAME} jet bridges")
if jet is None:
    jet = bpy.data.objects.new(f"KSTL {NAME} jet bridges", bpy.data.meshes.new(f"KSTL {NAME} jet bridges"))
    model.objects.link(jet)
jet.data.materials.clear()          # before to_mesh: clearing the slots resets every face to material 0
jet.data.materials.append(steel)
jet.data.materials.append(glass)
bm.to_mesh(jet.data)
bm.free()

# ---- Blue rooftop units, scattered at random (seeded by the slug, so a rebuild gives the same roof) over every
# roof surface: one per UNIT_AREA m2, 3 m+ clear of its parapets and of the raised blocks standing on it, 2 m+ apart,
# square to the building (+X runs along it). About 60 % are packaged units snapped to the fan-decal grid, the rest
# long duct runs. Each is an open-bottomed box: 5 faces.
import random
rng = random.Random(SLUG)
low_ring = massing["base"]["ring"]
surfaces = [(low_ring, low, [r for r, _ in uppers])]+[(r, h, []) for r, h in uppers]+[(r, h, []) for r, h in blocks]
if UNIT_AREA is None:
    surfaces = []
placed = []          # (x0, y0, x1, y1)


def clear(ring, z, holes, x0, y0, x1, y1):
    corners = [Vector((x, y)) for x, y in ((x0, y0), (x1, y0), (x1, y1), (x0, y1), ((x0+x1)/2, (y0+y1)/2))]
    if not all(point_in(ring, c) and not near_edge(ring, c, 3.0) for c in corners):
        return False
    if any(point_in(h, c) or near_edge(h, c, 3.0) for h in holes for c in corners):
        return False
    return not any(x0 < b[2]+2 and b[0] < x1+2 and y0 < b[3]+2 and b[1] < y1+2 for b in placed)


bm = bmesh.new()
counts = {"units": 0, "ducts": 0}
for ring, z, holes in surfaces:
    free_area = abs(area(ring))-sum(abs(area(h)) for h in holes)
    wanted = max(1, round(free_area/UNIT_AREA))
    xs, ys = [p[0] for p in ring], [p[1] for p in ring]
    done = 0
    for _ in range(wanted*60):
        if done >= wanted:
            break
        cx, cy = rng.uniform(min(xs), max(xs)), rng.uniform(min(ys), max(ys))
        if rng.random() < 0.6:
            # packaged unit: 2-3 x 1-2 fans; edges on the fan grid so each top holds whole, centred fans
            nx, ny = rng.choice((2, 3, 3)), rng.choice((1, 2))
            if rng.random() < 0.3:
                nx, ny = ny, nx
            x0 = OFFSET+round((cx-OFFSET)/FAN_PITCH)*FAN_PITCH-FAN_MARGIN
            y0 = OFFSET+round((cy-OFFSET)/FAN_PITCH)*FAN_PITCH-FAN_MARGIN
            x1, y1, height, material, kind = x0+nx*FAN_PITCH, y0+ny*FAN_PITCH, rng.uniform(1.5, 2.1), 0, "units"
        else:
            # duct run, mostly along the building
            length, width = rng.uniform(10, 26), rng.uniform(1.0, 1.4)
            along_x = rng.random() < 0.8
            hx, hy = (length/2, width/2) if along_x else (width/2, length/2)
            x0, y0, x1, y1, height, material, kind = cx-hx, cy-hy, cx+hx, cy+hy, rng.uniform(0.8, 1.1), 1, "ducts"
        if not clear(ring, z, holes, x0, y0, x1, y1):
            continue
        placed.append((x0, y0, x1, y1))
        box(Vector(((x0+x1)/2, (y0+y1)/2)), Vector((1, 0)), (x1-x0)/2, (y1-y0)/2, z, z+height, bottom=False,
            material=material)
        counts[kind] += 1
        done += 1
hvac = bpy.data.objects.get(f"KSTL {NAME} rooftop units")
if hvac is None:
    hvac = bpy.data.objects.new(f"KSTL {NAME} rooftop units", bpy.data.meshes.new(f"KSTL {NAME} rooftop units"))
    model.objects.link(hvac)
hvac.data.materials.clear()
hvac.data.materials.append(hvac_mat)
hvac.data.materials.append(duct_mat)
bm.to_mesh(hvac.data)
bm.free()
hvac["source"] = ("Blue rooftop air-handling units and duct runs as in the reference photos, placed at random "
                  f"(seed {SLUG!r}), one per {UNIT_AREA} m2 of roof")
units = placed

# ---- Terminal 1's vaults (Yamasaki, 1956): groin vaults, each two crossing barrels on a square with its four
# corners on the ground. Over the triangle next to a side the roof is the barrel that ends in that side's arch,
# z = crown * arch(v / half), arch(t) = (1 - |t|^p)^(1/p), so the diagonals are the groins. Each half arch is
# ARCH_STEPS segments (denser near the springing). The shell runs RIM_OUT past each outer side over a light concrete
# edge arch RIM_H deep; under it the side is a glass curtain-wall lunette (one n-gon). Between vaults the shells'
# edges are joined by a skylight strip following the arch.
BAKE_TILED = {}
BAKE_KEEP = []          # materials exported as they are (glossy glass), not baked into the atlas
vault_obj = bpy.data.objects.get(f"KSTL {NAME} vaults")
if "vaults" in massing:
    V = massing["vaults"]
    CROWN, HALF, ROW = V["crown"], V["half"], V["row_angle"]
    ARCH_P, ARCH_STEPS, RIM_OUT, RIM_H = 2.2, 6, 0.7, 1.1
    RIB_W, RIB_TOP, RIB_UP = 0.9, 0.75, 1.1  # the groin cross bars: base and top width, height above the shell
    ts = [math.sin(math.pi/2*i/ARCH_STEPS) for i in range(ARCH_STEPS+1)]
    vs = sorted({round(s*t, 6) for t in ts for s in (-1, 1)})        # -1 .. 1 across a side, 0 included

    def arch(t):
        return CROWN*max(0.0, 1-abs(t)**ARCH_P)**(1/ARCH_P)

    cos_r, sin_r = math.cos(ROW), math.sin(ROW)

    def world(centre, side, s, t, z):
        """Vault-local point: s out towards side `side` (0 +u, 1 +v, 2 -u, 3 -v), t along that side, in half widths."""
        a = side*math.pi/2
        u, v = (s*math.cos(a)-t*math.sin(a))*HALF, (s*math.sin(a)+t*math.cos(a))*HALF
        return (centre[0]+u*cos_r-v*sin_r, centre[1]+u*sin_r+v*cos_r, z)

    def seam_material(name, swap):
        """Charcoal standing seam laid down the slope: tiled in plan along the vault row (a seam every 0.6 m)."""
        m = fresh(name)
        nt = m.node_tree
        geo = nt.nodes.new("ShaderNodeNewGeometry")
        mp = nt.nodes.new("ShaderNodeMapping")
        mp.inputs["Rotation"].default_value = (0, 0, -ROW-(math.pi/2 if swap else 0))
        mp.inputs["Scale"].default_value = (1/2.4,)*3
        nt.links.new(geo.outputs["Position"], mp.inputs["Vector"])
        tx = nt.nodes.new("ShaderNodeTexImage")
        tx.image = bpy.data.images.load(str(TEX / "decals/standing_seam.png"), check_existing=True)
        nt.links.new(mp.outputs["Vector"], tx.inputs["Vector"])
        nt.links.new(tx.outputs["Color"], nt.nodes["Principled BSDF"].inputs["Base Color"])
        nt.nodes["Principled BSDF"].inputs["Roughness"].default_value = 0.45
        BAKE_TILED[name] = (tx.image.name, 2.4, {"project": "plan_all", "angle": ROW+(math.pi/2 if swap else 0)})
        return m

    seam_u, seam_v = seam_material("T1 vault - standing seam (u)", False), seam_material("T1 vault - standing seam (v)", True)
    rim = fresh("T1 vault - concrete edge arch")
    nt = rim.node_tree
    concrete = tiled(nt, TEX / "ambientcg/Concrete034/Concrete034_2K-JPG_Color.jpg", 3.18)
    nt.links.new(mix(nt, 0.6, concrete.outputs["Color"], (0.80, 0.78, 0.73, 1.0)), nt.nodes["Principled BSDF"].inputs["Base Color"])
    lunette = fresh("T1 vault - curtain wall")
    nt = lunette.node_tree
    wall = tiled(nt, TEX / "decals/curtain_wall.png", 3.0)
    nt.links.new(wall.outputs["Color"], nt.nodes["Principled BSDF"].inputs["Base Color"])
    nt.nodes["Principled BSDF"].inputs["Roughness"].default_value = 0.15
    BAKE_TILED[lunette.name] = (wall.image.name, 3.0, {"project": "wall"})
    skylight = fresh("T1 vault - skylight")       # glossy glazing: kept out of the bake so it stays shiny
    sky_bsdf = skylight.node_tree.nodes["Principled BSDF"]
    sky_bsdf.inputs["Base Color"].default_value = (0.72, 0.78, 0.82, 1.0)
    sky_bsdf.inputs["Roughness"].default_value = 0.06
    sky_bsdf.inputs["Metallic"].default_value = 0.35
    BAKE_KEEP.append(skylight.name)
    bar = fresh("T1 vault - cross bar")            # the groin ridges: clean charcoal, the roof's tone without its seams
    bar.node_tree.nodes["Principled BSDF"].inputs["Base Color"].default_value = (0.032, 0.034, 0.038, 1.0)
    bar.node_tree.nodes["Principled BSDF"].inputs["Roughness"].default_value = 0.5
    SEAM_U, SEAM_V, RIM, GLASS, SKY, BAR = range(6)

    bm = bmesh.new()

    def face(points, material):
        f = bm.faces.new([bm.verts.new(p) for p in points])
        f.material_index = material
        return f

    centres = V["centres"]
    # Between two vaults the shells meet at the crown and part toward the ground, so the glazing between them is a
    # triangle standing on its base, pointing up (kstl_close_view.png, kstl_birds_eye.png): on the inner sides the
    # shell's edge runs out to the midpoint of the gap at the crown (t = 0), back to the usual overhang at the
    # corners (t = +-1)
    out = 1+RIM_OUT/HALF
    spacing = float(np.mean([np.linalg.norm(np.subtract(b_, a_)) for a_, b_ in zip(centres, centres[1:])])) if len(centres) > 1 else 2*HALF
    meet = max(out, spacing/2/HALF)

    def edge(t, inner):
        return out+(meet-out)*(1-abs(t))**1.6 if inner else out

    for k, c in enumerate(centres):
        for side in range(4):
            inner_side = (side == 0 and k < len(centres)-1) or (side == 2 and k > 0)
            for t0, t1 in zip(vs, vs[1:]):          # shell strips: from the groin out over the side
                f = face([world(c, side, abs(t0), t0, arch(t0)), world(c, side, edge(t0, inner_side), t0, arch(t0)),
                          world(c, side, edge(t1, inner_side), t1, arch(t1)), world(c, side, abs(t1), t1, arch(t1))],
                         SEAM_U if side % 2 == 0 else SEAM_V)
                if f.normal.z < 0:
                    f.normal_flip()
            if inner_side:
                continue
            for t0, t1 in zip(vs, vs[1:]):          # edge arch: a fascia under the shell's edge
                f = face([world(c, side, out, t0, max(0.0, arch(t0)-RIM_H)), world(c, side, out, t1, max(0.0, arch(t1)-RIM_H)),
                          world(c, side, out, t1, arch(t1)), world(c, side, out, t0, arch(t0))], RIM)
            # lunette: the glazed arch in the side plane, under the edge arch
            pts = [world(c, side, 1.0, t, max(0.0, arch(t)-RIM_H)) for t in vs]
            pts = [world(c, side, 1.0, -1.0, 0.0)]+[p for p in pts if p[2] > 0]+[world(c, side, 1.0, 1.0, 0.0)]
            f = face(pts, GLASS)
            centre_dir = Vector(world(c, side, 1, 0, 0)[:2])-Vector(c)
            if Vector(f.normal.xy).dot(centre_dir) < 0:
                f.normal_flip()
        if k < len(centres)-1:                      # the triangle of glazing to the next vault, closing at the crown
            n = centres[k+1]
            for t0, t1 in zip(vs, vs[1:]):
                f = face([world(c, 0, edge(t0, True), t0, arch(t0)), world(n, 2, edge(t0, True), -t0, arch(t0)),
                          world(n, 2, edge(t1, True), -t1, arch(t1)), world(c, 0, edge(t1, True), t1, arch(t1))], SKY)
                if f.normal.z < 0:
                    f.normal_flip()
        # cross bars: clean charcoal ridges standing up along the two groins, corner to corner over the crown (the X
        # on every vault in kstl_ge_t1.png); a near-rectangular section, RIB_W wide at the shell and RIB_TOP at the
        # top, RIB_UP tall, at every arch point so they follow the curve smoothly
        ts = vs
        for sgn in (1, -1):
            for t0, t1 in zip(ts, ts[1:]):
                p0, p1 = Vector(world(c, 0, t0, sgn*t0, 0.0)[:2]), Vector(world(c, 0, t1, sgn*t1, 0.0)[:2])
                d = (p1-p0).normalized()
                across = Vector((-d.y, d.x))
                lo0, lo1 = arch(t0)-0.05, arch(t1)-0.05
                hi0, hi1 = arch(t0)+RIB_UP, arch(t1)+RIB_UP
                wb, wt = across*RIB_W/2, across*RIB_TOP/2
                for f in (face([(*(p0-wt), hi0), (*(p0+wt), hi0), (*(p1+wt), hi1), (*(p1-wt), hi1)], BAR),
                          face([(*(p0+wb), lo0), (*(p1+wb), lo1), (*(p1+wt), hi1), (*(p0+wt), hi0)], BAR),
                          face([(*(p1-wb), lo1), (*(p0-wb), lo0), (*(p0-wt), hi0), (*(p1-wt), hi1)], BAR)):
                    if f.normal.z < -0.05:
                        f.normal_flip()
    bmesh.ops.remove_doubles(bm, verts=bm.verts, dist=0.01)
    if vault_obj is None:
        vault_obj = bpy.data.objects.new(f"KSTL {NAME} vaults", bpy.data.meshes.new(f"KSTL {NAME} vaults"))
        model.objects.link(vault_obj)
    vault_obj.data.materials.clear()
    for m in (seam_u, seam_v, rim, lunette, skylight, bar):
        vault_obj.data.materials.append(m)
    bm.to_mesh(vault_obj.data)
    bm.free()
    vault_obj["source"] = ("Groin vaults from the OSM vault squares and the 2017 lidar crown "
                           "(kstl_terminal_1_massing.py); photos references/KSTL/kstl_close_view.png, kstl_birds_eye.png")

# ---- Terminal 2's hall (massing "hall", remodel/kstl_terminal_2_massing.py): concrete lower storeys on Andrew's
# tiler to the base height, glass curtain walls above (curved to the roof at the ends), and one roof following the
# lidar cross-section, overhanging the ends and the low side, edged with a light metal fascia; skylight rows on the
# flat part as in kstl_ge_t2.png. The roof faces use the tiler (its roof image, tiled in plan by the bake).
hall_obj = bpy.data.objects.get(f"KSTL {NAME} hall")
if "hall" in massing:
    HL = massing["hall"]
    hx0, hx1, hy0, hy1, OV = HL["x0"], HL["x1"], HL["y0"], HL["y1"], HL["overhang"]
    section = [tuple(p) for p in HL["section"]]
    LOWER, FASCIA = massing["base"]["height"], 0.8
    glass_h = fresh(f"{NAME} hall - curtain wall")
    nt = glass_h.node_tree
    wall_tx = tiled(nt, TEX / "decals/curtain_wall.png", 3.0)
    nt.links.new(wall_tx.outputs["Color"], nt.nodes["Principled BSDF"].inputs["Base Color"])
    nt.nodes["Principled BSDF"].inputs["Roughness"].default_value = 0.15
    BAKE_TILED[glass_h.name] = (wall_tx.image.name, 3.0, {"project": "wall"})
    fascia_m = fresh(f"{NAME} hall - roof fascia")
    fascia_m.node_tree.nodes["Principled BSDF"].inputs["Base Color"].default_value = (0.72, 0.73, 0.74, 1.0)
    sky_m = fresh(f"{NAME} hall - skylights")
    sky_m.node_tree.nodes["Principled BSDF"].inputs["Base Color"].default_value = (0.30, 0.42, 0.48, 1.0)
    TILER, GLASS, FASC, SKY = range(4)
    bm = bmesh.new()
    centre = Vector(((hx0+hx1)/2, (hy0+hy1)/2))

    def hface(points, material, outward=None):
        f = bm.faces.new([bm.verts.new(p) for p in points])
        f.material_index = material
        if outward == "up" and f.normal.z < 0:
            f.normal_flip()
        elif outward == "out":
            c = sum((Vector(p) for p in points), Vector())/len(points)
            if Vector(f.normal.xy).dot(c.xy-centre) < 0:
                f.normal_flip()
        return f

    def roof_z(y):
        for (ya, za), (yb, zb) in zip(section, section[1:]):
            if ya <= y <= yb:
                return za+(zb-za)*(y-ya)/(yb-ya)
        return section[0][1] if y < section[0][0] else section[-1][1]

    corners = [(hx0, hy0), (hx1, hy0), (hx1, hy1), (hx0, hy1)]
    for (ax, ay), (bx, by) in zip(corners, corners[1:]+corners[:1]):          # concrete lower storeys
        hface([(ax, ay, BASE), (bx, by, BASE), (bx, by, LOWER), (ax, ay, LOWER)], TILER, "out")
    for y in (hy0, hy1):                                                       # glass long walls
        hface([(hx0, y, LOWER), (hx1, y, LOWER), (hx1, y, roof_z(y)), (hx0, y, roof_z(y))], GLASS, "out")
    for x in (hx0, hx1):                                                       # glass end walls, curved head
        hface([(x, hy0, LOWER)]+[(x, y, z) for y, z in section]+[(x, hy1, LOWER)], GLASS, "out")
    # roof: the section, 1 m past the high long side, OV past the low side (continuing its slope) and both ends
    (ya, za), (yb, zb) = section[-2], section[-1]
    rsec = [(hy0-1.0, section[0][1])]+section+[(hy1+OV, zb+(zb-za)*OV/(yb-ya))]
    rx0, rx1 = hx0-OV, hx1+OV
    for (ya, za), (yb, zb) in zip(rsec, rsec[1:]):
        hface([(rx0, ya, za), (rx1, ya, za), (rx1, yb, zb), (rx0, yb, zb)], TILER, "up")
        for x, sgn in ((rx0, -1), (rx1, 1)):                                   # fascia at the ends
            f = hface([(x, ya, za-FASCIA), (x, yb, zb-FASCIA), (x, yb, zb), (x, ya, za)], FASC)
            if f.normal.x*sgn < 0:
                f.normal_flip()
    for (y, z), sgn in ((rsec[0], -1), (rsec[-1], 1)):                       # fascia along the long sides
        f = hface([(rx0, y, z-FASCIA), (rx1, y, z-FASCIA), (rx1, y, z), (rx0, y, z)], FASC)
        if f.normal.y*sgn < 0:
            f.normal_flip()
    for i in range(12):                                                        # skylights: a row along the high side
        x = hx0+6+i*(hx1-hx0-12)/11
        y, z = hy0+3.0, roof_z(hy0+3.0)+0.12
        hface([(x-2.4, y-0.8, z), (x+2.4, y-0.8, z), (x+2.4, y+0.8, z), (x-2.4, y+0.8, z)], SKY, "up")
    for i in range(4):                                                         # and four across the middle
        x = (hx0+hx1)/2+(i-1.5)*9.0
        ya_, yb_ = hy0+9.0, hy0+15.0
        hface([(x-0.8, ya_, roof_z(ya_)+0.12), (x+0.8, ya_, roof_z(ya_)+0.12),
               (x+0.8, yb_, roof_z(yb_)+0.12), (x-0.8, yb_, roof_z(yb_)+0.12)], SKY, "up")
    bmesh.ops.remove_doubles(bm, verts=bm.verts, dist=0.01)
    if hall_obj is None:
        hall_obj = bpy.data.objects.new(f"KSTL {NAME} hall", bpy.data.meshes.new(f"KSTL {NAME} hall"))
        model.objects.link(hall_obj)
    hall_obj.data.materials.clear()
    for m_ in (tiler, glass_h, fascia_m, sky_m):
        hall_obj.data.materials.append(m_)
    bm.to_mesh(hall_obj.data)
    bm.free()
    hall_obj["source"] = "Terminal 2 hall from the lidar roof section (kstl_terminal_2_massing.py)"

parts = (shell, jet, hvac)+((vault_obj,) if vault_obj else ())+((hall_obj,) if hall_obj else ())
faces = sum(len(o.data.polygons) for o in parts)
tris = sum(len(p.vertices)-2 for o in parts for p in o.data.polygons)
print(f"{NAME}: glazing bands from {window_z0:.1f} m every {window_period:.1f} m (roofs {sorted(set(roof_levels))}); "
      f"shell {len(shell.data.polygons)} faces (with {len(ANNEXES)} annexes), {built} jet bridges "
      f"{len(jet.data.polygons)} faces, {counts['units']} rooftop units + {counts['ducts']} ducts "
      f"{len(hvac.data.polygons)} faces; "
      f"total {faces} faces, {tris} triangles")
