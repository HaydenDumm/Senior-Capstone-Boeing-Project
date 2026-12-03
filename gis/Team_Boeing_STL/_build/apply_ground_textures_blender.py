"""Texture an airfield scene's ground the way a flight sim does: one blended land-cover material on the terrain,
with crisp roads, parking and rail ballast draped on top, in place.

Run: blender --background blender/<ICAO>/<ICAO>.blend --python apply_ground_textures_blender.py -- <ICAO> [--preview DIR]
Needs prepare_ground.py.
Terrain: the 20 m terrain mesh gets 'Ground - blended land cover'. Two weight images from prepare_ground.py (packed
into the .blend) say how much of each class (water, trees, grass, field, soil, asphalt, concrete, gravel) covers each
point. Natural classes are looked up through a ~4 m noise warp, so woods, fields and lawns meet along irregular
edges; paved classes are looked up unwarped. Weights are sharpened (cubed) and normalised, then blend one tiling
texture per class in plan metres (CC0 ambientCG; water and tree crowns procedural), each tinted to a muted palette.
Roads: one mesh per 2.5 km tile in 01_TERRAIN / Roads, parking and rail, 0.08 m above the terrain.
Everything is matte (roughness ~0.9, low specular); water is dark and muddy with a soft sheen. Textures are referenced from
blender/textures/ambientcg (relative paths). Re-run after prepare_ground.py: it replaces the ground material, the road
meshes and the per-class ground tiles of earlier versions. Backs the .blend up first.
"""
import json
import math
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path

import bpy
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from airfield import LANDCOVER, PROJECT, parse_args  # noqa: E402

args, field = parse_args(__doc__, lambda p: p.add_argument("--preview", help="Render the scene cameras into this folder"))
path = Path(bpy.data.filepath)
assert path.name == f"{field.icao}.blend", f"Open blender/{field.icao}/{field.icao}.blend, not {path.name}"
LIBRARY = PROJECT / "blender/textures/ambientcg"
GROUND = field.work / "ground"
# class -> (ambientCG id or None, tile metres, value, saturation, roughness); water and trees are partly procedural
CLASSES = {"water":(None, 0, 1.0, 1.0, 0.6), "trees":("Grass004", 6.0, 1.0, 1.0, 0.95),
           "grass":("Grass004", 2.0, 0.9, 0.8, 0.95), "field":("Ground037", 2.5, 0.82, 0.72, 0.95),
           "soil":("Ground072", 2.0, 0.78, 0.65, 0.95), "asphalt":("Asphalt033", 2.5, 0.95, 0.8, 0.9),
           "concrete":("Concrete034", 1.1, 0.55, 1.0, 0.9), "gravel":("Gravel043", 1.5, 0.85, 0.8, 0.95)}
NATURAL = {"water", "trees", "grass", "field", "soil"}
ROADS = {"road":("Asphalt033", 2.5, 0.72, 0.6), "parking":("Asphalt033", 2.5, 0.9, 0.6), "rail":("Gravel043", 1.5, 0.7, 0.7)}
SPECULAR = 0.2
extent = json.loads((GROUND / f"{field.icao}_ground_weights.json").read_text(encoding="utf-8"))
tiles = sorted(GROUND.glob(f"{field.icao}_roads_r*_c*.npz"))
assert tiles, "Run prepare_ground.py first"
terrain = bpy.data.objects[f"{field.icao}_Terrain_10km"]

original_time = path.stat().st_mtime_ns
backup = path.parent / "backups" / f"{field.icao}_before_ground_{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}.blend"
backup.parent.mkdir(exist_ok=True)
assert not backup.exists()
shutil.copy2(path, backup)


