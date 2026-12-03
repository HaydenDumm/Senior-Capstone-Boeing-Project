"""Seat hand-made hero models on the Blender scene's terrain (the convention of prepare_hero_footprints.py).

Run with QGIS Python after export_hero_reference.py / massing (and clip_massing.py, group_massing.py) for each slug:
    python-qgis scene_ground.py <ICAO> <slug> [<slug> ...]
export_hero_reference.py takes a model's floor from the 2017 lidar ground, but the scene's terrain is not that ground:
across the airfield it is flattened to one apron level (KSTL: 4.29 m), several metres below the real apron by the
terminals, so models on lidar floors float. Here, from the terrain mesh (_working/terrain/<ICAO>/mesh_triangles.npz,
the mesh the scene is built from), sampled every 2 m under the model's massing and along its outlines:
  floor  the median ground                                  -> reference.json placement[2] (the lidar floor is kept
                                                               as floor_lidar)
  base   the lowest ground less 0.3 m, relative to the floor -> reference.json "base": the remodel takes its walls
                                                               down to it, so nothing floats where the ground falls
  z0     for each building of a group (group_massing.py), its own median ground relative to the floor (a group's
         floor is its first building's own ground)
Heights stay as measured (lidar, above each building's own ground). Re-run the remodel (it copies the placement into
the model collection) and place_hero_buildings_blender.py afterwards.
"""
import json
import math
import sys
from pathlib import Path

import numpy as np
import shapely

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from airfield import ROOT, parse_args  # noqa: E402
from terrain_mesh import TerrainMesh  # noqa: E402

args, field = parse_args(__doc__, lambda p: p.add_argument("slugs", nargs="+"))
terrain = TerrainMesh(field)
lo, hi = np.asarray(terrain.domain.bounds[:2]), np.asarray(terrain.domain.bounds[2:])


def ground_under(poly):
    x0, y0, x1, y1 = poly.bounds
    px, py = np.meshgrid(np.arange(x0+1, x1, 2.0), np.arange(y0+1, y1, 2.0))
    inside = shapely.contains_xy(poly, px, py)
    outline = np.asarray(poly.exterior.segmentize(2.0).coords)
    pts = np.vstack((np.column_stack((px[inside], py[inside])), outline[:, :2]))
    pts = np.clip(pts, lo, hi)
    return terrain.elevation(pts[:, 0], pts[:, 1])


for slug in args.slugs:
    R = ROOT / "_working/hero_reference" / field.icao / slug
    info = json.loads((R / "reference.json").read_text(encoding="utf-8"))
    massing = json.loads((R / "massing.json").read_text(encoding="utf-8"))
    x, y, z_old, h = info["placement"]
    c, s = math.cos(h), math.sin(h)

    def world(ring):
        return shapely.Polygon([(x+px_*c-py_*s, y+px_*s+py_*c) for px_, py_ in ring]).buffer(0)

    # a group's floor is its first building's own ground (its other buildings get their own z0 below)
    parts = [massing["base"]]+massing["upper"]+([] if "group" in massing else massing.get("blocks", []))
    rings = [world(p["ring"]) for p in parts]
    if "vaults" in massing or "hall" in massing:     # the whole footprint for terminals with vaults or a hall
        rings.append(world(info["footprint"]))
    ground = np.concatenate([ground_under(r) for r in rings])
    floor = float(np.median(ground))
    base = float(ground.min())-floor-0.3
    info.setdefault("floor_lidar", z_old)
    info["placement"][2] = round(floor, 3)
    info["base"] = round(base, 3)
    info["ground_range"] = round(float(np.ptp(ground)), 2)
    (R / "reference.json").write_text(json.dumps(info), encoding="utf-8")
    grouped = 0
    for key in ("blocks",):
        for b in massing.get(key, []):
            if "z0" in b:                             # a building of a group: its own ground
                g = ground_under(world(b["ring"]))
                b["z0"] = round(float(np.median(g))-floor, 2)
                b["base"] = round(float(g.min())-floor-0.3, 2)
                grouped += 1
    (R / "massing.json").write_text(json.dumps(massing), encoding="utf-8")
    print(f"{slug:24s} floor {z_old:6.2f} (lidar) -> {floor:6.2f} (scene terrain), walls down to {base:+.2f} m, "
          f"ground under it spans {np.ptp(ground):.1f} m" + (f", {grouped} grouped buildings re-seated" if grouped else ""))
