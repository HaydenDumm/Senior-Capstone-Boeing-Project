"""Give an airfield's runways, taxiways and aprons realistic pavement, in place.

Run: blender --background blender/<ICAO>/<ICAO>.blend --python apply_pavement_textures_blender.py -- <ICAO>
Rebuilds the pavement materials of build_airfield_blender.py in place (objects keep them):
  - base: the ambientCG photo texture (Concrete034, or Asphalt033 on asphalt runways, CC0), hex-tile stochastic
    tiling so it never repeats (ground_shader.py), toned to each surface, with broad weathering;
  - concrete slabs 7.5 m square: each slab its own shade, dark sealed joints with a slight groove;
  - runways: tyre rubber in each touchdown zone (120-1000 m in from the runway end, heaviest within 3 m of the
    centre line, streaked along the runway) and general grime along the centre line; the runway's own length comes
    from its FAA attribute (length_ft), its UV map "Runway metres" gives along and across;
  - aprons: oil and fuel stains; taxiways: light patchy wear.
Taxiway and apron UVs are turned to each object's main direction first (they were plan coordinates), so the slab
joints follow the pavement instead of grid north. Re-run after build_airfield_blender.py. Backs the .blend up first.
"""
import math
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path

import bpy
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "terrain"))
from airfield import parse_args  # noqa: E402
from ground_shader import Graph, mean_luminance  # noqa: E402

SLAB = 7.5
# material -> (texture, tile m, target linear brightness, saturation, kind); brightness is set against the texture's
# own mean, so the surfaces come out a realistic weathered concrete grey (asphalt darker)
MATERIALS = {"Runway - weathered concrete (procedural)": ("Concrete034", 2.5, 0.30, 0.35, "runway"),
             "Runway - asphalt (procedural)": ("Asphalt033", 2.5, 0.09, 0.5, "asphalt runway"),
             "Taxiway - draft concrete": ("Concrete034", 2.5, 0.27, 0.35, "taxiway"),
             "Apron - draft concrete": ("Concrete034", 2.5, 0.32, 0.35, "apron"),
             "Taxiway - asphalt": ("Asphalt033", 2.5, 0.09, 0.5, "asphalt taxiway")}   # team GIS asphalt taxiways, shoulders
UV_MAPS = {"runway": "Runway metres", "asphalt runway": "Runway metres", "taxiway": "Pavement metres", "apron": "Pavement metres",
           "asphalt taxiway": "Pavement metres"}
args, field = parse_args(__doc__)
path = Path(bpy.data.filepath)
assert path.name == f"{field.icao}.blend", f"Open blender/{field.icao}/{field.icao}.blend, not {path.name}"
original_time = path.stat().st_mtime_ns
backup = path.parent / "backups" / f"{field.icao}_before_pavement_{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}.blend"
backup.parent.mkdir(exist_ok=True)
assert not backup.exists()
shutil.copy2(path, backup)

# ---- Taxiway and apron UVs along each object's main direction
turned = 0
for obj in bpy.data.objects:
    if obj.type != "MESH" or obj.library or not obj.data.materials:
        continue
    if obj.data.materials[0] is None or obj.data.materials[0].name not in ("Taxiway - draft concrete", "Apron - draft concrete", "Taxiway - asphalt"):
        continue
    mesh = obj.data
    layer = mesh.uv_layers.get("Pavement metres")
    if layer is None:
        continue
    co = np.empty(len(mesh.vertices)*3)
    mesh.vertices.foreach_get("co", co)
    xy = co.reshape(-1, 3)[:, :2]
    centred = xy-xy.mean(axis=0)
    _, vectors = np.linalg.eigh(np.cov(centred.T))
    axis = vectors[:, -1]
    angle = math.atan2(axis[1], axis[0])
    obj["pavement_axis_degrees"] = round(math.degrees(angle), 2)
    rot = np.array([[math.cos(angle), math.sin(angle)], [-math.sin(angle), math.cos(angle)]])
    uv = xy@rot.T
    index = np.empty(len(mesh.loops), np.int32)
    mesh.loops.foreach_get("vertex_index", index)
    layer.data.foreach_set("uv", uv[index].astype(np.float32).ravel())
    turned += 1


def smooth(graph, value, lo, hi, rising=True):
    node = graph.node("ShaderNodeMapRange", Value=value, **{"From Min": lo, "From Max": hi,
                                                            "To Min": 0.0 if rising else 1.0, "To Max": 1.0 if rising else 0.0})
    node.interpolation_type = "SMOOTHSTEP"
    return node.outputs["Result"]


