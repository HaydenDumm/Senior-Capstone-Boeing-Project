"""Replace the runway paint in an already-built airfield scene with the current prepare_scene.py markings.

Run: blender --background blender/<ICAO>/<ICAO>.blend --python update_runway_paint_blender.py -- <ICAO>
Needs prepare_scene.py. build_airfield_blender.py only builds empty templates; this swaps just the runway markings
(threshold, aiming point, touchdown zone, centre-line and side stripes) in 04_MARKINGS, keeping their materials and
leaving designations, taxiway paint and everything else alone. Backs the .blend up first.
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

args, field = parse_args(__doc__)
icao = field.icao
path = Path(bpy.data.filepath)
assert path.name == f"{icao}.blend", f"Open blender/{icao}/{icao}.blend, not {path.name}"
additions = json.loads(field.working("scene_additions.json").read_text(encoding="utf-8"))
markings = bpy.data.collections["04_MARKINGS"]
paint = bpy.data.materials["Runway - white pavement paint"]
yellow = bpy.data.materials.get("Runway - yellow pavement paint")   # purged from scenes without yellow runway paint
assert yellow or all(m["attributes"]["color"] != "YELLOW" for m in additions["markings"]), "Yellow runway paint missing"
original_time = path.stat().st_mtime_ns
backup = path.parent / "backups" / f"{icao}_before_runway_paint_{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}.blend"
backup.parent.mkdir(exist_ok=True)
assert not backup.exists()
shutil.copy2(path, backup)

# Runway paint objects are named "<rwy_id> <mark_type> <index>" by build_airfield_blender.py.
runways = {r["name"] for r in additions["runways"]}
kinds = {m["attributes"]["mark_type"] for m in additions["markings"]}
old = [obj for obj in markings.objects if obj.type == "MESH" and len(obj.name.split(" ")) == 3
       and obj.name.split(" ")[0] in runways and obj.name.split(" ")[1] in kinds]
for obj in old:
    mesh = obj.data
    bpy.data.objects.remove(obj, do_unlink=True)
    if mesh.users == 0:
        bpy.data.meshes.remove(mesh)

for index, marking in enumerate(additions["markings"]):
    attrs = marking["attributes"]
    name = f"{attrs['rwy_id']} {attrs['mark_type']} {index:03d}"
    coords = np.asarray(marking["vertices"], dtype=np.float32)
    triangles = np.asarray(marking["faces"], dtype=np.int32)
    points = coords[triangles, :2].astype(np.float64)
    ab, ac = points[:, 1]-points[:, 0], points[:, 2]-points[:, 0]
    valid = (ab[:, 0]*ac[:, 1]-ab[:, 1]*ac[:, 0]) > 0.0001   # as build_airfield_blender.py: drop float32 slivers
    mesh = bpy.data.meshes.new(name+" mesh")
    mesh.from_pydata(coords.tolist(), [], triangles[valid].tolist())
    mesh.update()
    mesh.materials.append(yellow if attrs["color"] == "YELLOW" else paint)
    layer = mesh.uv_layers.new(name="Pavement metres")
    indices = np.empty(len(mesh.loops), dtype=np.int32)
    mesh.loops.foreach_get("vertex_index", indices)
    layer.data.foreach_set("uv", coords[:, :2][indices].ravel())
    obj = bpy.data.objects.new(name, mesh)
    markings.objects.link(obj)
    obj["verified"] = 0
    obj["tiny_triangle_count_removed"] = int(np.count_nonzero(~valid))
    for key in ("source_file", "source_fid"):
        if key in marking:
            obj[key] = marking[key]
    for key, value in attrs.items():
        if value is not None:
            obj[key] = value
    obj["paint_lift"] = marking.get("lift", 0.115)

if path.stat().st_mtime_ns != original_time:
    raise RuntimeError("The .blend changed while updating; refusing to overwrite another edit")
bpy.ops.wm.save_as_mainfile(filepath=str(path), relative_remap=True)
print("SAVED", path, "BACKUP", backup, "REMOVED", len(old), "ADDED", len(additions["markings"]), flush=True)