# ---- Node helpers
class Graph:
    def __init__(self, name):
        existing = bpy.data.materials.get(name)
        if existing:
            bpy.data.materials.remove(existing)  # rebuild so changes to this script take effect
        self.mat = bpy.data.materials.new(name)
        self.mat.use_nodes = True
        self.nodes, self.links = self.mat.node_tree.nodes, self.mat.node_tree.links
        self.shader = self.nodes.get("Principled BSDF")
        self.shader.inputs["Specular IOR Level"].default_value = SPECULAR
        self.position = self.node("ShaderNodeTexCoord").outputs["Object"]   # objects sit at the origin: plan metres

    def node(self, kind, **inputs):
        node = self.nodes.new(kind)
        for name, value in inputs.items():
            self.set(node.inputs[name], value)
        return node

    def set(self, socket, value):
        if isinstance(value, bpy.types.NodeSocket):
            self.links.new(value, socket)
        else:
            socket.default_value = value

    def math(self, operation, a, b=None):
        node = self.nodes.new("ShaderNodeMath")
        node.operation = operation
        self.set(node.inputs[0], a)
        if b is not None:
            self.set(node.inputs[1], b)
        return node.outputs[0]

    def vector(self, operation, a, b=None, scale=None):
        node = self.nodes.new("ShaderNodeVectorMath")
        node.operation = operation
        self.set(node.inputs[0], a)
        if b is not None:
            self.set(node.inputs[1], b)
        if scale is not None:
            self.set(node.inputs["Scale"], scale)
        return node.outputs["Vector"]

    def noise(self, vector, metres, detail=2.0, roughness=0.5):
        return self.node("ShaderNodeTexNoise", Vector=vector, Scale=1/metres, Detail=detail, Roughness=roughness)

    def image(self, file, vector, colour=True):
        node = self.nodes.new("ShaderNodeTexImage")
        node.image = image(file, colour)
        self.links.new(vector, node.inputs["Vector"])
        return node

    def texture(self, texture, tile, angle=0.0, offset=(0, 0)):
        mapping = self.node("ShaderNodeMapping", Vector=self.position, Scale=(1/tile, 1/tile, 1/tile),
                            Rotation=(0, 0, angle), Location=(*offset, 0))
        folder = LIBRARY / texture
        return self.image(next(folder.glob("*_Color.jpg")), mapping.outputs["Vector"]).outputs["Color"]

    def tint(self, colour, value, saturation):
        return self.node("ShaderNodeHueSaturation", Color=colour, Value=value, Saturation=saturation).outputs["Color"]

    def variation(self, colour, metres, amount):
        """Broad brightness variation: noise over `metres` scales the colour's value by up to +-`amount`."""
        vary = self.node("ShaderNodeMapRange", Value=self.noise(self.position, metres, 4, 0.55).outputs["Fac"],
                         **{"From Min":0.35, "From Max":0.65, "To Min":1-amount, "To Max":1+amount})
        return self.tint(colour, vary.outputs["Result"], 1.0)


def image(file, colour=True):
    loaded = bpy.data.images.load(str(file), check_existing=True)
    if loaded.packed_file is None and file.is_relative_to(PROJECT):
        loaded.filepath = bpy.path.relpath(str(file))
    if not colour:
        loaded.colorspace_settings.name = "Non-Color"
        loaded.alpha_mode = "CHANNEL_PACKED"   # weights live in the alpha channel too; never premultiply
    return loaded


def class_colour(graph, cover):
    """Each class's colour in plan metres; natural ones blend two rotated samples so the repeat doesn't show."""
    texture, tile, value, saturation, _ = CLASSES[cover]
    if cover == "water":
        ripple = graph.noise(graph.position, 40, 3).outputs["Fac"]
        return graph.node("ShaderNodeMixRGB", Fac=ripple, Color1=(0.040, 0.050, 0.040, 1), Color2=(0.060, 0.068, 0.050, 1)).outputs["Color"]
    near = graph.texture(texture, tile)
    if cover in NATURAL:
        far = graph.texture(texture, tile*1.37, math.radians(37), (0.31, 0.17))
        switch = graph.node("ShaderNodeMapRange", Value=graph.noise(graph.position, 25).outputs["Fac"],
                            **{"From Min":0.42, "From Max":0.58})
        near = graph.node("ShaderNodeMixRGB", Fac=switch.outputs["Result"], Color1=near, Color2=far).outputs["Color"]
    if cover == "trees":
        # Canopy from above: ~7 m crowns, lit in the middle and shadowed where they meet, with grass for detail.
        crowns = graph.node("ShaderNodeTexVoronoi", Vector=graph.position, Scale=1/7)
        shade = graph.node("ShaderNodeMapRange", Value=crowns.outputs["Distance"],
                           **{"From Max":0.6, "To Min":1.0, "To Max":0.35})
        canopy = graph.node("ShaderNodeValToRGB", Fac=shade.outputs["Result"])
        canopy.color_ramp.elements[0].position = 0.35
        canopy.color_ramp.elements[0].color = (0.012, 0.022, 0.008, 1)
        canopy.color_ramp.elements[1].color = (0.07, 0.11, 0.03, 1)
        graph.canopy = shade.outputs["Result"]
        near = graph.node("ShaderNodeMixRGB", Fac=0.3, Color1=canopy.outputs["Color"], Color2=near).outputs["Color"]
    return graph.tint(near, value, saturation)


