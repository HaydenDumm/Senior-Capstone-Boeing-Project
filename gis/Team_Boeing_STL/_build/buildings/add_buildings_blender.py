"""Add the buildings from scene_additions.json that an existing airfield scene doesn't have yet, in place.

Run: blender --background blender/<ICAO>/<ICAO>.blend --python add_buildings_blender.py -- <ICAO>
Use it after re-running prepare_scene.py (for example with --surrounding) on a scene that was already built, so
the rest of the file and any hand edits stay as they are. New buildings go where build_airfield_blender.py would
have put them: aeroway buildings in 05_AIRPORT_BUILDINGS, other airport buildings in its "Additional OSM airport
buildings", surroundings in 06_RESIDENTIAL_BUILDINGS / OSM neighborhood tiles. They have no materials yet: run
apply_building_textures_blender.py and apply_building_models_blender.py afterwards. Backs the .blend up first.
"""
import json
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path

import bmesh
import bpy

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from airfield import parse_args  # noqa: E402

args, field = parse_args(__doc__)
path = Path(bpy.data.filepath)
assert path.name == f"{field.icao}.blend", f"Open blender/{field.icao}/{field.icao}.blend, not {path.name}"
additions = json.loads(field.working("scene_additions.json").read_text(encoding="utf-8"))
existing = {(o["osm_id"], o.get("part", 0)) for o in bpy.data.objects if o.get("osm_id") and o.get("height_metres") is not None}
missing = [b for b in additions["buildings"] if (b["osm_id"], b["part"]) not in existing]
original_time = path.stat().st_mtime_ns
backup = path.parent / "backups" / f"{field.icao}_before_add_buildings_{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}.blend"
backup.parent.mkdir(exist_ok=True)
assert not backup.exists()
shutil.copy2(path, backup)


def collection(name, parent):
    result = bpy.data.collections.get(name)
    if result is None:
        result = bpy.data.collections.new(name)
        parent.children.link(result)
    return result


airport_collection = bpy.data.collections["05_AIRPORT_BUILDINGS"]
surrounding_collection = bpy.data.collections["06_RESIDENTIAL_BUILDINGS"]
extra_airport = collection("Additional OSM airport buildings", airport_collection)
counts = {}
for building in missing:
    mesh = bpy.data.meshes.new(f"OSM footprint {building['osm_id']} part {building['part']}")
    mesh.from_pydata(building["vertices"], [], building["faces"])
    mesh.update()
    if building["source_layer"] == "aero":
        target = airport_collection
    elif building["category"] == "airport":
        target = extra_airport
    else:
        tx, ty = building["tile"]
        target = collection(f"OSM neighborhood E{tx:+d} N{ty:+d}", surrounding_collection)
    source = building["height_source"]
    label = "lidar" if source.startswith("USGS") else "estimated" if building["height_is_placeholder"] else "OSM height"
    obj = bpy.data.objects.new(f"{building['name']} [{building['osm_id']}] [{label}]", mesh)
    target.objects.link(obj)
    obj.location = building["location"]
    for key in ("osm_id", "part", "building_type", "category", "source_layer", "height_metres", "height_source",
                "height_is_placeholder", "verified", "footprint_area_m2"):
        obj[key] = building[key]
    bm = bmesh.new()
    bm.from_mesh(mesh)
    assert all(edge.is_manifold for edge in bm.edges), obj.name
    assert bm.calc_volume(signed=True) > 0, obj.name
    bm.free()
    counts[building["category"]] = counts.get(building["category"], 0)+1

scene = bpy.context.scene
scene["surrounding_buildings"] = sum(len(c.all_objects) for c in [surrounding_collection])
note = bpy.data.texts.get(f"{field.icao} added buildings") or bpy.data.texts.new(f"{field.icao} added buildings")
note.write(f"{datetime.now(timezone.utc):%Y-%m-%d}: added {counts} OSM buildings from scene_additions.json "
           f"(add_buildings_blender.py). Backup: {backup.name}\n")
if path.stat().st_mtime_ns != original_time:
    raise RuntimeError("The .blend changed while updating; refusing to overwrite another edit")
bpy.ops.wm.save_as_mainfile(filepath=str(path))
print("SAVED", path, "BACKUP", backup, "ADDED", counts, flush=True)
