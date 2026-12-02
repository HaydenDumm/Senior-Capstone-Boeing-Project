"""Close the small gaps check_hero_buildings_blender.py reports as floating, in a hero asset file, in place.

Run: blender --background blender/assets/<ICAO>/<slug>.blend --python seat_floating_blender.py [-- --drop-orphans]
(--drop-orphans also deletes pieces nothing can hold after every fix is tried, e.g. a jet-bridge rotunda left in mid
air by a bridge too short to build; each is listed.)
For each model collection (one with a "placement"; the model's floor is z = 0 in the asset file) its meshes are split
into pieces (connected faces) and support is found as the check does: a piece reaching the floor is grounded, and
support spreads to pieces touching it (corners, edge midpoints or face centres within 6 cm of its surface, or enclosed
by it). Each unsupported piece is then closed onto what holds it, moving it no more than it takes:
  - near the floor (its foot below 0.5 m; a wheel bogie, a yard cabinet on a pad): its foot is stretched to 0.3 m
    below the floor, so it meets the terrain where the apron is lower than the building's floor;
  - small (under 2 m) and beside a supported surface within 0.5 m (a sign panel off its wall): slid onto it;
  - above a supported surface within 2 m (a rooftop plate, a cab over its shaft, an antenna over a roof): a thin piece
    (under 0.3 m) is dropped onto it; a thicker one keeps its top and has its foot stretched down to it, so towers
    keep their heights.
Repeated until nothing changes. Prints each change; geometry is touched only where a gap is closed. UVs and textures
are untouched (a stretched foot takes a little more of its texture). Backs the .blend up first and saves it.
"""
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path

import bmesh
import bpy
from mathutils import Vector
from mathutils.bvhtree import BVHTree

TOUCH, FLOOR_BAND, BELOW = 0.06, 0.5, 0.3
DROP = "--drop-orphans" in sys.argv          # also delete what nothing can hold (listed in the report)
path = Path(bpy.data.filepath)
backup = path.parent / "backups" / f"{path.stem}_before_seat_{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}.blend"
backup.parent.mkdir(exist_ok=True)
shutil.copy2(path, backup)


def pieces_of(bm):
    seen, out = {}, []
    for face in bm.faces:
        if face in seen:
            continue
        stack, members = [face], []
        seen[face] = True
        while stack:
            f = stack.pop()
            members.append(f)
            for e in f.edges:
                for g in e.link_faces:
                    if g not in seen:
                        seen[g] = True
                        stack.append(g)
        verts = list({v for f in members for v in f.verts})
        out.append({"faces": members, "verts": verts})
    for p in out:
        cs = [v.co for v in p["verts"]]
        p["lo"] = Vector((min(c.x for c in cs), min(c.y for c in cs), min(c.z for c in cs)))
        p["hi"] = Vector((max(c.x for c in cs), max(c.y for c in cs), max(c.z for c in cs)))
        p["samples"] = [v.co.copy() for v in p["verts"]]+[f.calc_center_median() for f in p["faces"]] + \
            [(e.verts[0].co+e.verts[1].co)/2 for e in {e for f in p["faces"] for e in f.edges}]   # as the check samples
        lookup = {v: i for i, v in enumerate(p["verts"])}
        p["tree"] = BVHTree.FromPolygons([v.co for v in p["verts"]], [[lookup[v] for v in f.verts] for f in p["faces"]])
    return out


def inside(c, p):
    if any(c[i] < p["lo"][i]-TOUCH or c[i] > p["hi"][i]+TOUCH for i in range(3)):
        return False
    hit = lambda d: p["tree"].ray_cast(c, Vector(d), 1000.0)[0] is not None
    return hit((0, 0, 1)) and (hit((0, 0, -1)) or (hit((1, 0, 0)) and hit((-1, 0, 0))) or (hit((0, 1, 0)) and hit((0, -1, 0))))


def touching(a, b):
    if any(a["lo"][i] > b["hi"][i]+TOUCH or b["lo"][i] > a["hi"][i]+TOUCH for i in range(3)):
        return False
    return any(b["tree"].find_nearest(c, TOUCH)[0] is not None or inside(c, b) for c in a["samples"]) or \
        any(a["tree"].find_nearest(c, TOUCH)[0] is not None or inside(c, a) for c in b["samples"])


def support(ps):
    held = {k for k, p in enumerate(ps) if p["lo"].z <= -0.2}   # sunk below the floor: the apron may be lower
    frontier = list(held)
    while frontier:
        k = frontier.pop()
        for j, p in enumerate(ps):
            if j not in held and touching(ps[k], p):
                held.add(j)
                frontier.append(j)
    return held


