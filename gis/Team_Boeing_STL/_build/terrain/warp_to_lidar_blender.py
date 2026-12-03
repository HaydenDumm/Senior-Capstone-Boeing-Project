"""Move an already-built scene onto the lidar-corrected terrain (prepare_terrain.py + lidar_ground.py), in place.

Run once per file, after prepare_terrain.py has written _working/terrain/<ICAO>/<ICAO>_lidar_delta.npz:
    blender --background blender/<ICAO>/<ICAO>.blend --python warp_to_lidar_blender.py -- <ICAO>
    blender --background blender/<ICAO>/<ICAO>_vegetation.blend --python warp_to_lidar_blender.py -- <ICAO>
    blender --background blender/assets/<ICAO>/<slug>.blend --python warp_to_lidar_blender.py -- <ICAO>   (each hero)
then re-run merge_buildings_blender.py (the merged tiles are rebuilt from the moved buildings).
Everything draped on the old terrain moves by the lidar change under it (bilinear on the 10 m grid):
  - surfaces (terrain, runways, taxiways, aprons, markings, roads, parking, rail) vertex by vertex, so they follow
    the new ground's shape;
  - buildings (05_AIRPORT_BUILDINGS, 06_RESIDENTIAL_BUILDINGS: one object per building) whole, by the mean change
    under their footprint, so roofs stay level; 08_MERGED_BUILDINGS is left for merge_buildings_blender.py;
  - placed things (hero-building instances, empties, lights other than the sun) by the change at their origin;
  - in a vegetation file, every tree point (they stand on the old terrain) vertex by vertex;
  - in a hero asset file, the stored placement height of each building (so place_hero_buildings_blender.py and the
    glTF export's elevations agree with the moved scene).
Linked data (the 15 NM ring, linked asset models) is not touched: the change is zero at the 10 km square's edge.
Refuses to run twice on a file (the change is recorded on the scene). Backs the .blend up first and saves it.
"""
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path

import bpy
import numpy as np
from mathutils import Vector

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from airfield import parse_args  # noqa: E402

args, field = parse_args(__doc__)
path = Path(bpy.data.filepath)
asset = path.parent.name == field.icao and path.parent.parent.name == "assets"   # a hero asset file
assert asset or path.stem in (field.icao, f"{field.icao}_vegetation"), \
    f"Open {field.icao}.blend, {field.icao}_vegetation.blend or a blender/assets/{field.icao}/ file"
scene = bpy.context.scene
if scene.get("lidar_warp"):
    raise SystemExit(f"Already moved onto the lidar terrain: {scene['lidar_warp']}")
with np.load(field.working("lidar_delta.npz")) as data:
    delta, gt, origin = data["delta"].astype(np.float64), data["geotransform"], data["origin"]
backup = path.parent / "backups" / f"{path.stem}_before_lidar_{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}.blend"
backup.parent.mkdir(exist_ok=True)
shutil.copy2(path, backup)


def change(x, y):
    """Lidar change at Blender-local points (arrays), bilinear on the 10 m grid, zero outside it."""
    col = (np.asarray(x)+origin[0]-gt[0])/gt[1]-0.5
    row = (np.asarray(y)+origin[1]-gt[3])/gt[5]-0.5
    c0 = np.clip(np.floor(col).astype(int), 0, delta.shape[1]-2)
    r0 = np.clip(np.floor(row).astype(int), 0, delta.shape[0]-2)
    u, v = np.clip(col-c0, 0, 1), np.clip(row-r0, 0, 1)
    z = (1-v)*((1-u)*delta[r0, c0]+u*delta[r0, c0+1])+v*((1-u)*delta[r0+1, c0]+u*delta[r0+1, c0+1])
    outside = (col < -0.5) | (row < -0.5) | (col > delta.shape[1]-0.5) | (row > delta.shape[0]-0.5)
    return np.where(outside, 0.0, z)


def ancestors(obj):
    names = set()
    for c in obj.users_collection:
        stack = [c]
        while stack:
            k = stack.pop()
            names.add(k.name)
            stack += [p for p in bpy.data.collections if k.name in p.children]
    return names


def world_coords(obj):
    co = np.empty(len(obj.data.vertices)*3)
    obj.data.vertices.foreach_get("co", co)
    co = co.reshape(-1, 3)
    m = np.array(obj.matrix_world)
    return co, co @ m[:3, :3].T + m[:3, 3]


def shift(obj, dz):
    """Move vertices up by dz (world metres, per vertex or one value)."""
    co, _ = world_coords(obj)
    inv = np.array(obj.matrix_world.inverted())[:3, :3]
    local = np.outer(np.broadcast_to(dz, (len(co),)), inv[:, 2])
    obj.data.vertices.foreach_set("co", (co+local).ravel())
    obj.data.update()


counts = {"surfaces": 0, "buildings": 0, "placed": 0, "tree points": 0, "hero placements": 0}
if asset:      # a hero asset: its stored placement (scene x, y, floor, heading) follows the ground under it, so
    for coll in [c for c in bpy.data.collections if "placement" in c and not c.library]:   # placing it again
        x, y, z, heading = coll["placement"]                                                 # agrees with the scene
        coll["placement"] = [x, y, z+float(change([x], [y])[0]), heading]
        counts["hero placements"] += 1
for obj in [o for o in scene.objects if o.library is None and not asset]:
    groups = ancestors(obj)
    if "00_REFERENCE" in groups or "08_MERGED_BUILDINGS" in groups:
        continue
    if obj.type == "MESH" and obj.data.library is None and len(obj.data.vertices):
        _, world = world_coords(obj)
        dz = change(world[:, 0], world[:, 1])
        if not np.any(np.abs(dz) > 1e-4):
            continue
        if path.stem.endswith("_vegetation"):
            shift(obj, dz)
            counts["tree points"] += len(dz)
        elif {"05_AIRPORT_BUILDINGS", "06_RESIDENTIAL_BUILDINGS"} & groups:
            low = world[:, 2] < world[:, 2].min()+0.5          # the footprint: its lowest vertices
            shift(obj, float(dz[low].mean()))
            counts["buildings"] += 1
        else:
            shift(obj, dz)
            counts["surfaces"] += 1
    elif obj.type in ("EMPTY", "LIGHT", "CURVE") and not (obj.type == "LIGHT" and obj.data.type == "SUN") and obj.parent is None:
        p = obj.matrix_world.translation
        dz = float(change([p.x], [p.y])[0])
        if abs(dz) > 1e-4:
            obj.location.z += dz
            counts["placed"] += 1
scene["lidar_warp"] = (f"lidar_ground.py change from {field.working('lidar_delta.npz').name}, "
                       f"{datetime.now(timezone.utc):%Y-%m-%d}: {counts}")
bpy.ops.wm.save_mainfile()
print("WARPED", path.name, counts, f"(backup {backup.name})")
