"""Remove light fixtures from inside hero models, and stray scene lights from an asset file (Andrew: no lights inside
hangars).

Run: blender --background blender/assets/<ICAO>/<slug>.blend --python remove_interior_lights_blender.py
In every model collection's meshes, each connected piece that carries the lit "Hero - wall light" material (a fixture:
its lit face and the steel box around it) is deleted when it lies inside the building, more than INSET metres in from
the mesh's outline in plan; wall packs on the outside walls stay. Light objects outside the model collections (the
default point light a factory-startup setup leaves behind) are deleted. build_hero_assets_blender.py no longer adds
interior lights, so rebuilt models stay clean. Saves the file only when it changed something.
"""
from pathlib import Path

import bmesh
import bpy

INSET = 0.6
removed_fixtures, removed_lights = 0, []
for o in [o for o in bpy.data.objects if o.type == "LIGHT" and not o.library]:
    if not any("placement" in c for c in o.users_collection):
        removed_lights.append(o.name)
        bpy.data.objects.remove(o, do_unlink=True)
for model in [c for c in bpy.data.collections if "placement" in c and not c.library]:
    for o in [o for o in model.all_objects if o.type == "MESH"]:
        names = [m.name if m else "" for m in o.data.materials]
        lit = {i for i, n in enumerate(names) if "light" in n.lower()}
        if not lit:
            continue
        bm = bmesh.new()
        bm.from_mesh(o.data)
        xs = [v.co.x for v in bm.verts]
        ys = [v.co.y for v in bm.verts]
        x0, x1, y0, y1 = min(xs)+INSET, max(xs)-INSET, min(ys)+INSET, max(ys)-INSET
        seen, doomed = set(), set()
        for f in bm.faces:
            if f.material_index not in lit or f in seen:
                continue
            piece, stack = set(), [f]                  # the fixture: faces connected to the lit face
            while stack:
                g = stack.pop()
                if g in piece:
                    continue
                piece.add(g)
                stack.extend(h for v in g.verts for h in v.link_faces if h not in piece)
            seen |= piece
            verts = {v for g in piece for v in g.verts}
            cx = sum(v.co.x for v in verts)/len(verts)
            cy = sum(v.co.y for v in verts)/len(verts)
            if len(piece) <= 12 and x0 < cx < x1 and y0 < cy < y1:     # small, and inside the walls
                doomed |= piece
                removed_fixtures += 1
        if doomed:
            bmesh.ops.delete(bm, geom=list(doomed), context="FACES")
            bm.to_mesh(o.data)
        bm.free()
if removed_fixtures or removed_lights:
    bpy.ops.wm.save_mainfile()
print(f"LIGHTS {Path(bpy.data.filepath).name}: {removed_fixtures} interior fixtures removed, "
      f"stray lights removed {removed_lights}")
