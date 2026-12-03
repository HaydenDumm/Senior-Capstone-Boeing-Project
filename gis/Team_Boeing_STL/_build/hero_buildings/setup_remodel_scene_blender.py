"""Create the remodelling file for a hero building: blender/assets/<ICAO>/<slug>.blend with its reference scene.

Run in an empty Blender scene (Blarvis run_python: ICAO = "KSTL"; SLUG = "KSTL_concourse_a"; exec(open(<this>).read())).
Needs the reference pack from export_hero_reference.py. Makes:
  "<slug> <osm id>"                     the (empty) model collection, with placement [x, y, floor z, heading], osm_id
  "Reference (not part of the model)"  OSM footprint outline, 2017 lidar points coloured by height (hidden), NAIP aerial
                                        for tracing, neighbouring buildings as dark blocks at their lidar heights,
                                        existing hero models linked in place, reference photos
and appends Andrew's repeater-tiler material from Boeing's resources. Saves the file (refuses to overwrite one).
"""
import json
import math
from pathlib import Path

import bpy
import numpy as np

P = Path(r"C:\Dev\Capstone\Senior-Capstone-Boeing-Project")
REF = P / "gis/Team_Boeing_STL/_working/hero_reference" / ICAO / SLUG
TARGET = P / "blender/assets" / ICAO / f"{SLUG}.blend"
assert not TARGET.exists(), f"{TARGET} already exists"
info = json.loads((REF / "reference.json").read_text())
H = info["placement"][3]
scene = bpy.context.scene
scene.unit_settings.system = "METRIC"


def coll(name, parent=None):
    c = next((x for x in bpy.data.collections if x.name == name and x.library is None), None) or bpy.data.collections.new(name)
    if c.name not in (parent or scene.collection).children:
        (parent or scene.collection).children.link(c)
    return c


def plain(name, rgba):
    m = bpy.data.materials.get(name) or bpy.data.materials.new(name)
    m.diffuse_color = rgba
    m.use_nodes = True
    m.node_tree.nodes["Principled BSDF"].inputs["Base Color"].default_value = rgba
    return m


def to_frame(dx, dy):
    return dx*math.cos(-H)-dy*math.sin(-H), dx*math.sin(-H)+dy*math.cos(-H)


model = coll(f"{SLUG} {info['osm_id']}")
model["placement"] = info["placement"]
model["osm_id"] = info["osm_id"]
model["budget"] = "Boeing feedback: low poly, strong textures (one facade tile, tiled roof, one atlas)."
ref = coll("Reference (not part of the model)")

fp = info["footprint"]
me = bpy.data.meshes.new("Footprint (OSM)")
me.from_pydata([(x, y, 0.05) for x, y in fp], [(i, (i+1) % len(fp)) for i in range(len(fp))], [])
outline = bpy.data.objects.new("Footprint (OSM)", me)
ref.objects.link(outline)

pts = np.load(REF / "lidar.npy")
me = bpy.data.meshes.new("Lidar 2017 surface")
me.from_pydata(pts.tolist(), [], [])
lidar = bpy.data.objects.new("Lidar 2017 surface (last returns, m above apron)", me)
ref.objects.link(lidar)
lidar.hide_set(True)

img = bpy.data.images.load(str(REF / "naip.png"), check_existing=True)
w, h = info["naip"]["size"]
me = bpy.data.meshes.new("Aerial NAIP 2022")
me.from_pydata([(-w/2, -h/2, 0), (w/2, -h/2, 0), (w/2, h/2, 0), (-w/2, h/2, 0)], [], [(0, 1, 2, 3)])
me.uv_layers.new(name="UV")
for li, uv in zip(range(4), ((0, 0), (1, 0), (1, 1), (0, 1))):
    me.uv_layers[0].data[li].uv = uv
