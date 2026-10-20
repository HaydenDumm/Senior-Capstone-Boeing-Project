"""Give houses and hangars gabled roofs, in place. Run after apply_building_heights_blender.py.

Run: blender --background blender/<ICAO>/<ICAO>.blend --python apply_roof_shapes_blender.py -- <ICAO>
Then re-run apply_building_textures_blender.py so the new faces get UVs and materials.
A house or hangar whose footprint fills at least 85% of its minimum-area rectangle is rebuilt as that
rectangle with a gable roof along its long side: houses 30 degrees, hangars 8 degrees. The measured (or
placeholder) height becomes the ridge; the eaves sit lower by the roof rise, never below 2.5 m.
Irregular footprints and flat-roofed building types are left as they are. Buildings that already have a
gable are skipped. Backs the .blend up first.
"""
import math
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path

import bmesh
import bpy
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from airfield import parse_args  # noqa: E402

args, field = parse_args(__doc__)
path = Path(bpy.data.filepath)
assert path.name == f"{field.icao}.blend", f"Open blender/{field.icao}/{field.icao}.blend, not {path.name}"
PITCH = {"house":30.0, "hangar":8.0}
original_time = path.stat().st_mtime_ns
backup = path.parent / "backups" / f"{field.icao}_before_roofs_{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}.blend"
backup.parent.mkdir(exist_ok=True)
assert not backup.exists()
shutil.copy2(path, backup)


def hull(points):
    points = sorted(set(map(tuple, points)))
    def half(seq):
        out = []
        for p in seq:
            while len(out) >= 2 and np.cross(np.subtract(out[-1], out[-2]), np.subtract(p, out[-2])) <= 0:
                out.pop()
            out.append(p)
        return out
    lower, upper = half(points), half(reversed(points))
    return np.array(lower[:-1]+upper[:-1])


def min_rectangle(points):
    """Minimum-area bounding rectangle: (centre, long-axis unit vector, long half-length, short half-width)."""
    best = None
    h = hull(points)
    for a, b in zip(h, np.roll(h, -1, axis=0)):
        axis = (b-a)/np.linalg.norm(b-a)
        normal = np.array([-axis[1], axis[0]])
        u, v = h@axis, h@normal
        area = (u.max()-u.min())*(v.max()-v.min())
        if best is None or area < best[0]:
            centre = axis*(u.max()+u.min())/2+normal*(v.max()+v.min())/2
            best = (area, centre, axis, normal, (u.max()-u.min())/2, (v.max()-v.min())/2)
    area, centre, axis, normal, half_u, half_v = best
    if half_v > half_u:
        axis, normal, half_u, half_v = normal, -axis, half_v, half_u
    return area, centre, axis, normal, half_u, half_v


def polygon_area(points):
    x, y = points[:,0], points[:,1]
    return abs(np.dot(x, np.roll(y, -1))-np.dot(y, np.roll(x, -1)))/2


shaped, skipped = {"house":0, "hangar":0}, 0
for obj in bpy.data.objects:
    kind = obj.get("texture_style")
    if obj.type != "MESH" or kind not in PITCH or obj.get("roof_shape") or obj.get("is_tower"):
        continue
    mesh = obj.data
    coords = np.array([v.co for v in mesh.vertices])
    height = float(obj["height_metres"])
    top = coords[np.abs(coords[:,2]-height) < 1e-3][:, :2]
    if len(top) < 3:
        skipped += 1
        continue
    # Footprint area from the roof faces (works for footprints with holes too).
    bm = bmesh.new()
    bm.from_mesh(mesh)
    footprint = sum(f.calc_area() for f in bm.faces if f.normal.z > 0.5)
    bm.free()
    area, centre, axis, normal, half_u, half_v = min_rectangle(top)
    if footprint/area < 0.85 or half_v < 1.5:
        skipped += 1
        continue
    bottom = float(coords[:,2].min())
    rise = half_v*math.tan(math.radians(PITCH[kind]))
    eave = max(2.5, height-rise)
    ridge = eave+rise
    corners = [centre+s*half_u*axis+t*half_v*normal for s,t in ((-1,-1),(1,-1),(1,1),(-1,1))]
    ridge_ends = [centre-half_u*axis, centre+half_u*axis]
    vertices = [(float(c[0]), float(c[1]), z) for z, ring in ((bottom, corners), (eave, corners), (ridge, ridge_ends))
                for c in ring]
    faces = [(0,1,5,4), (1,2,6,5), (2,3,7,6), (3,0,4,7),  # walls
             (4,5,9,8), (6,7,8,9),                       # roof slopes
             (5,6,9), (7,4,8),                           # gable ends
             (3,2,1,0)]                                   # floor
    mesh.clear_geometry()
    mesh.from_pydata(vertices, [], faces)
    mesh.update()
    bm = bmesh.new()
    bm.from_mesh(mesh)
    bmesh.ops.recalc_face_normals(bm, faces=list(bm.faces))
    assert all(e.is_manifold for e in bm.edges) and bm.calc_volume(signed=True) > 0, obj.name
    bm.to_mesh(mesh)
    bm.free()
    obj["roof_shape"] = "gable"
    obj["roof_pitch_degrees"] = PITCH[kind]
    obj["eave_metres"] = round(float(eave), 2)
    obj["height_metres"] = round(float(ridge), 3)
    shaped[kind] += 1

if path.stat().st_mtime_ns != original_time:
    raise RuntimeError("The .blend changed while updating; refusing to overwrite another edit")
bpy.ops.wm.save_as_mainfile(filepath=str(path))
print(f"SAVED {path} BACKUP {backup}", flush=True)
print(f"GABLED {shaped}; left {skipped} irregular or narrow footprints flat", flush=True)
