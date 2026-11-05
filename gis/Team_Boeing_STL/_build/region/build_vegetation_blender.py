"""Place every tree of an airfield's 15 NM region as an instance of its native species model, in its own Blender file.

Run: blender --background --factory-startup --python build_vegetation_blender.py -- <ICAO> [--near 4000] [--viewport 0.05]
                                                                               [--viewport-radius 10000]
Needs prepare_region_trees.py and build_vegetation_assets_blender.py.
Writes blender/<ICAO>/<ICAO>_vegetation.blend (replacing it), one collection "<ICAO> vegetation":
  - the species models linked (relative) from blender/assets/vegetation/MO_native_trees.blend, so improving a
    model there updates every scene;
  - one point object per 8 km tile, a vertex per tree (its ground position) with attributes species (0-4), heading
    (radians) and scale (measured height / the model's height);
  - on each, the Geometry Nodes modifier "Trees - native instances": each point becomes its species model, turned
    and scaled. Renders: every tree, the medium models within "Near radius" of the airfield (metres from the scene
    origin), the far ones beyond. The viewport, kept light: far models only, and only "Viewport share" of the trees
    within "Viewport radius" (beyond it the ground's canopy texture shows the woods). All four are modifier inputs.
link_region_blender.py links the collection into blender/<ICAO>/<ICAO>.blend.
"""
import sys
from pathlib import Path

import bpy
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from airfield import PROJECT, ROOT, parse_args  # noqa: E402


def extra(p):
    p.add_argument("--near", type=float, default=4000.0, help="Medium models within this many metres of the airfield")
    p.add_argument("--viewport", type=float, default=0.05, help="Share of trees drawn in the viewport")
    p.add_argument("--viewport-radius", type=float, default=10000.0, help="Viewport draws trees only this close (m)")


args, field = parse_args(__doc__, extra)
folder = ROOT / "_working/region" / field.icao
target = PROJECT / "blender" / field.icao / f"{field.icao}_vegetation.blend"
library = PROJECT / "blender/assets/vegetation/MO_native_trees.blend"
TILE = 8000.0
bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.ops.wm.save_as_mainfile(filepath=str(target))   # saved first, so the library path is relative
scene = bpy.context.scene
root = bpy.data.collections.new(f"{field.icao} vegetation")
scene.collection.children.link(root)
with bpy.data.libraries.load(str(library), link=True, relative=True) as (src, dst):
    dst.collections = [c for c in src.collections if c.startswith("MO native trees - ")]
lods = {c.name.rsplit(" ", 1)[-1]: c for c in dst.collections}
nominal = np.array([child["height_m"] for child in lods["medium"].children], np.float32)


