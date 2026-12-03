"""Remove Blender's leftover startup scene from a hero asset file: a "Collection" holding only the 2 m default cube
(material "Material") and the default camera and light.

Run: blender --background blender/assets/<ICAO>/<slug>.blend --python remove_stray_cubes_blender.py
Changes nothing else; backs the .blend up first and saves only if something was removed.
"""
import shutil
from datetime import datetime, timezone
from pathlib import Path

import bpy

path = Path(bpy.data.filepath)
removed = []
for coll in [c for c in bpy.data.collections if c.name.split(".")[0] == "Collection" and not c.library]:
    objs = list(coll.all_objects)
    meshes = [o for o in objs if o.type == "MESH"]
    # Blender's startup scene: the 2 m cube with "Material", plus its camera and light, nothing else
    if len(meshes) == 1 and len(meshes[0].data.polygons) == 6 and tuple(round(d, 2) for d in meshes[0].dimensions) == (2.0, 2.0, 2.0) \
            and [m.name.split(".")[0] for m in meshes[0].data.materials if m] in ([], ["Material"]) \
            and all(o.type in ("MESH", "CAMERA", "LIGHT") for o in objs) and not coll.children:
        for o in objs:
            removed.append(o.name)
            bpy.data.objects.remove(o, do_unlink=True)
        bpy.data.collections.remove(coll)
if removed:
    backup = path.parent / "backups" / f"{path.stem}_before_cube_{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}.blend"
    backup.parent.mkdir(exist_ok=True)
    shutil.copy2(path, backup)
    bpy.data.orphans_purge(do_recursive=True)
    bpy.ops.wm.save_mainfile()
print("CUBES", path.stem, removed or "none")
