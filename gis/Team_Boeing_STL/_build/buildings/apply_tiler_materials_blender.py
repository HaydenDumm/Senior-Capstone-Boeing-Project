"""Move the OSM buildings' Kit materials onto Andrew's repeater-tiler system, with our own textures, in place.

Run: blender --background blender/<ICAO>/<ICAO>.blend --python apply_tiler_materials_blender.py -- <ICAO>
Andrew's system (blender/textures/boeing/repeater_tiler_material.blend) tiles a base texture by position, with no UV
map, and stamps windows and doors as repeating decals with his group "NodeGroup" (position -> shifted, scaled ->
modulo the spacing). His own images are not ours to ship, so his method is used with our textures:
  - orientation-free walls and roofs (CC0 brick, stucco and roof gravel, TILED below) are tiled by world position,
    box-projected, at the material's own tile size (brick courses stay level); their tangent-space normal maps, which
    need UVs, become a light bump from the colour;
  - every wall with painted windows gets them as decals instead: our house_window.png
    (blender/textures/decals/make_building_decals.py), stamped by a copy of Andrew's group that reads the wall's
    Openings coordinates (bays along the wall, metres above the floor) instead of world position, so windows sit on
    each building's own floors and bays whatever its ground height: a 1.0 x 1.3 m window per 3.2 m bay, rows from
    0.9 m and 3.9 m;
  - directional textures (corrugated metal ribs, lap-siding boards, shingle tabs) keep their wall- and roof-aligned
    coordinates: by world position they would run at an angle on every building not square to the grid.
The materials keep their names, per-building colours and every other node, so every building and merged tile that
uses them changes at once and geometry is untouched. Re-runnable. Backs the .blend up first.
"""
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path

import bpy

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from airfield import PROJECT, parse_args  # noqa: E402

TILED = ("Kit - red brick (CC0 Bricks085)", "Kit - stucco (CC0 PaintedPlaster017)", "Kit - flat roof (CC0 Gravel023)",
         "Kit - airport flat roof (CC0 Gravel023)")
BAY_WINDOW = (0.34, 0.32)              # bays: the window starts 0.34 into a bay and is 0.32 of it wide (1.0 m of 3.2)
ROWS = (0.9, 1.3, 3.0, 6.0)            # metres: first sill, window height, floor to floor, top of the window rows
args, field = parse_args(__doc__)
path = Path(bpy.data.filepath)
assert path.name == f"{field.icao}.blend", f"Open blender/{field.icao}/{field.icao}.blend, not {path.name}"
backup = path.parent / "backups" / f"{field.icao}_before_tiler_{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}.blend"
backup.parent.mkdir(exist_ok=True)
shutil.copy2(path, backup)

# Andrew's decal group, and a copy that reads given coordinates instead of world position
if "NodeGroup" not in bpy.data.node_groups:
    with bpy.data.libraries.load(str(PROJECT / "blender/textures/boeing/repeater_tiler_material.blend"), link=False) as (src, dst):
        dst.node_groups = ["NodeGroup"]
DECAL = bpy.data.node_groups.get("NodeGroup (coordinates)")
if DECAL is None:
    DECAL = bpy.data.node_groups["NodeGroup"].copy()
    DECAL.name = "NodeGroup (coordinates)"
    DECAL.interface.new_socket("Coordinates", in_out="INPUT", socket_type="NodeSocketVector")
    geo = next(n for n in DECAL.nodes if n.bl_idname == "ShaderNodeNewGeometry")
    gin = next(n for n in DECAL.nodes if n.bl_idname == "NodeGroupInput")
    for link in list(geo.outputs["Position"].links):
        DECAL.links.new(gin.outputs["Coordinates"], link.to_socket)
    DECAL.nodes.remove(geo)
window_image = bpy.data.images.load(str(PROJECT / "blender/textures/decals/house_window.png"), check_existing=True)
window_image.filepath = bpy.path.relpath(window_image.filepath)


def math(nodes, links, op, a, b=0.0):
    node = nodes.new("ShaderNodeMath")
    node.operation = op
    for sock, v in zip(node.inputs, (a, b)):
        if isinstance(v, (int, float)):
            sock.default_value = v
        else:
            links.new(v, sock)
    return node.outputs[0]


