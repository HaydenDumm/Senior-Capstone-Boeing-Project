"""Texture an airfield scene's ground the way a flight sim does: one blended land-cover material on the terrain,
with crisp roads, parking and rail ballast draped on top, in place.

Run: blender --background blender/<ICAO>/<ICAO>.blend --python apply_ground_textures_blender.py -- <ICAO> [--preview DIR]
Needs prepare_ground.py.
Terrain: the 20 m terrain mesh gets 'Ground - blended land cover'. Two weight images from prepare_ground.py (packed
into the .blend) say how much of each class (water, trees, grass, field, soil, asphalt, concrete, gravel) covers each
point; prepare_ground.py has already warped, widened and broken up the natural classes' edges in them, so the
shader only looks them up. The weights are then height-blended: each class adds its height (its texture's own light
and dark grain; tree crowns for trees) to its weight, and only classes within BLEND_DEPTH of the highest count. Where two classes meet, grass tufts, soil patches and crowns poke through
each other instead of cross-fading. They blend one tiling texture per class in plan metres (CC0 ambientCG; water
and tree crowns procedural), each tinted to a muted palette.
Repeats are hidden by hex-tile stochastic texturing (Heitz & Neyret 2018; Mikkelsen 2022): the plane is split into
a triangle grid about two texture tiles across, each grid corner gets a random rotation and offset, and every point
blends three samples, one per corner of its triangle, weighted towards the nearest corner.
Roads: one mesh per 2.5 km tile in 01_TERRAIN / Roads, parking and rail, 0.08 m above the terrain.
Airfield paint (04_MARKINGS: runway markings, designations, taxiway centre-line guides) is lowered to 1.5 cm above
the pavement (once; each object records its height in "paint_lift") and gets the same worn paint: grit and patchy
wear that let the pavement show through, and a fine speckle.
Everything is matte (roughness ~0.9, low specular); water is dark and muddy with a soft sheen. Textures are referenced from
blender/textures/ambientcg (relative paths). Re-run after prepare_ground.py: it replaces the ground material, the road
meshes and the per-class ground tiles of earlier versions. Backs the .blend up first.
"""
import functools
import json
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path

import bpy
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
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
ROADS = {"road":("Asphalt033", 2.5, 0.72, 0.6), "parking":("Asphalt033", 2.5, 0.9, 0.6), "rail":("Gravel043", 1.5, 0.7, 0.7)}
BLEND_DEPTH = 0.15  # height blend: classes within this much of the highest weight + height show through
GRAIN = 0.1         # how far a texture's light and dark grain lifts or sinks its class at an edge
CROWNS = 0.1        # the same for tree crowns (up) and the gaps between them (down)
SPECULAR = 0.2
HEX_CELL = 2.0    # stochastic-tiling grid size, in texture tiles
LANE = 3.5        # metres per marked lane (prepare_ground.py)
PAINT_LIFT = 0.115   # airfield paint height above the terrain: 1.5 cm over the 0.10 m pavement
PAINT = {"Runway - white pavement paint":(0.78, 0.78, 0.76), "Runway - yellow pavement paint":(0.58, 0.42, 0.06),
         "Taxiway - yellow centerline guide paint":(0.58, 0.42, 0.06)}
LANE_ATTRIBUTES = ("lane_u", "lane_v", "half_width", "marked_half", "style", "junction")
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
    def __init__(self, name, in_place=False):
        """A fresh material; with `in_place`, the existing one's nodes are rebuilt so objects keep using it."""
        existing = bpy.data.materials.get(name)
        if existing and in_place:
            self.mat = existing
            self.mat.node_tree.nodes.clear()
            self.nodes, self.links = self.mat.node_tree.nodes, self.mat.node_tree.links
            self.shader = self.nodes.new("ShaderNodeBsdfPrincipled")
            self.links.new(self.shader.outputs["BSDF"], self.nodes.new("ShaderNodeOutputMaterial").inputs["Surface"])
        else:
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

    def texture(self, texture, tile):
        """The texture's colour tiled every `tile` metres, without a visible repeat (hex-tile stochastic texturing)."""
        hex_tiles = self.nodes.new("ShaderNodeGroup")
        hex_tiles.node_tree = hex_tiling()
        self.set(hex_tiles.inputs["Vector"], self.position)
        hex_tiles.inputs["Cell"].default_value = tile*HEX_CELL
        hex_tiles.inputs["Tile"].default_value = tile
        file = next((LIBRARY / texture).glob("*_Color.jpg"))
        colour = None
        for k in (1, 2, 3):
            sample = self.image(file, hex_tiles.outputs[f"UV{k}"]).outputs["Color"]
            part = self.vector("SCALE", sample, scale=hex_tiles.outputs[f"W{k}"])
            colour = part if colour is None else self.vector("ADD", colour, part)
        return colour

    def tint(self, colour, value, saturation):
        return self.node("ShaderNodeHueSaturation", Color=colour, Value=value, Saturation=saturation).outputs["Color"]

    def variation(self, colour, metres, amount):
        """Broad brightness variation: noise over `metres` scales the colour's value by up to +-`amount`."""
        vary = self.node("ShaderNodeMapRange", Value=self.noise(self.position, metres, 4, 0.55).outputs["Fac"],
                         **{"From Min":0.35, "From Max":0.65, "To Min":1-amount, "To Max":1+amount})
        return self.tint(colour, vary.outputs["Result"], 1.0)


