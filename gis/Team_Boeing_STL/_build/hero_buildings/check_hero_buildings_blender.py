"""Quality check of the hero buildings placed in an airfield scene: nothing floating, everything reaches the terrain.

Run after place_hero_buildings_blender.py:
    blender --background blender/<ICAO>/<ICAO>.blend --python check_hero_buildings_blender.py -- <ICAO>
For every hero instance in 09_HERO_BUILDINGS, each separate piece of its mesh (connected faces) must be either
grounded (its lowest point at or below the terrain under it, found by casting down onto the terrain mesh) or touching
(within 6 cm of: corners, edge midpoints or face centres, so flush or slightly embedded contacts count; or one of
those points enclosed by the other piece, for parts set deep into one another) a piece that is, directly or through
others. Anything else is floating. Pieces meant to stand on the
ground (lowest point at most 15 cm above the floor) but above the terrain under them (a door or post stopping short
of the ground) are listed too, unless they rest on or in another piece straight below them (a door on its slab, a
mullion on a podium, a rib end set in a curb).
Prints a report per building with its triangle count; exits with an error if anything fails. Changes nothing.
"""
import sys
from pathlib import Path

import bmesh
import bpy
from mathutils import Vector
from mathutils.bvhtree import BVHTree

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from airfield import parse_args  # noqa: E402

args, field = parse_args(__doc__, lambda p: p.add_argument("--all", action="store_true", help="List every floating piece, not the first 8"))
SHOW = None if args.all else 8
terrain = bpy.data.objects[f"{field.icao}_Terrain_10km"]
terrain_bvh = BVHTree.FromObject(terrain, bpy.context.evaluated_depsgraph_get())
TOUCH, AT_FLOOR = 0.06, 0.15


def ground_z(x, y):
    hit, *_ = terrain_bvh.ray_cast(Vector((x, y, 5000.0)), Vector((0, 0, -1)))
    return hit.z if hit is not None else None