# ---- Terrain material
def ground_material():
    graph = Graph("Ground - blended land cover")
    warp = graph.vector("SCALE", graph.vector("SUBTRACT", graph.noise(graph.position, 12, 3).outputs["Color"], (0.5, 0.5, 0.5)),
                        scale=8.0)
    warped = graph.vector("ADD", graph.position, warp)

    def lookup(name, vector):
        scale = (1/extent["width"], 1/extent["height"], 1)
        location = (-extent["x0"]/extent["width"], -extent["y0"]/extent["height"], 0)
        mapping = graph.node("ShaderNodeMapping", Vector=vector, Scale=scale, Location=location)
        node = graph.image(GROUND / f"{field.icao}_ground_weights_{name}.png", mapping.outputs["Vector"], colour=False)
        node.extension = "EXTEND"
        split = graph.node("ShaderNodeSeparateColor", Color=node.outputs["Color"])
        return [split.outputs["Red"], split.outputs["Green"], split.outputs["Blue"], node.outputs["Alpha"]]

    warped_a, warped_b, straight_b = lookup("a", warped), lookup("b", warped), lookup("b", graph.position)
    channels = dict(zip(extent["a"]+extent["b"], warped_a+[warped_b[0]]+straight_b[1:]))
    # Sharpen the blur so edges are crisp but irregular (from the warp), then normalise (grass fills any gap).
    raw = {cover:graph.math("POWER", channels[cover], 3.0) for cover in CLASSES}
    raw["grass"] = graph.math("ADD", raw["grass"], 0.01)
    total = raw["water"]
    for cover in list(CLASSES)[1:]:
        total = graph.math("ADD", total, raw[cover])
    weight = {cover:graph.math("DIVIDE", raw[cover], total) for cover in CLASSES}
    colour, roughness = None, None
    for cover in CLASSES:
        part = graph.vector("SCALE", class_colour(graph, cover), scale=weight[cover])
        colour = part if colour is None else graph.vector("ADD", colour, part)
        rough = graph.math("MULTIPLY", weight[cover], CLASSES[cover][4])
        roughness = rough if roughness is None else graph.math("ADD", roughness, rough)
    graph.set(graph.shader.inputs["Base Color"], graph.variation(colour, 120, 0.12))
    graph.set(graph.shader.inputs["Roughness"], roughness)
    relief = graph.math("MULTIPLY", graph.canopy, weight["trees"])
    bump = graph.node("ShaderNodeBump", Strength=0.5, Distance=1.5, Height=relief)
    graph.set(graph.shader.inputs["Normal"], bump.outputs["Normal"])
    for name in ("a", "b"):
        weights = bpy.data.images[f"{field.icao}_ground_weights_{name}.png"]
        weights.pack()   # _working/ is not in git; the .blend carries its own copy
    graph.mat["source"] = ("Land cover: NAIP 2022 + OSM (classify_landcover.py), weights from prepare_ground.py. "
                           "Textures: ambientCG CC0 1.0 (Grass004, Ground037, Ground072, Asphalt033, Concrete034, Gravel043)")
    return graph.mat


def road_material(kind):
    texture, tile, value, saturation = ROADS[kind]
    graph = Graph(f"Ground - {kind} (CC0 {texture})")
    colour = graph.tint(graph.texture(texture, tile), value, saturation)
    graph.set(graph.shader.inputs["Base Color"], graph.variation(colour, 80, 0.06))
    graph.shader.inputs["Roughness"].default_value = 0.9
    graph.mat["source"] = f"ambientCG {texture} (CC0 1.0): https://ambientcg.com/view?id={texture}"
    return graph.mat


