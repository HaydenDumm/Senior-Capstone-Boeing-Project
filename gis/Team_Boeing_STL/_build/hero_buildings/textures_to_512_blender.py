"""Cap every texture an exported hero model uses at 512 px (Boeing's standard: one 512 px texture per model).

Run: blender --background blender/assets/<ICAO>/<slug>.blend --python textures_to_512_blender.py
For each image in the materials of the model collections (those with a "placement"; the hidden bake and procedural
sources are left alone), scaled so its longer side is LIMIT px, aspect kept:
  - the model's own images (blender/assets/<ICAO>/textures/: atlases, facade tiles) are scaled in place;
  - shared images (blender/textures/...: roof tiles, decks, decals used by many models and by the ground) are not
    touched: a 512 px copy is written to blender/assets/<ICAO>/textures/<name>_512.png and the exported materials
    point at the copy, so the full-size originals stay as they are for everything else.
Images already within LIMIT are left alone. Backs the .blend up first and saves it.
"""
import shutil
from datetime import datetime, timezone
from pathlib import Path

import bpy

LIMIT = 512
path = Path(bpy.data.filepath)
own = (path.parent / "textures").resolve()
backup = path.parent / "backups" / f"{path.stem}_before_512_{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}.blend"
backup.parent.mkdir(exist_ok=True)
shutil.copy2(path, backup)


def target(w, h):
    s = LIMIT/max(w, h)
    return max(1, round(w*s)), max(1, round(h*s))


done, copies = [], {}
nodes = [n for c in bpy.data.collections if "placement" in c and not c.library
         for o in c.all_objects if o.type == "MESH"
         for m in o.data.materials if m and m.node_tree
         for n in m.node_tree.nodes if n.type == "TEX_IMAGE" and n.image]
for node in nodes:
    img = node.image
    on_disk = Path(bpy.path.abspath(img.filepath)).resolve()
    if img.packed_file and not img.library and on_disk.parent == own and on_disk.exists():
        img.unpack(method="REMOVE")                    # a copy of a packed image: read the scaled file instead
        img.reload()
    w, h = img.size
    if max(w, h) <= LIMIT:
        continue
    file = Path(bpy.path.abspath(img.filepath)).resolve()
    if file.parent == own:
        if img.name not in done:                       # the model's own texture: scale it in place
            img.scale(*target(w, h))
            img.filepath_raw = str(file)
            img.file_format = "PNG"
            img.save()
            done.append(img.name)
        continue
    if img.name not in copies:                         # a shared texture: a 512 px copy for the export
        out = own / f"{file.stem}_512.png"
        copy = next((i for i in bpy.data.images if i.name == f"{file.stem} 512" and not i.library), None)
        if copy is None:                               # a fresh local image (the shared one may be linked)
            if not file.exists():                      # packed in the .blend only: write its pixels out first
                out.parent.mkdir(exist_ok=True)
                img.save_render(str(out))
                file = out
            copy = bpy.data.images.load(str(file), check_existing=False)
            copy.name = f"{file.stem} 512"
        if tuple(copy.size) != target(w, h):
            copy.scale(*target(w, h))
        out.parent.mkdir(exist_ok=True)
        copy.filepath_raw = str(out)
        copy.file_format = "PNG"
        copy.save()
        copy.filepath = bpy.path.relpath(str(out))
        copies[img.name] = copy
    node.image = copies[img.name]
bpy.ops.wm.save_mainfile()
print("TEX512", path.stem, "scaled:", done, "shared copies:", sorted(copies), f"(backup {backup.name})")
