"""The blended land-cover ground material, shared by apply_ground_textures_blender.py (the 10 km scene) and
add_region_blender.py (the 15 NM outer ring): node helpers, hex-tile stochastic texturing and the height-blended
class mix. See apply_ground_textures_blender.py for how the material works. Blender Python only.
"""
import functools

import bpy
import numpy as np

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from airfield import PROJECT  # noqa: E402

LIBRARY = PROJECT / "blender/textures/ambientcg"
# class -> (ambientCG id or None, tile metres, value, saturation, roughness); water and trees are partly procedural
CLASSES = {"water":(None, 0, 1.0, 1.0, 0.06), "trees":("Grass004", 6.0, 1.0, 1.0, 0.95),
           "grass":("Grass004", 2.0, 0.9, 0.8, 0.95), "field":("Ground037", 2.5, 0.82, 0.72, 0.95),
           "soil":("Ground072", 2.0, 0.78, 0.65, 0.95), "asphalt":("Asphalt033", 2.5, 0.95, 0.8, 0.9),
           "concrete":("Concrete034", 1.1, 0.55, 1.0, 0.9), "gravel":("Gravel043", 1.5, 0.85, 0.8, 0.95)}
BLEND_DEPTH = 0.15  # height blend: classes within this much of the highest weight + height show through
GRAIN = 0.1         # how far a texture's light and dark grain lifts or sinks its class at an edge
CROWNS = 0.1        # the same for tree crowns (up) and the gaps between them (down)
SPECULAR = 0.2
WATER_SPECULAR = 0.5   # Specular IOR Level of water: the real ~4 % head-on reflection, rising to a mirror at grazing
HEX_CELL = 2.0    # stochastic-tiling grid size, in texture tiles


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
        colour = graph.node("ShaderNodeMixRGB", Fac=ripple, Color1=(0.026, 0.034, 0.028, 1), Color2=(0.050, 0.052, 0.036, 1))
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
    if cover in ("grass", "field"):
        # Patchy growth: lighter and darker patches (~30 m) and broad drifts yellower or greener (~70 m).
        near = graph.variation(near, 30, 0.10)
        drift = graph.node("ShaderNodeMapRange", Value=graph.noise(graph.position, 70, 2).outputs["Fac"],
                           **{"From Min":0.35, "From Max":0.65, "To Min":0.488, "To Max":0.512})
        near = graph.node("ShaderNodeHueSaturation", Color=near, Hue=drift.outputs["Result"]).outputs["Color"]
    return graph.tint(near, value, saturation), height


# ---- Terrain material
def ground_material(name, folder, prefix, extent, source):
    """The blended land-cover material from two weight images <prefix>_a.png and _b.png in `folder` (packed into
    the .blend), covering `extent` (Blender metres: x0, y0, width, height; class names "a" and "b")."""
    graph = Graph(name)

    def lookup(name, vector):
        scale = (1/extent["width"], 1/extent["height"], 1)
        location = (-extent["x0"]/extent["width"], -extent["y0"]/extent["height"], 0)
        mapping = graph.node("ShaderNodeMapping", Vector=vector, Scale=scale, Location=location)
        node = graph.image(folder / f"{prefix}_{name}.png", mapping.outputs["Vector"], colour=False)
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
    # Water: wind ripples (a few metres and a few tens), and its own reflectivity.
    ripple = graph.math("ADD", graph.math("MULTIPLY", graph.noise(graph.position, 3, 3).outputs["Fac"], 0.6),
                        graph.math("MULTIPLY", graph.noise(graph.position, 25, 2).outputs["Fac"], 0.4))
    waves = graph.node("ShaderNodeBump", Strength=0.35, Distance=0.05, Height=graph.math("MULTIPLY", ripple, weight["water"]),
                       Normal=bump.outputs["Normal"])
    graph.set(graph.shader.inputs["Normal"], waves.outputs["Normal"])
    graph.set(graph.shader.inputs["Specular IOR Level"], graph.math("ADD", SPECULAR,
                                                                    graph.math("MULTIPLY", weight["water"], WATER_SPECULAR-SPECULAR)))
    for part in ("a", "b"):
        bpy.data.images[f"{prefix}_{part}.png"].pack()   # _working/ is not in git; the .blend carries its own copy
    graph.mat["source"] = source+(" Textures: ambientCG CC0 1.0 (Grass004, Ground037, Ground072, Asphalt033, "
                                  "Concrete034, Gravel043)")
    return graph.mat