def hex_tiling():
    """Node group: three UVs and weights for hex-tile stochastic texturing of plan coordinates (shared by all)."""
    group = bpy.data.node_groups.get("Ground - hex tiling")
    if group is not None:
        return group
    group = bpy.data.node_groups.new("Ground - hex tiling", "ShaderNodeTree")
    for name, kind in (("Vector", "NodeSocketVector"), ("Cell", "NodeSocketFloat"), ("Tile", "NodeSocketFloat")):
        group.interface.new_socket(name, in_out="INPUT", socket_type=kind)
    for k in (1, 2, 3):
        group.interface.new_socket(f"UV{k}", in_out="OUTPUT", socket_type="NodeSocketVector")
    for k in (1, 2, 3):
        group.interface.new_socket(f"W{k}", in_out="OUTPUT", socket_type="NodeSocketFloat")
    nodes, links = group.nodes, group.links
    inputs, outputs = nodes.new("NodeGroupInput"), nodes.new("NodeGroupOutput")

    def m(operation, a, b=None):
        node = nodes.new("ShaderNodeMath")
        node.operation = operation
        for i, value in enumerate((a, b)):
            if isinstance(value, bpy.types.NodeSocket):
                links.new(value, node.inputs[i])
            elif value is not None:
                node.inputs[i].default_value = value
        return node.outputs[0]

    def combine(x, y):
        node = nodes.new("ShaderNodeCombineXYZ")
        for axis, value in (("X", x), ("Y", y)):
            if isinstance(value, bpy.types.NodeSocket):
                links.new(value, node.inputs[axis])
            else:
                node.inputs[axis].default_value = value
        return node.outputs["Vector"]

    # Skew the plane onto a grid of equilateral triangles about `Cell` metres across (Heitz & Neyret's TriangleGrid).
    split = nodes.new("ShaderNodeSeparateXYZ")
    links.new(inputs.outputs["Vector"], split.inputs["Vector"])
    density = m("DIVIDE", 3.464, inputs.outputs["Cell"])
    x, y = m("MULTIPLY", split.outputs["X"], density), m("MULTIPLY", split.outputs["Y"], density)
    skew_x, skew_y = m("SUBTRACT", x, m("MULTIPLY", y, 0.57735)), m("MULTIPLY", y, 1.1547)
    base_x, base_y = m("FLOOR", skew_x), m("FLOOR", skew_y)
    fx, fy = m("SUBTRACT", skew_x, base_x), m("SUBTRACT", skew_y, base_y)
    z = m("SUBTRACT", m("SUBTRACT", 1.0, fx), fy)
    up = m("GREATER_THAN", z, 0.0)
    down = m("SUBTRACT", 1.0, up)
    corners = [(m("ADD", base_x, down), m("ADD", base_y, down)),
               (m("ADD", base_x, down), m("ADD", base_y, up)),
               (m("ADD", base_x, up), m("ADD", base_y, down))]
    weights = [m("ABSOLUTE", z),
               m("ADD", m("MULTIPLY", up, fy), m("MULTIPLY", down, m("SUBTRACT", 1.0, fy))),
               m("ADD", m("MULTIPLY", up, fx), m("MULTIPLY", down, m("SUBTRACT", 1.0, fx)))]
    # Each corner: a random rotation and offset of the texture. Weights cubed and normalised, so one sample dominates
    # away from the corners' midpoints and the blend doesn't wash out the texture's contrast.
    weights = [m("POWER", w, 3.0) for w in weights]
    total = m("ADD", m("ADD", weights[0], weights[1]), weights[2])
    for k, ((cx, cy), weight) in enumerate(zip(corners, weights), start=1):
        noise = nodes.new("ShaderNodeTexWhiteNoise")
        noise.noise_dimensions = "3D"
        links.new(combine(cx, cy), noise.inputs["Vector"])
        random = nodes.new("ShaderNodeSeparateColor")
        links.new(noise.outputs["Color"], random.inputs["Color"])
        rotate = nodes.new("ShaderNodeVectorRotate")
        rotate.rotation_type = "Z_AXIS"
        links.new(inputs.outputs["Vector"], rotate.inputs["Vector"])
        links.new(m("MULTIPLY", random.outputs["Blue"], 6.2832), rotate.inputs["Angle"])
        scale = nodes.new("ShaderNodeVectorMath")
        scale.operation = "DIVIDE"
        links.new(rotate.outputs["Vector"], scale.inputs[0])
        links.new(combine(inputs.outputs["Tile"], inputs.outputs["Tile"]), scale.inputs[1])
        shift = nodes.new("ShaderNodeVectorMath")
        shift.operation = "ADD"
        links.new(scale.outputs["Vector"], shift.inputs[0])
        links.new(combine(random.outputs["Red"], random.outputs["Green"]), shift.inputs[1])
        links.new(shift.outputs["Vector"], outputs.inputs[f"UV{k}"])
        links.new(m("DIVIDE", weight, total), outputs.inputs[f"W{k}"])
    return group