def node_group():
    ng = bpy.data.node_groups.new("Trees - native instances", "GeometryNodeTree")
    ng.interface.new_socket("Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
    near = ng.interface.new_socket("Near radius", in_out="INPUT", socket_type="NodeSocketFloat")
    near.default_value, near.min_value = args.near, 0.0
    share = ng.interface.new_socket("Viewport share", in_out="INPUT", socket_type="NodeSocketFloat")
    share.default_value, share.min_value, share.max_value = args.viewport, 0.0, 1.0
    reach = ng.interface.new_socket("Viewport radius", in_out="INPUT", socket_type="NodeSocketFloat")
    reach.default_value, reach.min_value = args.viewport_radius, 0.0
    ng.interface.new_socket("Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
    n, link = ng.nodes, ng.links.new
    gin, gout = n.new("NodeGroupInput"), n.new("NodeGroupOutput")
    points = n.new("GeometryNodeMeshToPoints")
    link(gin.outputs["Geometry"], points.inputs["Mesh"])
    position = n.new("GeometryNodeInputPosition")
    flat = n.new("ShaderNodeVectorMath")
    flat.operation = "MULTIPLY"
    flat.inputs[1].default_value = (1.0, 1.0, 0.0)
    link(position.outputs[0], flat.inputs[0])
    distance = n.new("ShaderNodeVectorMath")
    distance.operation = "LENGTH"
    link(flat.outputs[0], distance.inputs[0])

    def closer(radius):
        compare = n.new("FunctionNodeCompare")
        compare.data_type, compare.operation = "FLOAT", "LESS_THAN"
        link(distance.outputs["Value"], compare.inputs["A"])
        link(gin.outputs[radius], compare.inputs["B"])
        return compare.outputs[0]

    def boolean(operation, a, b=None):
        node = n.new("FunctionNodeBooleanMath")
        node.operation = operation
        link(a, node.inputs[0])
        if b is not None:
            link(b, node.inputs[1])
        return node.outputs[0]

    # Viewport: a random share of the trees within the viewport radius; renders: all of them.
    viewport = n.new("GeometryNodeIsViewport").outputs[0]
    draw = n.new("FunctionNodeRandomValue")
    draw.data_type = "BOOLEAN"
    link(gin.outputs["Viewport share"], draw.inputs["Probability"])
    keep = boolean("OR", boolean("NOT", viewport), boolean("AND", draw.outputs[0], closer("Viewport radius")))
    kept = n.new("GeometryNodeSeparateGeometry")
    kept.domain = "POINT"
    link(points.outputs["Points"], kept.inputs["Geometry"])
    link(keep, kept.inputs["Selection"])
    # Level of detail: medium models near the airfield in renders only; the viewport draws far models throughout.
    split = n.new("GeometryNodeSeparateGeometry")
    split.domain = "POINT"
    link(kept.outputs["Selection"], split.inputs["Geometry"])
    link(boolean("AND", closer("Near radius"), boolean("NOT", viewport)), split.inputs["Selection"])
    species = n.new("GeometryNodeInputNamedAttribute")
    species.data_type = "INT"
    species.inputs["Name"].default_value = "species"
    heading = n.new("GeometryNodeInputNamedAttribute")
    heading.data_type = "FLOAT"
    heading.inputs["Name"].default_value = "heading"
    scale = n.new("GeometryNodeInputNamedAttribute")
    scale.data_type = "FLOAT"
    scale.inputs["Name"].default_value = "scale"
    turn = n.new("ShaderNodeCombineXYZ")
    link(heading.outputs["Attribute"], turn.inputs["Z"])
    join = n.new("GeometryNodeJoinGeometry")
    for lod, socket in (("medium", "Selection"), ("far", "Inverted")):
        info = n.new("GeometryNodeCollectionInfo")
        info.transform_space = "ORIGINAL"
        info.inputs["Collection"].default_value = lods[lod]
        info.inputs["Separate Children"].default_value = True
        info.inputs["Reset Children"].default_value = True
        place = n.new("GeometryNodeInstanceOnPoints")
        link(split.outputs[socket], place.inputs["Points"])
        link(info.outputs[0], place.inputs["Instance"])
        place.inputs["Pick Instance"].default_value = True
        link(species.outputs["Attribute"], place.inputs["Instance Index"])
        link(turn.outputs[0], place.inputs["Rotation"])
        link(scale.outputs["Attribute"], place.inputs["Scale"])
        link(place.outputs["Instances"], join.inputs[0])
    link(join.outputs[0], gout.inputs["Geometry"])
    return ng


group = node_group()
with np.load(folder / f"{field.icao}_trees.npz") as data:
    trees = {k: data[k] for k in data.files}
x0, y0 = trees["x"].min(), trees["y"].min()
row = ((trees["y"]-y0)//TILE).astype(int)
col = ((trees["x"]-x0)//TILE).astype(int)
total = 0
for r, c in sorted(set(zip(row.tolist(), col.tolist()))):
    sel = np.flatnonzero((row == r) & (col == c))
    mesh = bpy.data.meshes.new(f"{field.icao} trees r{r} c{c}")
    mesh.vertices.add(len(sel))
    mesh.vertices.foreach_set("co", np.column_stack((trees["x"][sel], trees["y"][sel], trees["z"][sel]-0.2)).astype(np.float32).ravel())
    sp = trees["species"][sel].astype(np.int32)
    mesh.attributes.new("species", "INT", "POINT").data.foreach_set("value", sp)
    mesh.attributes.new("heading", "FLOAT", "POINT").data.foreach_set("value", trees["heading"][sel].astype(np.float32))
    mesh.attributes.new("scale", "FLOAT", "POINT").data.foreach_set("value", (trees["height"][sel]/nominal[sp]).astype(np.float32))
    mesh.attributes.new("source", "INT", "POINT").data.foreach_set("value", trees["source"][sel].astype(np.int32))
    obj = bpy.data.objects.new(mesh.name, mesh)
    obj.cycles.use_camera_cull = True
    root.objects.link(obj)
    obj.modifiers.new("Trees - native instances", "NODES").node_group = group
    total += len(sel)
root["description"] = ("Trees from Meta & WRI canopy height 2024 (CC BY 4.0) and the 2017 USGS lidar over the airfield; "
                       "species from USGS NLCD 2021 and ESA WorldCover water (prepare_region_trees.py); models from "
                       "blender/assets/vegetation/MO_native_trees.blend.")
bpy.ops.wm.save_as_mainfile(filepath=str(target), relative_remap=True, compress=True)
print("SAVED", target, "|", total, "trees in", len(root.objects), "tiles | near radius", args.near, "m", flush=True)