def road_tile(file, target, materials):
    with np.load(file) as data:
        points, normals = data["vertices"], data["normals"]
        kinds = [(kind, data[kind]) for kind in ROADS if kind in data.files and len(data[kind])]
    if not kinds:
        return 0
    faces = np.vstack([faces for _, faces in kinds])
    mesh = bpy.data.meshes.new(file.stem+" mesh")
    mesh.from_pydata(points, [], faces)
    mesh.update()
    for kind, _ in kinds:
        mesh.materials.append(materials[kind])
    mesh.polygons.foreach_set("material_index", np.repeat(np.arange(len(kinds)), [len(f) for _, f in kinds]).astype(np.int32))
    mesh.shade_smooth()
    # The terrain's own normals, one per vertex, so roads shade exactly like the ground under them.
    mesh.attributes.new("custom_normal", "FLOAT_VECTOR", "POINT").data.foreach_set("vector", normals.ravel())
    obj = bpy.data.objects.new(f"{field.icao} roads {file.stem.split('_roads_')[1]}", mesh)
    target.objects.link(obj)
    obj["source"] = f"OSM highways, parking and railways (prepare_ground.py): {file.name}"
    return len(faces)


# ---- Replace the earlier ground
for name in ("Ground by land cover", "Roads, parking and rail"):
    old = bpy.data.collections.get(name)
    if old is not None:
        for obj in list(old.objects):
            mesh = obj.data
            bpy.data.objects.remove(obj, do_unlink=True)
            bpy.data.meshes.remove(mesh)
        if name == "Ground by land cover":
            bpy.data.collections.remove(old)
for name in (f"{field.icao}_ground_weights_a.png", f"{field.icao}_ground_weights_b.png"):
    if bpy.data.images.get(name):
        bpy.data.images.remove(bpy.data.images[name])
material = ground_material()
terrain.data.materials.clear()
terrain.data.materials.append(material)
terrain.hide_render = False
terrain.hide_viewport = False
terrain.hide_set(False)
terrain.pop("superseded_by", None)
terrain["description"] = ("USGS bare-earth terrain, 20 m triangles, with the blended land-cover material "
                          "(apply_ground_textures_blender.py). No aerial imagery on the surface.")
roads = bpy.data.collections.get("Roads, parking and rail")
if roads is None:
    roads = bpy.data.collections.new("Roads, parking and rail")
    terrain.users_collection[0].children.link(roads)
road_materials = {kind:road_material(kind) for kind in ROADS}
road_triangles = sum(road_tile(file, roads, road_materials) for file in tiles)
for old in [m for m in bpy.data.materials if m.users == 0 and m.name.startswith("Ground - ")]:
    bpy.data.materials.remove(old)   # per-class materials of the earlier ground tiles
roads["description"] = "OSM highways (typical widths), parking areas and rail ballast, draped 0.08 m above the terrain."

note = bpy.data.texts.get(f"{field.icao} ground textures - CC0") or bpy.data.texts.new(f"{field.icao} ground textures - CC0")
note.clear()
note.write(
    "Ground: the terrain carries 'Ground - blended land cover'; roads, parking and rail are meshes on top.\n"
    "Land cover: NAIP 2022 imagery + OSM, classified at 2 m by classify_landcover.py; the imagery is never shown.\n"
    f"Weights: {GROUND.name}/{field.icao}_ground_weights_a/b.png, packed into this file "
    f"(blur {extent['blur_sigma_m']} m, natural classes warped ~4 m).\n"
    "Textures: CC0 1.0 from ambientCG (https://ambientcg.com) in blender/textures/ambientcg; water and tree crowns procedural.\n"
    f"Road, parking and rail triangles: {road_triangles}.\n"
    "Re-run prepare_ground.py and apply_ground_textures_blender.py after the land cover or OSM roads change.\n"
    f"Backup of the previous file: {backup.name}\n"
)
if path.stat().st_mtime_ns != original_time:
    raise RuntimeError("The .blend changed while updating; refusing to overwrite another edit")
bpy.ops.wm.save_as_mainfile(filepath=str(path), relative_remap=True)
print("SAVED", path, "BACKUP", backup, "ROAD TRIANGLES", road_triangles, flush=True)
if args.preview:
    scene = bpy.context.scene
    Path(args.preview).mkdir(parents=True, exist_ok=True)
    for cam in [o for o in bpy.data.objects if o.type == "CAMERA"]:
        scene.camera = cam
        scene.render.filepath = str(Path(args.preview) / f"{field.icao}_ground_{cam.name.replace(' ', '_')}.png")
        bpy.ops.render.render(write_still=True)
        print("PREVIEW", scene.render.filepath, flush=True)