def tile_by_position(mat):
    """Image textures read world position / tile size, box-projected; normal maps become a bump from the colour."""
    nodes, links = mat.node_tree.nodes, mat.node_tree.links
    tile = float(mat.get("tile_metres", 1.0))
    uv = next((n for n in nodes if n.type == "UVMAP" and n.uv_map == "Building metres"), None)
    if uv is None or mat.get("tiler") == "position":
        return False
    pos = nodes.new("ShaderNodeNewGeometry")
    scale = nodes.new("ShaderNodeVectorMath")
    scale.operation = "SCALE"
    scale.inputs["Scale"].default_value = 1.0/tile
    links.new(pos.outputs["Position"], scale.inputs[0])
    for link in list(uv.outputs["UV"].links):
        target = link.to_node
        if target.type == "MAPPING":                  # UV aspect (u, v) -> world (x, y along, z up)
            sx, sy, _ = target.inputs["Scale"].default_value
            target.inputs["Scale"].default_value = (sx, sx, sy)
        links.new(scale.outputs["Vector"], link.to_socket)
    for n in nodes:
        if n.type == "TEX_IMAGE":
            n.projection, n.projection_blend = "BOX", 0.2
    shader = nodes.get("Principled BSDF")
    for nm in [n for n in nodes if n.type == "NORMAL_MAP"]:
        nodes.remove(nm)
    colour_tex = next((n for n in nodes if n.type == "TEX_IMAGE" and "_Color" in (n.image.name if n.image else "")), None)
    if colour_tex is not None:
        bw = nodes.new("ShaderNodeRGBToBW")
        links.new(colour_tex.outputs["Color"], bw.inputs["Color"])
        bump = nodes.new("ShaderNodeBump")
        bump.inputs["Strength"].default_value = 0.2
        links.new(bw.outputs["Val"], bump.inputs["Height"])
        links.new(bump.outputs["Normal"], shader.inputs["Normal"])
    mat["tiler"] = "position"
    return True


def window_decals(mat):
    """Replace the painted windows with Andrew's repeater stamping our window decal on the Openings coordinates."""
    nodes, links = mat.node_tree.nodes, mat.node_tree.links
    shader = nodes.get("Principled BSDF")
    mix = next((l.from_node for l in links if l.to_socket == shader.inputs["Base Color"] and l.from_node.type == "MIX_RGB"
                and l.from_node.inputs["Fac"].is_linked and l.from_node.inputs["Color2"].is_linked), None)
    openings = next((n for n in nodes if n.type == "UVMAP" and n.uv_map == "Openings"), None)
    if mix is None or openings is None:
        return False
    old = mix.inputs["Color2"].links[0].from_node
    if old.type == "TEX_IMAGE" and old.image == window_image:
        return False                                  # done already
    split = nodes.new("ShaderNodeSeparateXYZ")
    links.new(openings.outputs["UV"], split.inputs["Vector"])
    coords = nodes.new("ShaderNodeCombineXYZ")
    links.new(split.outputs["X"], coords.inputs["X"])
    links.new(split.outputs["Y"], coords.inputs["Y"])
    group = nodes.new("ShaderNodeGroup")
    group.node_tree = DECAL
    sill, height, storey, top = ROWS
    start, width = BAY_WINDOW
    group.inputs[0].default_value = (start, sill, 0.0)                     # Texture Location X/Y/Z
    group.inputs[1].default_value = (width, height, 1.0)                   # Texture Scale: one window
    group.inputs[2].default_value = (1.0/width, storey/height, 1000.0)    # Image Spacing: one per bay, per storey
    links.new(coords.outputs["Vector"], group.inputs["Coordinates"])
    tex = nodes.new("ShaderNodeTexImage")
    tex.image, tex.extension, tex.interpolation = window_image, "CLIP", "Linear"
    links.new(group.outputs["Vector"], tex.inputs["Vector"])
    above = math(nodes, links, "SUBTRACT", split.outputs["Y"], sill)
    rows = math(nodes, links, "MULTIPLY", math(nodes, links, "GREATER_THAN", above, 0.0),
                math(nodes, links, "LESS_THAN", above, top-sill))
    links.new(math(nodes, links, "MULTIPLY", tex.outputs["Alpha"], rows), mix.inputs["Fac"])
    links.new(tex.outputs["Color"], mix.inputs["Color2"])
    if old.type == "MIX_RGB" and not old.outputs["Color"].links:
        nodes.remove(old)                             # the old painted pane
    mat["windows"] = "Our house_window.png stamped per bay and storey by Andrew's repeater (apply_tiler_materials_blender.py)"
    return True


tiled, windowed = [], []
for mat in [m for m in bpy.data.materials if not m.library and m.node_tree and m.get("kit")]:
    if mat.name.split(".")[0] in TILED and tile_by_position(mat):
        tiled.append(mat.name)
    if mat.get("windows") and window_decals(mat):
        windowed.append(mat.name)
bpy.ops.wm.save_mainfile()
print("TILER", field.icao, "position-tiled:", tiled, "window decals:", windowed, f"(backup {backup.name})")
