"""Place an airfield's hero building models (build_hero_assets_blender.py) in its scene, in place.

Run: blender --background blender/<ICAO>/<ICAO>.blend --python place_hero_buildings_blender.py -- <ICAO>
Links every collection of blender/assets/<ICAO>/<slug>.blend (one per building, listed in hero_buildings.json) into
the scene as a collection instance in 09_HERO_BUILDINGS, at the position and heading stored on it. The models stay
in their asset files (linked with relative paths), so refining one there updates every scene that uses it. Each
procedural building it replaces is flagged "hero" and hidden, and so is any OSM open roof or carport (building=roof)
standing inside a hero's footprint (porch and kerb canopies the hero model already includes); merge_buildings_blender.py leaves those out, so re-run
it afterwards. Safe to re-run: earlier instances are replaced and the asset files reloaded. Backs the .blend up first.
"""
import json
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path

import bpy

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from airfield import PROJECT, parse_args  # noqa: E402

args, field = parse_args(__doc__)
path = Path(bpy.data.filepath)
assert path.name == f"{field.icao}.blend", f"Open blender/{field.icao}/{field.icao}.blend, not {path.name}"
SPECS = json.loads((Path(__file__).resolve().parent / "hero_buildings.json").read_text(encoding="utf-8"))[field.icao]
FOOT = json.loads(field.working("hero_footprints.json").read_text(encoding="utf-8"))


def inside(ring, x, y):
    """Point in polygon (ray casting)."""
    hit = False
    for (ax, ay), (bx, by) in zip(ring, ring[1:]+ring[:1]):
        if (ay > y) != (by > y) and x < ax+(y-ay)*(bx-ax)/(by-ay):
            hit = not hit
    return hit
ASSETS = PROJECT / "blender/assets" / field.icao
original_time = path.stat().st_mtime_ns
backup = path.parent / "backups" / f"{field.icao}_before_heroes_{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}.blend"
backup.parent.mkdir(exist_ok=True)
assert not backup.exists()
shutil.copy2(path, backup)

root = next(c for c in bpy.data.collections if "05_AIRPORT_BUILDINGS" in c.children)
heroes = bpy.data.collections.get("09_HERO_BUILDINGS")
if heroes is None:
    heroes = bpy.data.collections.new("09_HERO_BUILDINGS")
    root.children.link(heroes)
for old in list(heroes.objects):
    bpy.data.objects.remove(old, do_unlink=True)
for obj in bpy.data.objects:
    if obj.get("hero"):   # un-flag everything; the specs below decide again
        del obj["hero"]
        obj.hide_render = obj.hide_viewport = False
buildings = {o["osm_id"]:o for o in bpy.data.objects if o.type == "MESH" and o.get("osm_id") and o.get("height_metres") is not None}

placed = {}
for spec in SPECS:
    asset = ASSETS / f"{spec['slug']}.blend"
    assert asset.exists(), f"Run build_hero_assets_blender.py first: {asset} is missing"
    library = next((lib for lib in bpy.data.libraries if Path(bpy.path.abspath(lib.filepath)).resolve() == asset.resolve()), None)
    if library is not None:
        library.reload()
    with bpy.data.libraries.load(str(asset), link=True, relative=True) as (source, target):
        target.collections = [name for name in source.collections if name.startswith(spec["slug"]+" ")]
    for collection in target.collections:
        if "placement" not in collection:   # e.g. a hand-made hero's hidden procedural source
            continue
        x, y, z, heading = collection["placement"]
        tier = collection.get("tier", spec.get("tier"))           # hand-made heroes: from the spec
        replaces = list(collection.get("replaces", spec.get("replaces", [])))
        instance = bpy.data.objects.new(f"{spec['name']} [{collection['osm_id']}] [{tier} hero]", None)
        instance.instance_type = "COLLECTION"
        instance.instance_collection = collection
        instance.location = (x, y, z)
        instance.rotation_euler = (0.0, 0.0, heading)
        instance.empty_display_size = 5
        instance["osm_id"] = collection["osm_id"]
        instance["hero_tier"] = tier
        instance["hero_asset"] = bpy.path.relpath(str(asset))
        heroes.objects.link(instance)
        # The building it stands for, plus any it absorbs ("replaces", e.g. annexes modelled into a hand-made hero)
        for osm_id in [collection["osm_id"]]+replaces:
            original = buildings.get(osm_id)
            if original is not None:
                original["hero"] = spec["slug"]
                original.hide_render = original.hide_viewport = True
        if collection["osm_id"] not in FOOT:   # hand-made heroes have no generated footprint record
            placed[spec["slug"]] = placed.get(spec["slug"], 0)+1
            continue
        ring = FOOT[collection["osm_id"]]["footprint"]
        for other in buildings.values():
            if other.get("building_type") in ("roof", "carport") and inside(ring, *other.location[:2]):
                other["hero"] = spec["slug"]
                other.hide_render = other.hide_viewport = True
        placed[spec["slug"]] = placed.get(spec["slug"], 0)+1
heroes["description"] = ("Hero buildings (medium/high fidelity) linked from blender/assets/<ICAO>; the procedural buildings "
                         "they replace are flagged 'hero' and hidden. Re-run place_hero_buildings_blender.py after rebuilding assets.")
if path.stat().st_mtime_ns != original_time:
    raise RuntimeError("The .blend changed while updating; refusing to overwrite another edit")
bpy.ops.wm.save_as_mainfile(filepath=str(path))
print("SAVED", path, "BACKUP", backup, "PLACED", placed, flush=True)