aerial = bpy.data.objects.new("Aerial NAIP 2022 (tracing only)", me)
ref.objects.link(aerial)
aerial.location = (*to_frame(*info["naip"]["centre_offset"]), -0.05)
aerial.rotation_euler = (0, 0, -H)
am = bpy.data.materials.new("Aerial reference")
am.use_nodes = True
tex = am.node_tree.nodes.new("ShaderNodeTexImage")
tex.image = img
am.node_tree.links.new(tex.outputs["Color"], am.node_tree.nodes["Principled BSDF"].inputs["Base Color"])
me.materials.append(am)
aerial.hide_select = True

heroes_here = set()
# Every building a hero spec claims (its own footprint and what it replaces) is modelled already: no grey stand-in
for spec in json.loads((P / "gis/Team_Boeing_STL/_build/hero_buildings/hero_buildings.json").read_text(encoding="utf-8")).get(ICAO, []):
    heroes_here.update(b["osm_id"] for b in spec.get("buildings", []))
    heroes_here.update(spec.get("replaces", []))
for blend in sorted((P / "blender/assets" / ICAO).glob(f"{ICAO}_*.blend")):
    with bpy.data.libraries.load(str(blend), link=True, relative=True) as (src, dst):
        dst.collections = [c for c in src.collections if c.startswith(blend.stem+" ") and "procedural source" not in c]
    for c in dst.collections:
        if c is None or "placement" not in c:
            continue
        x, y, z, hd = c["placement"]
        if math.hypot(x-info["placement"][0], y-info["placement"][1]) > 900:
            continue
        e = bpy.data.objects.new(f"Existing: {c.name}", None)
        e.instance_type, e.instance_collection = "COLLECTION", c
        e.location = (*to_frame(x-info["placement"][0], y-info["placement"][1]), z-info["placement"][2])
        e.rotation_euler = (0, 0, hd-H)
        ref.objects.link(e)
        heroes_here.add(c["osm_id"])
        heroes_here.update(c.get("replaces", []))

blocks = coll("Neighbours (grey blocks)", ref)
grey = plain("Neighbour grey", (0.18, 0.18, 0.2, 1))
for n in info["neighbours"]:
    ring = n["footprint"]
    if len(ring) < 3 or n["osm_id"] in heroes_here:
        continue
    k = len(ring)
    me = bpy.data.meshes.new(n["osm_id"])
    me.from_pydata([(x, y, 0) for x, y in ring]+[(x, y, n["height"]) for x, y in ring], [],
                   [(i, (i+1) % k, k+(i+1) % k, k+i) for i in range(k)]+[tuple(range(2*k-1, k-1, -1)), tuple(range(k))])
    me.materials.append(grey)
    o = bpy.data.objects.new(f"{n['name'] or 'Building'} [{n['osm_id']}]", me)
    blocks.objects.link(o)
    o.hide_select = True

photos = coll("Reference photos", ref)
for i, f in enumerate(sorted((P / "references" / ICAO).glob("*.png"))[:5]):
    e = bpy.data.objects.new(f"Photo {f.name}", None)
    e.empty_display_type = "IMAGE"
    e.data = bpy.data.images.load(str(f), check_existing=True)
    e.empty_display_size = 120
    e.location = (-260+i*130, info["width"]/2+120, 60)
    e.rotation_euler = (math.radians(90), 0, 0)
    photos.objects.link(e)

with bpy.data.libraries.load(str(P / "blender/textures/boeing/repeater_tiler_material.blend"), link=False) as (src, dst):
    dst.materials = ["Repeater_tiler_material"]
for screen in bpy.data.screens:
    for area in screen.areas:
        if area.type == "VIEW_3D":
            area.spaces.active.clip_start, area.spaces.active.clip_end = 0.1, 5000
TARGET.parent.mkdir(parents=True, exist_ok=True)
bpy.ops.wm.save_as_mainfile(filepath=str(TARGET), relative_remap=True)
print(f"SET UP {TARGET.name}: {info['length']} x {info['width']} m, {len(blocks.objects)} neighbours, "
      f"{len(heroes_here)} existing hero buildings linked")
