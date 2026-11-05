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
import json
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path

import bpy
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from airfield import parse_args  # noqa: E402
sys.path.insert(0, str(Path(__file__).resolve().parent))
from ground_shader import Graph, ground_material  # noqa: E402

args, field = parse_args(__doc__, lambda p: p.add_argument("--preview", help="Render the scene cameras into this folder"))
path = Path(bpy.data.filepath)
assert path.name == f"{field.icao}.blend", f"Open blender/{field.icao}/{field.icao}.blend, not {path.name}"
GROUND = field.work / "ground"
ROADS = {"road":("Asphalt033", 2.5, 0.72, 0.6), "parking":("Asphalt033", 2.5, 0.9, 0.6), "rail":("Gravel043", 1.5, 0.7, 0.7)}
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
material = ground_material("Ground - blended land cover", GROUND, f"{field.icao}_ground_weights", extent,
                           "Land cover: NAIP 2022 + OSM (classify_landcover.py), weights from prepare_ground.py.")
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