def image(file, colour=True):
    loaded = bpy.data.images.load(str(file), check_existing=True)
    if loaded.packed_file is None and file.is_relative_to(PROJECT):
        loaded.filepath = bpy.path.relpath(str(file))
    if not colour:
        loaded.colorspace_settings.name = "Non-Color"
        loaded.alpha_mode = "CHANNEL_PACKED"   # weights live in the alpha channel too; never premultiply
    return loaded


@functools.cache
def mean_luminance(texture):
    """Mean linear luminance of a texture's colour map, so its grain can be measured against it."""
    loaded = image(next((LIBRARY / texture).glob("*_Color.jpg")))
    pixels = np.empty(len(loaded.pixels), np.float32)
    loaded.pixels.foreach_get(pixels)
    rgb = pixels.reshape(-1, 4)[:, :3]
    linear = np.where(rgb <= 0.04045, rgb/12.92, ((rgb+0.055)/1.055)**2.4)   # pixels are stored sRGB
    return float((linear @ [0.2126, 0.7152, 0.0722]).mean())


def class_colour(graph, cover):
    """Each class's colour in plan metres, stochastically tiled so the repeat doesn't show, and its height for the
    height blend: the texture's grain relative to its mean."""
    texture, tile, value, saturation, _ = CLASSES[cover]
    if cover == "water":
        ripple = graph.noise(graph.position, 40, 3).outputs["Fac"]
        colour = graph.node("ShaderNodeMixRGB", Fac=ripple, Color1=(0.040, 0.050, 0.040, 1), Color2=(0.060, 0.068, 0.050, 1))
        return colour.outputs["Color"], 0.0
    near = graph.texture(texture, tile)
    m = graph.math
    grain = m("SUBTRACT", m("DIVIDE", graph.node("ShaderNodeRGBToBW", Color=near).outputs["Val"], mean_luminance(texture)), 1.0)
    height = m("MULTIPLY", grain, GRAIN)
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
        height = m("ADD", height, m("MULTIPLY", m("SUBTRACT", graph.canopy, 0.65), 2*CROWNS))   # crowns up, gaps down
    return graph.tint(near, value, saturation), height


