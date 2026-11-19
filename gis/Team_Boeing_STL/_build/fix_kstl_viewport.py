"""Repair only large-scene viewport/camera clipping in the existing main file."""
import shutil
from datetime import datetime, timezone
from pathlib import Path

import bpy

path = Path(bpy.data.filepath)
assert path.name == "KSTL.blend"
original_time = path.stat().st_mtime_ns
backup = path.parent / "backups" / ("KSTL_before_viewport_" + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + ".blend")
backup.parent.mkdir(exist_ok=True)
assert not backup.exists()
shutil.copy2(path, backup)
count = len(bpy.data.objects)
terrain = bpy.data.objects["KSTL_Terrain_10km"]
dimensions = tuple(terrain.dimensions)
for screen in bpy.data.screens:
    for area in screen.areas:
        if area.type == "VIEW_3D":
            area.spaces.active.clip_start = 100
            area.spaces.active.clip_end = 30000
            area.spaces.active.overlay.show_extras = False
for camera in bpy.data.cameras:
    camera.clip_start = 100
    camera.clip_end = 30000
note = bpy.data.texts.get("KSTL viewport - clipping") or bpy.data.texts.new("KSTL viewport - clipping")
note.clear()
note.write(
    "Large-area overview: View sidebar > Clip Start 100 m, End 30000 m.\n"
    "For building closeups, use Start 1 m and End 2000 m; distant terrain may be clipped.\n"
    "Camera/light overlays are hidden using Overlays > Extras.\n"
    "These are display settings only; geometry, elevations and scale are unchanged.\n"
)
assert len(bpy.data.objects) == count
assert tuple(terrain.dimensions) == dimensions
assert path.stat().st_mtime_ns == original_time
bpy.ops.wm.save_as_mainfile(filepath=str(path))
print("Saved clipping fix; objects", count, "terrain dimensions", dimensions, "backup", backup)