def pavement(name, texture, tile, brightness, saturation, kind):
    g = Graph(name, in_place=True)
    m = g.math
    value = brightness/mean_luminance(texture)
    uv = g.nodes.new("ShaderNodeUVMap")
    uv.uv_map = UV_MAPS[kind]   # metres along and across (runways: from the runway's middle)
    split = g.node("ShaderNodeSeparateXYZ", Vector=uv.outputs["UV"])
    u, v = split.outputs["X"], split.outputs["Y"]
    grain = g.texture(texture, tile)
    colour = g.variation(g.tint(grain, value, saturation), 60, 0.07)
    relief = g.node("ShaderNodeRGBToBW", Color=grain).outputs["Val"]
    rough = 0.85
    if not kind.startswith("asphalt"):   # concrete only: asphalt has no slab joints
        # Slabs: each its own shade; sealed joints between them.
        cell = g.node("ShaderNodeCombineXYZ", X=m("FLOOR", m("DIVIDE", u, SLAB)), Y=m("FLOOR", m("DIVIDE", v, SLAB)))
        noise = g.nodes.new("ShaderNodeTexWhiteNoise")
        noise.noise_dimensions = "3D"
        g.set(noise.inputs["Vector"], cell.outputs["Vector"])
        tone = g.node("ShaderNodeMapRange", Value=noise.outputs["Value"], **{"To Min": 0.88, "To Max": 1.08})
        colour = g.tint(colour, tone.outputs["Result"], 1.0)

        def edge(coord):
            return m("ABSOLUTE", m("SUBTRACT", m("FRACT", m("DIVIDE", coord, SLAB)), 0.5))

        joint = m("GREATER_THAN", m("MAXIMUM", edge(u), edge(v)), 0.5-0.03/SLAB)
        colour = g.node("ShaderNodeMixRGB", Fac=m("MULTIPLY", joint, 0.85), Color1=colour, Color2=(0.05, 0.05, 0.048, 1)).outputs["Color"]
        relief = m("SUBTRACT", relief, m("MULTIPLY", joint, 1.5))
    if kind in ("runway", "asphalt runway"):
        length = g.nodes.new("ShaderNodeAttribute")
        length.attribute_type, length.attribute_name = "OBJECT", "length_ft"
        from_end = m("SUBTRACT", m("MULTIPLY", length.outputs["Fac"], 0.3048/2), m("ABSOLUTE", u))
        zone = m("MULTIPLY", smooth(g, from_end, 120, 250), smooth(g, from_end, 700, 1000, rising=False))
        across = smooth(g, m("ABSOLUTE", v), 3, 9, rising=False)
        streaks = g.node("ShaderNodeTexNoise", Vector=g.node("ShaderNodeCombineXYZ", X=m("MULTIPLY", u, 0.04),
                                                               Y=m("MULTIPLY", v, 1.2)).outputs["Vector"],
                         Scale=1.0, Detail=4.0)
        streak = g.node("ShaderNodeMapRange", Value=streaks.outputs["Fac"], **{"From Min": 0.35, "From Max": 0.65,
                                                                               "To Min": 0.35, "To Max": 1.0})
        rubber = m("MULTIPLY", m("MULTIPLY", zone, across), m("MULTIPLY", streak.outputs["Result"], 0.55))
        grime = m("MULTIPLY", smooth(g, m("ABSOLUTE", v), 3, 7, rising=False), 0.15)
        colour = g.node("ShaderNodeMixRGB", Fac=grime, Color1=colour, Color2=(0.12, 0.12, 0.115, 1)).outputs["Color"]
        colour = g.node("ShaderNodeMixRGB", Fac=rubber, Color1=colour, Color2=(0.025, 0.025, 0.025, 1)).outputs["Color"]
        rough = m("SUBTRACT", 0.85, m("MULTIPLY", rubber, 0.25))
    elif kind == "apron":
        stains = g.noise(g.position, 4.0, 3, 0.6).outputs["Fac"]
        spot = g.node("ShaderNodeMapRange", Value=stains, **{"From Min": 0.6, "From Max": 0.75, "To Min": 0.0, "To Max": 0.35})
        colour = g.node("ShaderNodeMixRGB", Fac=spot.outputs["Result"], Color1=colour, Color2=(0.06, 0.06, 0.055, 1)).outputs["Color"]
    else:
        wear = g.node("ShaderNodeMapRange", Value=g.noise(g.position, 12.0, 2).outputs["Fac"],
                      **{"From Min": 0.4, "From Max": 0.7, "To Min": 0.95, "To Max": 1.05})
        colour = g.tint(colour, wear.outputs["Result"], 1.0)
    g.set(g.shader.inputs["Base Color"], colour)
    g.set(g.shader.inputs["Roughness"], rough)
    bump = g.node("ShaderNodeBump", Strength=0.3, Distance=0.006, Height=relief)
    g.set(g.shader.inputs["Normal"], bump.outputs["Normal"])
    g.mat["source"] = (f"ambientCG {texture} (CC0 1.0), apply_pavement_textures_blender.py: {SLAB} m slabs"
                       + (", touchdown-zone rubber" if "runway" in kind else ", stains" if kind == "apron" else ""))
    return g.mat


done = [name for name, spec in MATERIALS.items() if bpy.data.materials.get(name) and pavement(name, *spec)]
if path.stat().st_mtime_ns != original_time:
    raise RuntimeError("The .blend changed while updating; refusing to overwrite another edit")
bpy.ops.wm.save_as_mainfile(filepath=str(path), relative_remap=True)
print("SAVED", path, "BACKUP", backup, "MATERIALS", done, "UVS TURNED", turned, flush=True)
