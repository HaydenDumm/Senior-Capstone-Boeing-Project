"""Run every hero's below-floor walls down past the lowest ground under it (after the terrain changes), in place.

Run: blender --background blender/<ICAO>/<ICAO>.blend --python rebase_heroes_blender.py -- <ICAO>
For each hero instance in 09_HERO_BUILDINGS the terrain under each of its vertices is found, and the lowest gives
the base it needs: that ground less 0.3 m, relative to the floor. In its asset file (blender/assets/<ICAO>/<slug>.blend,
saved, backed up first) every vertex already below the floor (wall bases, extended feet: z < -0.05 in the model's
frame, where the floor is 0) that is above that base is lowered to it. Nothing at or above the floor moves, so the
building looks the same; its walls just reach the ground everywhere (prepare_hero_footprints.py's "base" rule).
Raised posts (under 1 m across) and blocks (over 5 m tall) whose whole underside stops above the ground under it
(by under 8 m: a block that stood on higher ground, canopy posts) have those bottom vertices stretched down to the
ground less 0.3 m; their tops stay. Parts meant to stand clear (jet-bridge tunnels, canopy roofs, slabs) are left.
Run place_hero_buildings_blender.py and check_hero_buildings_blender.py afterwards.
"""
import shutil
import subprocess
import json
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

import bpy
from mathutils import Vector
from mathutils.bvhtree import BVHTree

if "--asset" in sys.argv:                          # second stage, inside one asset file
    bases = json.loads(Path(sys.argv[sys.argv.index("--asset")+1]).read_text())
    path = Path(bpy.data.filepath)
    shutil.copy2(path, path.parent / "backups" / f"{path.stem}_before_rebase_{datetime.now(timezone.utc):%Y%m%dT%H%M%SZ}.blend")
    moved = 0
    for coll in [c for c in bpy.data.collections if c.name in bases and not c.library]:
        base, feet = bases[coll.name]["base"], bases[coll.name]["feet"]
        for o in [o for o in coll.all_objects if o.type == "MESH"]:
            m, inv = o.matrix_world, o.matrix_world.inverted()
            for v in o.data.vertices:
                w = m @ v.co
                key = f"{w.x:.2f} {w.y:.2f} {w.z:.2f}"
                if key in feet:                                   # a raised part's underside, down to its ground
                    v.co = inv @ Vector((w.x, w.y, feet[key]))
                    moved += 1
                elif w.z < -0.05 and w.z > base:
                    v.co = inv @ Vector((w.x, w.y, base))
                    moved += 1
            o.data.update()
    bpy.ops.wm.save_mainfile()
    print("REBASED", path.stem, moved, "vertices", {k: (round(b["base"], 2), len(b["feet"])) for k, b in bases.items()})
    raise SystemExit(0)

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from airfield import parse_args  # noqa: E402
args, field = parse_args(__doc__)
terrain = bpy.data.objects[f"{field.icao}_Terrain_10km"]
tree = BVHTree.FromObject(terrain, bpy.context.evaluated_depsgraph_get())
needs = {}
for inst in bpy.data.collections["09_HERO_BUILDINGS"].objects:
    m, floor = inst.matrix_world, inst.matrix_world.translation.z
    pts = [m @ o.matrix_world @ v.co for o in inst.instance_collection.all_objects if o.type == "MESH" for v in o.data.vertices]
    ground = [h.z-floor for p in pts for h in [tree.ray_cast(Vector((p.x, p.y, 5000)), Vector((0, 0, -1)))[0]] if h is not None]
    if not ground:
        continue
    lowest = min(p.z for p in pts)-floor
    base = min(ground)-0.3
    # raised parts (their whole underside above the floor and above the ground under it, by under 8 m: a block that
    # stood on higher ground, canopy posts): their bottom vertices down to the ground under each, less 0.3 m
    inv = m.inverted()
    feet = {}
    for o in [o for o in inst.instance_collection.all_objects if o.type == "MESH"]:
        local = [o.matrix_world @ v.co for v in o.data.vertices]
        parent = list(range(len(local)))

        def find(a):
            while parent[a] != a:
                parent[a] = parent[parent[a]]
                a = parent[a]
            return a
        for e in o.data.edges:
            parent[find(e.vertices[0])] = find(e.vertices[1])
        groups = {}
        for i in range(len(local)):
            groups.setdefault(find(i), []).append(i)
        for idx in groups.values():
            bottom = min(local[i].z for i in idx)
            if bottom < 0.05:
                continue
            xs, ys, zs = [local[i].x for i in idx], [local[i].y for i in idx], [local[i].z for i in idx]
            post = max(max(xs)-min(xs), max(ys)-min(ys)) < 1.0
            block = max(zs)-bottom > 5.0
            if not (post or block):          # tunnels, rotundas, canopy roofs and slabs are meant to stand clear
                continue
            under = [i for i in idx if local[i].z < bottom+0.05]
            targets = {}
            for i in under:
                w = m @ local[i]
                hit = tree.ray_cast(Vector((w.x, w.y, 5000)), Vector((0, 0, -1)))[0]
                if hit is None or not 0.02 < w.z-hit.z < 8.0:
                    targets = {}
                    break
                targets[f"{local[i].x:.2f} {local[i].y:.2f} {local[i].z:.2f}"] = (inv @ hit).z-0.3
            feet.update(targets)
    if base < lowest or feet:
        asset = Path(bpy.path.abspath(inst.instance_collection.library.filepath)).resolve()
        needs.setdefault(str(asset), {})[inst.instance_collection.name] = {"base": min(base, lowest), "feet": feet}
blender = bpy.app.binary_path
for asset, bases in needs.items():
    spec = Path(tempfile.mkdtemp()) / "bases.json"
    spec.write_text(json.dumps(bases))
    out = subprocess.run([blender, "--background", asset, "--python", __file__, "--", "--asset", str(spec)],
                         capture_output=True, text=True)
    print(next((l for l in out.stdout.splitlines() if l.startswith("REBASED")), out.stderr[-400:]), flush=True)
print("REBASE done:", len(needs), "asset files")