failures = 0
heroes = bpy.data.collections["09_HERO_BUILDINGS"]
for instance in heroes.objects:
    matrix = instance.matrix_world
    floor = matrix.translation.z
    # The building's meshes together (a sign panel or a door is held by the wall of another object).
    meshes = [o for o in instance.instance_collection.all_objects if o.type == "MESH" and len(o.data.polygons)]
    if not meshes:
        continue
    names, bm = [], bmesh.new()
    for part in meshes:
        tmp = bmesh.new()
        tmp.from_mesh(part.data)
        tmp.transform(matrix @ part.matrix_world)
        for f in tmp.faces:
            f.material_index += len(names)
        names += [m.name if m else "?" for m in part.data.materials] or ["?"]
        me_ = bpy.data.meshes.new("check tmp")
        tmp.to_mesh(me_)
        tmp.free()
        bm.from_mesh(me_)
        bpy.data.meshes.remove(me_)
    if meshes:
        bm.faces.ensure_lookup_table()
        # Pieces: connected faces.
        piece_of, pieces = {}, []
        for face in bm.faces:
            if face in piece_of:
                continue
            stack, members = [face], []
            piece_of[face] = len(pieces)
            while stack:
                current = stack.pop()
                members.append(current)
                for edge in current.edges:
                    for other in edge.link_faces:
                        if other not in piece_of:
                            piece_of[other] = len(pieces)
                            stack.append(other)
            pieces.append(members)
        info = []
        for members in pieces:
            verts = {v for f in members for v in f.verts}
            coords = [v.co.copy() for v in verts]
            lowest = min(coords, key=lambda c: c.z)
            lo = Vector((min(c.x for c in coords), min(c.y for c in coords), min(c.z for c in coords)))
            hi = Vector((max(c.x for c in coords), max(c.y for c in coords), max(c.z for c in coords)))
            # Grounded: every bottom corner of the piece reaches the terrain under it.
            bottoms = [c for c in coords if c.z < lowest.z+0.05]
            under = [ground_z(c.x, c.y) for c in bottoms]
            grounded = all(g is not None and c.z <= g+0.02 for c, g in zip(bottoms, under))
            bvh = BVHTree.FromPolygons(coords, [[coords.index(v.co) for v in f.verts] for f in members]) \
                if False else None
            # Sample points for contact tests: corners, edge midpoints and face centres.
            samples = coords+[f.calc_center_median() for f in members]+[(e.verts[0].co+e.verts[1].co)/2
                                                                          for e in {e for f in members for e in f.edges}]
            info.append({"members":members, "coords":coords, "samples":samples, "lo":lo, "hi":hi, "grounded":grounded,
                         "gap":max((c.z-g for c, g in zip(bottoms, under) if g is not None), default=0.0)})
        # Touching: build one BVH per piece lazily; propagate support from grounded pieces.
        trees = {}

        def tree(k):
            if k not in trees:
                coords = info[k]["coords"]
                index = {id(v): i for i, v in enumerate({v for f in info[k]["members"] for v in f.verts})}
                verts = list({v for f in info[k]["members"] for v in f.verts})
                lookup = {v: i for i, v in enumerate(verts)}
                trees[k] = BVHTree.FromPolygons([v.co for v in verts], [[lookup[v] for v in f.verts] for f in info[k]["members"]])
            return trees[k]

        def touching(a, b):
            A, B = info[a], info[b]
            if any(A["lo"][i] > B["hi"][i]+TOUCH or B["lo"][i] > A["hi"][i]+TOUCH for i in range(3)):
                return False
            # Either piece's corners on the other's surface (a truss end on a wall face, a wall corner on a slab).
            if any(tree(b).find_nearest(c, TOUCH)[0] is not None for c in A["samples"]) or \
                    any(tree(a).find_nearest(c, TOUCH)[0] is not None for c in B["samples"]):
                return True
            # Or set deep into it: a corner enclosed by the other piece (a jet-bridge tunnel running into its rotunda
            # or through the terminal wall, a column inside its wheel bogie).
            return any(inside(c, b) for c in A["samples"]) or any(inside(c, a) for c in B["samples"])

        def inside(c, k):
            """Point c is enclosed by piece k: k has a surface above it, and one below it or on both sides of it."""
            lo, hi = info[k]["lo"], info[k]["hi"]
            if any(c[i] < lo[i]-TOUCH or c[i] > hi[i]+TOUCH for i in range(3)):
                return False
            t = tree(k)
            hit = lambda d: t.ray_cast(c, Vector(d), 1000.0)[0] is not None
            return hit((0, 0, 1)) and (hit((0, 0, -1)) or (hit((1, 0, 0)) and hit((-1, 0, 0))) or
                                       (hit((0, 1, 0)) and hit((0, -1, 0))))
        supported = {k for k, piece in enumerate(info) if piece["grounded"]}
        frontier = list(supported)
        while frontier:
            k = frontier.pop()
            for j in range(len(info)):
                if j not in supported and touching(k, j):
                    supported.add(j)
                    frontier.append(j)
        floating = [k for k in range(len(info)) if k not in supported]

        def material(k):
            index = info[k]["members"][0].material_index
            return names[index] if index < len(names) else "?"
        def resting(k):
            """Lowest corners of piece k sit on another piece straight below them."""
            mid = (info[k]["lo"]+info[k]["hi"])/2
            low = []
            for c in info[k]["coords"]:
                if c.z < info[k]["lo"].z+0.05:   # nudged 2 cm inwards, off the very edge of what it rests on
                    d = Vector((mid.x-c.x, mid.y-c.y, 0))
                    low.append(c+d.normalized()*0.02 if d.length > 0.04 else c)
            for j in range(len(info)):
                if j == k or info[j]["lo"].z > info[k]["lo"].z+0.01 or info[j]["hi"].z < info[k]["lo"].z-0.1:
                    continue
                if any(info[j]["lo"][i] > info[k]["hi"][i] or info[k]["lo"][i] > info[j]["hi"][i] for i in range(2)):
                    continue
                def on_or_in(c):
                    if tree(j).ray_cast(c+Vector((0, 0, 0.01)), Vector((0, 0, -1)), 0.12)[0] is not None:
                        return True
                    hit, normal, *_ = tree(j).ray_cast(c, Vector((0, 0, 1)), info[j]["hi"].z-c.z+0.01)
                    return hit is not None and normal.z > 0   # under j's top face: embedded in it
                if all(on_or_in(c) for c in low):
                    return True
            return False
        short = [k for k in range(len(info)) if not info[k]["grounded"] and info[k]["lo"].z <= floor+AT_FLOOR
                 and info[k]["gap"] > 0.02 and k in supported and not resting(k)]
        triangles = sum(len(p.vertices)-2 for part in meshes for p in part.data.polygons)
        status = "OK" if not floating else "FAIL"
        print(f"{status:4s} {instance.name[:60]:60s} {triangles:6d} tris  {len(info):4d} pieces"
              f"  floating {len(floating)}  short of ground {len(short)}", flush=True)
        for k in floating[:SHOW]:
            c = (info[k]["lo"]+info[k]["hi"])/2
            print(f"      floating piece at ({c.x:.1f}, {c.y:.1f}, {info[k]['lo'].z-floor:+.2f} m above floor)"
                  f" size {(info[k]['hi']-info[k]['lo']).to_tuple(2)}: {material(k)}", flush=True)
        for k in short[:SHOW]:
            c = (info[k]["lo"]+info[k]["hi"])/2
            print(f"      stops {info[k]['gap']:.2f} m above the terrain at ({c.x:.1f}, {c.y:.1f}): {material(k)}", flush=True)
        failures += len(floating)
        bm.free()
print("QC", "PASSED" if not failures else f"FAILED: {failures} floating pieces", flush=True)
if failures:
    sys.exit(1)