# ---- Terrain material
def ground_material():
    graph = Graph("Ground - blended land cover")

    def lookup(name, vector):
        scale = (1/extent["width"], 1/extent["height"], 1)
        location = (-extent["x0"]/extent["width"], -extent["y0"]/extent["height"], 0)
        mapping = graph.node("ShaderNodeMapping", Vector=vector, Scale=scale, Location=location)
        node = graph.image(GROUND / f"{field.icao}_ground_weights_{name}.png", mapping.outputs["Vector"], colour=False)
        node.extension = "EXTEND"
        split = graph.node("ShaderNodeSeparateColor", Color=node.outputs["Color"])
        return [split.outputs["Red"], split.outputs["Green"], split.outputs["Blue"], node.outputs["Alpha"]]

    channels = dict(zip(extent["a"]+extent["b"], lookup("a", graph.position)+lookup("b", graph.position)))
    m = graph.math
    colours, score = {}, {}
    for cover in CLASSES:
        colours[cover], height = class_colour(graph, cover)
        score[cover] = m("ADD", channels[cover], height)
    # Height blend: only classes within BLEND_DEPTH of the highest score show, so edges are ragged but not mushy.
    top = None
    for cover in CLASSES:
        top = score[cover] if top is None else m("MAXIMUM", top, score[cover])
    raw = {cover:m("MAXIMUM", m("SUBTRACT", m("ADD", score[cover], BLEND_DEPTH), top), 0.0) for cover in CLASSES}
    total = None
    for cover in CLASSES:
        total = raw[cover] if total is None else m("ADD", total, raw[cover])
    weight = {cover:m("DIVIDE", raw[cover], total) for cover in CLASSES}
    colour, roughness = None, None
    for cover in CLASSES:
        part = graph.vector("SCALE", colours[cover], scale=weight[cover])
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
    grain = graph.texture(texture, tile)
    colour = graph.variation(graph.tint(grain, value, saturation), 80, 0.06)
    graph.shader.inputs["Roughness"].default_value = 0.9
    # The surface's own grain as a fine bump, so paint and asphalt share the same texture up close.
    bump = graph.node("ShaderNodeBump", Strength=0.35, Distance=0.004,
                      Height=graph.node("ShaderNodeRGBToBW", Color=grain).outputs["Val"])
    graph.set(graph.shader.inputs["Normal"], bump.outputs["Normal"])
    if kind == "road":
        colour = lane_markings(graph, colour)
    # Aggregate speckle over asphalt and paint alike (the asphalt photo is very even): +-15 % at a centimetre scale.
    speckle = graph.node("ShaderNodeMapRange", Value=graph.noise(graph.position, 0.012, 2).outputs["Fac"],
                         **{"From Min":0.35, "From Max":0.65, "To Min":0.85, "To Max":1.15}).outputs["Result"]
    colour = graph.tint(colour, speckle, 1.0)
    graph.set(graph.shader.inputs["Base Color"], colour)
    graph.mat["source"] = f"ambientCG {texture} (CC0 1.0): https://ambientcg.com/view?id={texture}"
    return graph.mat