def fix(ps, held, log):
    """One unsupported piece closed onto support; False when none can be."""
    if not held:
        return False
    verts, faces = [], []
    for k in held:
        base = len(verts)
        verts += [v.co.copy() for v in ps[k]["verts"]]
        lookup = {v: base+i for i, v in enumerate(ps[k]["verts"])}
        faces += [[lookup[v] for v in f.verts] for f in ps[k]["faces"]]
    held_tree = BVHTree.FromPolygons(verts, faces)
    for k in sorted((k for k in range(len(ps)) if k not in held), key=lambda k: ps[k]["lo"].z):
        p = ps[k]
        size = p["hi"]-p["lo"]
        feet = [v for v in p["verts"] if v.co.z < p["lo"].z+0.05]
        if p["lo"].z < FLOOR_BAND:                                        # near the floor: foot below it
            for v in feet:
                v.co.z = -BELOW
            log.append(f"foot to {-BELOW} m (was {p['lo'].z:+.2f}), piece {size.to_tuple(1)}")
            return True
        if max(size) < 2.0:                                              # small, beside a surface: slide onto it
            best = None
            for v in p["verts"]:
                loc, normal, index, dist = held_tree.find_nearest(v.co, 0.5)
                if loc is not None and (best is None or dist < best[0]):
                    best = (dist, loc-v.co)
            if best is not None:
                move = best[1]*(1.0-0.01/max(best[0], 0.01))
                for v in p["verts"]:
                    v.co += move
                log.append(f"slid {best[0]:.2f} m onto its support, piece {size.to_tuple(1)}")
                return True
        gaps = []                                                         # above a surface: close the gap down
        for v in feet:
            hit = held_tree.ray_cast(v.co, Vector((0, 0, -1)), 2.0)
            if hit[0] is not None:
                gaps.append(hit[3])
        if not gaps:                     # on mast tops (upright quads a downward ray misses): the highest held vertex
            under = [c.z for c in verts if p["lo"].x-0.1 <= c.x <= p["hi"].x+0.1 and p["lo"].y-0.1 <= c.y <= p["hi"].y+0.1
                     and p["lo"].z-2.0 <= c.z <= p["lo"].z+0.001]
            if under:
                gaps.append(p["lo"].z-max(under))
        if gaps:
            gap = min(gaps)
            if size.z < 0.3:
                for v in p["verts"]:
                    v.co.z -= gap-0.005
                log.append(f"dropped {gap:.2f} m onto the surface below, piece {size.to_tuple(1)}")
            else:
                for v in feet:
                    v.co.z -= gap+0.02
                log.append(f"foot stretched {gap:.2f} m down to the surface below, piece {size.to_tuple(1)}")
            return True
    return False


report = []
for model in [c for c in bpy.data.collections if "placement" in c and not c.library]:
    objs = [o for o in model.all_objects if o.type == "MESH" and len(o.data.polygons)]
    bm = bmesh.new()
    owner = []
    for o in objs:                                   # one bmesh of the model in its own frame, remembering owners
        tmp = bmesh.new()
        tmp.from_mesh(o.data)
        tmp.transform(o.matrix_world)
        me = bpy.data.meshes.new("tmp")
        tmp.to_mesh(me)
        tmp.free()
        start = len(bm.verts)
        bm.from_mesh(me)
        bpy.data.meshes.remove(me)
        owner += [(o, i) for i in range(len(bm.verts)-start)]
    bm.verts.ensure_lookup_table()
    log = []
    for _ in range(400):
        ps = pieces_of(bm)
        held = support(ps)
        if len(held) == len(ps) or not fix(ps, held, log):
            break
    ps = pieces_of(bm)
    held = support(ps)
    for p in ps:      # small upright parts standing at the floor (wheel bogies, posts): feet into an apron lower
        size = p["hi"]-p["lo"]  # than the floor; flat slabs and big parts stay as they are
        if -0.05 <= p["lo"].z < FLOOR_BAND and size.z > 0.3 and max(size.x, size.y) < 5.0:
            for v in p["verts"]:
                if v.co.z < p["lo"].z+0.05:
                    v.co.z = -BELOW
            log.append(f"foot to {-BELOW} m (was {p['lo'].z:+.2f}), small part {size.to_tuple(1)}")
    orphans = [p for k, p in enumerate(ps) if k not in held]
    left = len(orphans)
    for v, (o, i) in zip(bm.verts, owner):           # write moved vertices back to their objects
        co = o.matrix_world.inverted() @ v.co
        if (o.data.vertices[i].co-co).length > 1e-5:
            o.data.vertices[i].co = co
    if DROP and orphans:                             # what nothing can hold (a leftover with nothing near): removed
        doomed = {}
        for p in orphans:
            for v in p["verts"]:
                o, i = owner[v.index]
                doomed.setdefault(o, set()).add(i)
            log.append(f"removed an unsupported leftover at {((p['lo']+p['hi'])/2).to_tuple(1)}, "
                       f"{(p['hi']-p['lo']).to_tuple(1)} m, {len(p['faces'])} faces")
        for o, indices in doomed.items():
            obm = bmesh.new()
            obm.from_mesh(o.data)
            obm.verts.ensure_lookup_table()
            bmesh.ops.delete(obm, geom=[obm.verts[i] for i in indices], context="VERTS")
            obm.to_mesh(o.data)
            obm.free()
        left = 0
    for o in objs:
        o.data.update()
    bm.free()
    report.append(f"{model.name}: {len(log)} gaps closed, {left} pieces still unsupported")
    report += [f"    {line}" for line in log[:12]] + ([f"    ... {len(log)-12} more"] if len(log) > 12 else [])
bpy.ops.wm.save_mainfile()
print("SEAT", path.stem, f"(backup {backup.name})")
for line in report:
    print("  ", line)
