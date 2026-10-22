"""Merge each building collection into one object for fast viewing, keeping the individual buildings in the file.

Run last: blender --background blender/<ICAO>/<ICAO>.blend --python merge_buildings_blender.py -- <ICAO>
Thousands of separate building objects slow the viewport far more than their triangles do. This joins a copy of
every building collection (05_AIRPORT_BUILDINGS, its "Additional OSM airport buildings" and each OSM neighbourhood
tile under 06_RESIDENTIAL_BUILDINGS) into one object per collection in 08_MERGED_BUILDINGS, with the same materials,
UVs and per-building colours, then excludes 05 and 06 from the view layer: the originals stay in the file but are
neither drawn nor rendered. The per-building scripts (heights, textures, models, add_buildings) keep working on the
originals, so re-run this after any of them. To hand-edit single buildings, tick 05/06 back on in the Outliner,
edit, then re-run this. Backs the .blend up first.
"""
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path

import bpy

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from airfield import parse_args  # noqa: E402

args, field = parse_args(__doc__)
path = Path(bpy.data.filepath)
assert path.name == f"{field.icao}.blend", f"Open blender/{field.icao}/{field.icao}.blend, not {path.name}"
SOURCES = ("05_AIRPORT_BUILDINGS", "06_RESIDENTIAL_BUILDINGS")
original_time = path.stat().st_mtime_ns
backup = path.parent / "backups" / f"{field.icao}_before_merge_{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}.blend"
backup.parent.mkdir(exist_ok=True)
assert not backup.exists()
shutil.copy2(path, backup)

scene = bpy.context.scene
view_layer = bpy.context.view_layer
root = next(c for c in bpy.data.collections if SOURCES[0] in c.children)


def layer_collection(name, parent=None):
    parent = parent or view_layer.layer_collection
    for child in parent.children:
        if child.name == name:
            return child
        found = layer_collection(name, child)
        if found:
            return found
    return None


def is_building(obj):
    # Buildings replaced by a hero model (place_hero_buildings_blender.py) stay out of the merged copies.
    return obj.type == "MESH" and obj.get("osm_id") and obj.get("height_metres") is not None and not obj.get("hero")


merged = bpy.data.collections.get("08_MERGED_BUILDINGS")
if merged is None:
    merged = bpy.data.collections.new("08_MERGED_BUILDINGS")
    root.children.link(merged)
for old in list(merged.objects):
    mesh = old.data
    bpy.data.objects.remove(old, do_unlink=True)
    bpy.data.meshes.remove(mesh)
# Show the originals while copying (join needs its objects in the view layer); they are excluded again below.
for name in SOURCES:
    layer_collection(name).exclude = False

groups = []
for name in SOURCES:
    top = bpy.data.collections[name]
    for collection in [top, *top.children_recursive]:
        objects = [o for o in collection.objects if is_building(o)]
        if objects:
            groups.append((collection.name, objects))
total = 0
for name, objects in groups:
    copies = []
    for obj in objects:
        copy = obj.copy()
        copy.data = obj.data.copy()
        merged.objects.link(copy)
        copies.append(copy)
    with bpy.context.temp_override(active_object=copies[0], object=copies[0], selected_objects=copies,
                                   selected_editable_objects=copies):
        bpy.ops.object.join()
    result = copies[0]
    for key in list(result.keys()):
        del result[key]   # so the per-building scripts never mistake it for a building
    result.name = result.data.name = f"{name} (merged)"
    result["merged_buildings"] = len(objects)
    result["source_collection"] = name
    total += len(objects)
for name in SOURCES:
    layer_collection(name).exclude = True
merged["description"] = (f"{total} buildings joined per source collection for fast viewing (merge_buildings_blender.py). "
                         f"The originals are in {' and '.join(SOURCES)}, excluded from the view layer; re-run after editing them.")

if path.stat().st_mtime_ns != original_time:
    raise RuntimeError("The .blend changed while updating; refusing to overwrite another edit")
bpy.ops.wm.save_as_mainfile(filepath=str(path))
print("SAVED", path, "BACKUP", backup, f"MERGED {total} buildings into {len(groups)} objects", flush=True)
