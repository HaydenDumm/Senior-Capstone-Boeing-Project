"""Link an airfield's 15 NM region and its trees into the main scene.

Run: blender --background blender/<ICAO>/<ICAO>.blend --python link_region_blender.py -- <ICAO>
Needs build_region_blender.py and build_vegetation_blender.py. Links (relative paths) the collections
"<ICAO> region (15 NM)" from <ICAO>_region.blend and "<ICAO> vegetation" from <ICAO>_vegetation.blend into the
airport's root collection, so the scene shows the whole gaming area while those files hold its weight; rebuilding
either file updates the scene when it is next opened. Also pushes the clip distance of the scene cameras and of
every 3D view out to 80 km, so the circle's far edge (about 28 km from the runway) stays in sight, and turns on
Cycles camera culling (Render > Simplify > Culling, 10 % margin): renders skip the tree and building tiles and tree
instances outside the camera's view, which the region files mark for culling. Safe to re-run:
earlier links are replaced. Backs the .blend up first.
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
CLIP = 80000.0
sources = {f"{field.icao} region (15 NM)": path.parent / f"{field.icao}_region.blend",
           f"{field.icao} vegetation": path.parent / f"{field.icao}_vegetation.blend"}
for name, source in sources.items():
    assert source.exists(), f"Missing {source.name}: run build_region_blender.py / build_vegetation_blender.py first"
original_time = path.stat().st_mtime_ns
backup = path.parent / "backups" / f"{field.icao}_before_region_{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}.blend"
backup.parent.mkdir(exist_ok=True)
assert not backup.exists()
shutil.copy2(path, backup)

root = next(c for c in bpy.data.collections if "00_REFERENCE" in c.children and c.library is None)
for name, source in sources.items():
    for old in [c for c in root.children if c.name == name]:
        root.children.unlink(old)
    library = next((lib for lib in bpy.data.libraries if Path(bpy.path.abspath(lib.filepath)).resolve() == source.resolve()), None)
    if library is not None:
        library.reload()
    with bpy.data.libraries.load(str(source), link=True, relative=True) as (src, dst):
        dst.collections = [name]
    root.children.link(dst.collections[0])
scene = bpy.context.scene
scene.render.use_simplify = True
scene.cycles.use_camera_cull = True
scene.cycles.camera_cull_margin = 0.1
for camera in bpy.data.cameras:
    if camera.library is None:
        camera.clip_end = max(camera.clip_end, CLIP)
for screen in bpy.data.screens:
    for area in screen.areas:
        for space in area.spaces:
            if space.type == "VIEW_3D":
                space.clip_end = max(space.clip_end, CLIP)
if path.stat().st_mtime_ns != original_time:
    raise RuntimeError("The .blend changed while updating; refusing to overwrite another edit")
bpy.ops.wm.save_as_mainfile(filepath=str(path), relative_remap=True)
print("SAVED", path, "BACKUP", backup, "LINKED", ", ".join(sources), flush=True)