def lane_markings(graph, asphalt):
    """US-style paint from the road meshes' lane attributes (prepare_ground.py): white edge lines just outside the
    marked lanes, a double yellow centre line on two-way roads, a yellow left edge on one-way roads and dashed white
    lane dividers (3 m dash, 9 m gap). Unmarked roads (style 0) and junctions get none.
    The paint is part of the road surface, not a flat overlay: soft edges, fine grit and patchy wear let the asphalt
    show through, the asphalt's own light and dark grain carries into the paint, and paint is a little less rough."""
    m = graph.math
    a = {}
    for name in LANE_ATTRIBUTES:
        node = graph.nodes.new("ShaderNodeAttribute")
        node.attribute_name = name
        a[name] = node.outputs["Fac"]
    u, half = a["lane_u"], a["marked_half"]
    across = m("ABSOLUTE", u)
    marked = m("GREATER_THAN", a["style"], 0.5)
    oneway = m("GREATER_THAN", a["style"], 1.5)
    twoway = m("SUBTRACT", marked, oneway)

    def stripe(distance, half_width):
        """1 on a line `half_width` either side of `distance` = 0, fading over 2 cm at its edges."""
        fade = graph.node("ShaderNodeMapRange", Value=m("ABSOLUTE", distance),
                          **{"From Min":half_width-0.02, "From Max":half_width+0.02, "To Min":1.0, "To Max":0.0})
        fade.interpolation_type = "SMOOTHSTEP"
        return fade.outputs["Result"]

    edge_at = m("MINIMUM", m("ADD", half, 0.15), m("SUBTRACT", a["half_width"], 0.25))
    edge = m("MULTIPLY", stripe(m("SUBTRACT", across, edge_at), 0.075), marked)
    left_edge = m("MULTIPLY", m("MULTIPLY", edge, oneway), m("GREATER_THAN", u, 0.0))
    centre = m("MULTIPLY", stripe(m("SUBTRACT", across, 0.12), 0.06), twoway)
    lanes = m("DIVIDE", m("ADD", u, half), LANE)
    divider = stripe(m("MULTIPLY", m("SUBTRACT", m("FRACT", m("ADD", lanes, 0.5)), 0.5), LANE), 0.075)
    dashed = m("LESS_THAN", m("FRACT", m("DIVIDE", a["lane_v"], 12.0)), 0.25)
    inside = m("LESS_THAN", across, m("SUBTRACT", half, 0.5))
    off_centre = m("MAXIMUM", oneway, m("GREATER_THAN", across, 0.5))   # two-way centres are the double yellow
    divider = m("MULTIPLY", m("MULTIPLY", m("MULTIPLY", divider, dashed), m("MULTIPLY", inside, off_centre)), marked)
    clear = m("SUBTRACT", 1.0, m("MINIMUM", a["junction"], 1.0))
    # Wear: fine grit (a few cm) and broad patches (metres) where traffic has scrubbed the paint thin.
    grit = graph.node("ShaderNodeMapRange", Value=graph.noise(graph.position, 0.05, 4, 0.7).outputs["Fac"],
                      **{"From Min":0.4, "From Max":0.62, "To Min":0.2, "To Max":1.0}).outputs["Result"]
    patches = graph.node("ShaderNodeMapRange", Value=graph.noise(graph.position, 4.0, 3).outputs["Fac"],
                         **{"From Min":0.4, "From Max":0.6, "To Min":0.45, "To Max":1.0}).outputs["Result"]
    paint = m("MULTIPLY", clear, m("MULTIPLY", grit, patches))
    white = m("MULTIPLY", m("MINIMUM", m("ADD", m("SUBTRACT", edge, left_edge), divider), 1.0), paint)
    yellow = m("MULTIPLY", m("MINIMUM", m("ADD", left_edge, centre), 1.0), paint)
    # The asphalt's grain, relative to its average, carried into the paint colour.
    grain = graph.vector("SCALE", asphalt, scale=1/0.05)
    colour = graph.node("ShaderNodeMixRGB", Fac=white, Color1=asphalt, Color2=_multiply(graph, (0.58, 0.58, 0.56), grain)).outputs["Color"]
    colour = graph.node("ShaderNodeMixRGB", Fac=yellow, Color1=colour, Color2=_multiply(graph, (0.58, 0.42, 0.06), grain)).outputs["Color"]
    painted = m("MINIMUM", m("ADD", white, yellow), 1.0)
    graph.set(graph.shader.inputs["Roughness"], m("SUBTRACT", 0.9, m("MULTIPLY", painted, 0.2)))
    return colour


def _multiply(graph, rgb, grain):
    """Paint colour times the asphalt grain (60 %), so the surface's light and dark flecks show in it."""
    node = graph.nodes.new("ShaderNodeMixRGB")
    node.blend_type = "MULTIPLY"
    node.inputs["Fac"].default_value = 0.6
    node.inputs["Color1"].default_value = (*rgb, 1)
    graph.links.new(grain, node.inputs["Color2"])
    return node.outputs["Color"]


def road_tile(file, target, materials):
    with np.load(file) as data:
        points, normals = data["vertices"], data["normals"]
        kinds = [(kind, data[kind]) for kind in ROADS if kind in data.files and len(data[kind])]
        lanes = {name:data[name] for name in LANE_ATTRIBUTES}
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
    for name, values in lanes.items():   # lane coordinates for the painted markings
        mesh.attributes.new(name, "FLOAT", "POINT").data.foreach_set("value", values)
    obj = bpy.data.objects.new(f"{field.icao} roads {file.stem.split('_roads_')[1]}", mesh)
    target.objects.link(obj)
    obj["source"] = f"OSM highways, parking and railways (prepare_ground.py): {file.name}"
    return len(faces)


