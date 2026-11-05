"""Add atmospheric haze (aerial perspective) to an airfield scene's renders: distant ground fades to the sky's colour.

Run: blender --background blender/<ICAO>/<ICAO>.blend --python apply_atmosphere_blender.py -- <ICAO> [--visibility 60000]
At 15 NM the far edge of the gaming area is ~28 km away; without haze it is as crisp as the runway. This adds, at no
cost to the scene (a compositor step after rendering):
  - the Mist pass (camera distance, START metres to START + visibility, linear) and the Environment pass;
  - the haze colour: the scene's own sky at the horizon, read from a tiny 32 x 8 render (linear EXR), so it matches
    whatever sky the scene has;
  - the compositor group "Atmospheric haze": each pixel mixed towards that colour by the mist (up to MAX_HAZE), only
    where there is geometry (the sky itself, from the Environment pass, is left as it is).
Renders (F12) and the viewport in Rendered mode with the compositor on show it; Solid and Material Preview don't.
Re-run after changing the sky. Backs the .blend up first.
"""
import shutil
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

import bpy
from mathutils import Euler

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from airfield import parse_args  # noqa: E402

START = 1500.0
MAX_HAZE = 0.65
args, field = parse_args(__doc__, lambda p: p.add_argument("--visibility", type=float, default=60000.0,
                                                           help="Metres over which the haze builds up"))
path = Path(bpy.data.filepath)
assert path.name == f"{field.icao}.blend", f"Open blender/{field.icao}/{field.icao}.blend, not {path.name}"
scene = bpy.context.scene
assert scene.world is not None, "The scene has no world (sky)"
original_time = path.stat().st_mtime_ns
backup = path.parent / "backups" / f"{field.icao}_before_atmosphere_{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}.blend"
backup.parent.mkdir(exist_ok=True)
assert not backup.exists()
shutil.copy2(path, backup)

# ---- The sky's colour at the horizon (a tiny render looking level, 2 degrees up, with nothing but sky in view)
saved = {"camera": scene.camera, "x": scene.render.resolution_x, "y": scene.render.resolution_y,
         "pct": scene.render.resolution_percentage, "path": scene.render.filepath, "format": scene.render.image_settings.file_format,
         "depth": scene.render.image_settings.color_depth, "comp": scene.render.use_compositing,
         "samples": scene.cycles.samples if scene.render.engine == "CYCLES" else None}
probe = bpy.data.objects.new("Haze probe", bpy.data.cameras.new("Haze probe"))
scene.collection.objects.link(probe)
probe.location = (0, 0, 20000)   # above every building and tree: only sky in view
probe.rotation_euler = Euler((1.5708+0.035, 0, 0))
probe.data.angle = 0.2
scene.camera = probe
scene.render.resolution_x, scene.render.resolution_y, scene.render.resolution_percentage = 32, 8, 100
scene.render.use_compositing = False
if saved["samples"] is not None:
    scene.cycles.samples = 16
exr = Path(tempfile.mkdtemp()) / "haze.exr"
scene.render.image_settings.file_format, scene.render.image_settings.color_depth = "OPEN_EXR", "32"
scene.render.filepath = str(exr)
bpy.ops.render.render(write_still=True)
image = bpy.data.images.load(str(exr))
px = list(image.pixels)
n = len(px)//4
haze = tuple(sum(px[i*4+c] for i in range(n))/n for c in range(3))
bpy.data.images.remove(image)
scene.camera = saved["camera"]
scene.render.resolution_x, scene.render.resolution_y, scene.render.resolution_percentage = saved["x"], saved["y"], saved["pct"]
scene.render.filepath = saved["path"]
scene.render.image_settings.file_format, scene.render.image_settings.color_depth = saved["format"], saved["depth"]
if saved["samples"] is not None:
    scene.cycles.samples = saved["samples"]
bpy.data.objects.remove(probe)

# ---- Passes and the compositor
layer = scene.view_layers[0]
layer.use_pass_mist = True
layer.use_pass_environment = True
mist = scene.world.mist_settings
mist.start, mist.depth, mist.falloff = START, args.visibility, "LINEAR"
group = bpy.data.node_groups.get("Atmospheric haze")
if group is not None:
    bpy.data.node_groups.remove(group)
group = bpy.data.node_groups.new("Atmospheric haze", "CompositorNodeTree")
group.interface.new_socket("Image", in_out="OUTPUT", socket_type="NodeSocketColor")
nodes, link = group.nodes, group.links.new
render = nodes.new("CompositorNodeRLayers")
render.scene, render.layer = scene, layer.name


def math(operation, a, b):
    node = nodes.new("ShaderNodeMath")
    node.operation = operation
    for i, value in enumerate((a, b)):
        if isinstance(value, bpy.types.NodeSocket):
            link(value, node.inputs[i])
        else:
            node.inputs[i].default_value = value
    return node.outputs[0]


sky = math("MINIMUM", math("MULTIPLY", render.outputs["Environment"], 1000.0), 1.0)   # 1 where the camera sees sky
amount = math("MULTIPLY", math("MULTIPLY", render.outputs["Mist"], MAX_HAZE), math("SUBTRACT", 1.0, sky))
mix = nodes.new("ShaderNodeMix")
mix.data_type = "RGBA"
link(amount, mix.inputs[0])
link(render.outputs["Image"], mix.inputs[6])
mix.inputs[7].default_value = (*haze, 1.0)
out = nodes.new("NodeGroupOutput")
link(mix.outputs[2], out.inputs["Image"])
scene.compositing_node_group = group
scene.render.use_compositing = True
scene["haze"] = f"Atmospheric haze (apply_atmosphere_blender.py): colour {tuple(round(c, 3) for c in haze)}, " \
                f"{START:.0f} m + {args.visibility:.0f} m linear, up to {MAX_HAZE:.0%}"
if path.stat().st_mtime_ns != original_time:
    raise RuntimeError("The .blend changed while updating; refusing to overwrite another edit")
bpy.ops.wm.save_as_mainfile(filepath=str(path), relative_remap=True)
print("SAVED", path, "BACKUP", backup, "HAZE", tuple(round(c, 3) for c in haze), flush=True)