def airfield_paint():
    """Worn paint for the airfield markings, 1.5 cm above the pavement; returns how many objects were lowered."""
    for name, rgb in PAINT.items():
        if bpy.data.materials.get(name) is None:
            continue
        graph = Graph(name, in_place=True)
        grit = graph.node("ShaderNodeMapRange", Value=graph.noise(graph.position, 0.05, 4, 0.7).outputs["Fac"],
                          **{"From Min":0.4, "From Max":0.62, "To Min":0.6, "To Max":1.0}).outputs["Result"]
        patches = graph.node("ShaderNodeMapRange", Value=graph.noise(graph.position, 4.0, 3).outputs["Fac"],
                             **{"From Min":0.4, "From Max":0.6, "To Min":0.8, "To Max":1.0}).outputs["Result"]
        speckle = graph.node("ShaderNodeMapRange", Value=graph.noise(graph.position, 0.012, 2).outputs["Fac"],
                             **{"From Min":0.35, "From Max":0.65, "To Min":0.85, "To Max":1.15}).outputs["Result"]
        graph.set(graph.shader.inputs["Base Color"], graph.tint((*rgb, 1), speckle, 1.0))
        graph.set(graph.shader.inputs["Alpha"], graph.math("MULTIPLY", grit, patches))   # worn spots show the pavement
        graph.shader.inputs["Roughness"].default_value = 0.7
        graph.mat.diffuse_color = (*rgb, 1)
        graph.mat["source"] = "Worn pavement paint (apply_ground_textures_blender.py): grit, patches, speckle"
    markings = bpy.data.collections.get("04_MARKINGS")
    moved = 0
    for obj in (markings.all_objects if markings else []):
        if obj.type != "MESH":
            continue
        # Scenes built before paint heights were recorded: markings at 0.14 m, letters and guides at 0.145 m.
        current = obj.get("paint_lift", 0.145 if obj.get("end_id") or "centerline guides" in obj.name else 0.14)
        if abs(current-PAINT_LIFT) > 1e-4:
            co = np.empty(len(obj.data.vertices)*3)
            obj.data.vertices.foreach_get("co", co)
            co[2::3] += PAINT_LIFT-current
            obj.data.vertices.foreach_set("co", co)
            obj.data.update()
            moved += 1
        obj["paint_lift"] = PAINT_LIFT
    return moved


# ---- Replace the earlier ground
if bpy.data.node_groups.get("Ground - hex tiling"):
    bpy.data.node_groups.remove(bpy.data.node_groups["Ground - hex tiling"])   # rebuild with this script's version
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
lowered = airfield_paint()
for old in [m for m in bpy.data.materials if m.users == 0 and m.name.startswith("Ground - ")]:
    bpy.data.materials.remove(old)   # per-class materials of the earlier ground tiles
roads["description"] = "OSM highways (typical widths), parking areas and rail ballast, draped 0.08 m above the terrain."

note = bpy.data.texts.get(f"{field.icao} ground textures - CC0") or bpy.data.texts.new(f"{field.icao} ground textures - CC0")
note.clear()
note.write(
    "Ground: the terrain carries 'Ground - blended land cover'; roads, parking and rail are meshes on top.\n"
    "Land cover: NAIP 2022 imagery + OSM, classified at 2 m by classify_landcover.py; the imagery is never shown.\n"
    f"Weights: {GROUND.name}/{field.icao}_ground_weights_a/b.png, packed into this file "
    f"(natural blur {extent['natural_blur_m']} (sigma m, share), warp {extent['warp_m']} m; water and pavement "
    f"{extent['sharp_blur_m']} m; height-blended in the shader).\n"
    "Textures: CC0 1.0 from ambientCG (https://ambientcg.com) in blender/textures/ambientcg; water and tree crowns procedural.\n"
    f"Road, parking and rail triangles: {road_triangles}.\n"
    "Re-run prepare_ground.py and apply_ground_textures_blender.py after the land cover or OSM roads change.\n"
    f"Backup of the previous file: {backup.name}\n"
)
if path.stat().st_mtime_ns != original_time:
    raise RuntimeError("The .blend changed while updating; refusing to overwrite another edit")
bpy.ops.wm.save_as_mainfile(filepath=str(path), relative_remap=True)
print("SAVED", path, "BACKUP", backup, "ROAD TRIANGLES", road_triangles, "PAINT LOWERED", lowered, flush=True)
if args.preview:
    scene = bpy.context.scene
    Path(args.preview).mkdir(parents=True, exist_ok=True)
    for cam in [o for o in bpy.data.objects if o.type == "CAMERA"]:
        scene.camera = cam
        scene.render.filepath = str(Path(args.preview) / f"{field.icao}_ground_{cam.name.replace(' ', '_')}.png")
        bpy.ops.render.render(write_still=True)
        print("PREVIEW", scene.render.filepath, flush=True)
