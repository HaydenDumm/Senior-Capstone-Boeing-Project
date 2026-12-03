"""Massing for the Terminal 1 remodel: the four vaults and the low wings around them.

Run with QGIS Python:  python-qgis remodel/kstl_terminal_1_massing.py
Reads the reference pack _working/hero_reference/KSTL/KSTL_terminal_1 (export_hero_reference.py) and writes its
massing.json for remodel/kstl_concourse.py:
  vaults  Yamasaki's four groin vaults: OSM maps three of them as their own squares (way/176906202, way/176906197,
          way/176906199, each about 40.5 m square, 44 m apart); the fourth (west) one is the next square along the
          row, where the lidar shows the same 17-18 m crown. Crown = 95th percentile of the lidar on the vaults.
  base / blocks  the Terminal 1 footprint minus the vault row, split into its wings, each at its median lidar
          roof height (the west wing 7.6 m, the east wing 10.9 m); the largest is "base", the others "blocks".
"""
import json
import math
import sys
from pathlib import Path

import numpy as np
import shapely

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))
from airfield import ROOT  # noqa: E402

VAULT_IDS = ["way/176906202", "way/176906197", "way/176906199"]
R = ROOT / "_working/hero_reference/KSTL/KSTL_terminal_1"
info = json.loads((R / "reference.json").read_text(encoding="utf-8"))
pts = np.load(R / "lidar.npy")
fp = shapely.Polygon(info["footprint"]).buffer(0)
neighbours = {n["osm_id"]: n for n in info["neighbours"]}
squares = [shapely.Polygon(neighbours[i]["footprint"]).buffer(0) for i in VAULT_IDS]
centres = [np.asarray(s.minimum_rotated_rectangle.centroid.coords[0]) for s in squares]
order = np.argsort([c[0] for c in centres])
centres = [centres[i] for i in order]
step = (centres[-1]-centres[0])/(len(centres)-1)
angle = math.atan2(step[1], step[0])
half = float(np.mean([math.sqrt(s.area) for s in squares]))/2
# The fourth vault: one step further along the row, on whichever end the lidar shows a crown
candidates = [centres[0]-step, centres[-1]+step]
crowns = []
for c in candidates:
    near = np.hypot(pts[:, 0]-c[0], pts[:, 1]-c[1]) < half*0.5
    crowns.append(float(np.median(pts[near, 2])) if near.any() else 0.0)
extra = candidates[int(np.argmax(crowns))]
centres = sorted(centres+[extra], key=lambda c: c[0])
du, dv = np.array([math.cos(angle), math.sin(angle)]), np.array([-math.sin(angle), math.cos(angle)])
vault_squares = [shapely.Polygon([c+du*a*half+dv*b*half for a, b in ((-1, -1), (1, -1), (1, 1), (-1, 1))]) for c in centres]
on_vaults = shapely.contains_xy(shapely.union_all(vault_squares), pts[:, 0], pts[:, 1])
crown = round(float(np.percentile(pts[on_vaults, 2], 95)), 1)

# The vault shells overhang their squares by 0.7 m (kstl_concourse.py RIM_OUT): keep the wings 0.3 m clear of that
row = shapely.union_all(vault_squares).convex_hull.buffer(1.0, join_style="mitre")
rest = fp.difference(row).buffer(-1.5, join_style="mitre").buffer(1.5, join_style="mitre").difference(row)
wings = []
for part in getattr(rest, "geoms", [rest]):
    if part.geom_type != "Polygon" or part.area < 150:
        continue
    sel = shapely.contains_xy(part, pts[:, 0], pts[:, 1]) & (pts[:, 2] > 2.5) & (pts[:, 2] < 14)
    height = round(float(np.median(pts[sel, 2])), 1) if sel.sum() > 20 else 7.6
    simple = part.simplify(2.0).difference(row)          # simplifying can push an edge back under the vaults
    simple = max(getattr(simple, "geoms", [simple]), key=lambda g: g.area)
    ring = np.round(np.asarray(simple.exterior.coords)[:-1], 2).tolist()
    wings.append({"ring": ring, "height": height, "area": round(part.area)})
wings.sort(key=lambda w: -w["area"])
massing = {"base": wings[0], "upper": [], "blocks": wings[1:],
           "vaults": {"centres": [np.round(c, 2).tolist() for c in centres], "half": round(half, 2),
                      "row_angle": angle, "crown": crown, "osm": VAULT_IDS},
           "note": "Terminal 1: four groin vaults (three mapped in OSM, the west one added along the row) and the "
                   "footprint minus the vault row as wings at their lidar heights (kstl_terminal_1_massing.py)"}
(R / "massing.json").write_text(json.dumps(massing), encoding="utf-8")
print(f"Terminal 1: {len(centres)} vaults, {2*half:.1f} m square, {np.linalg.norm(step):.1f} m apart, row "
      f"{math.degrees(angle):.1f} deg, crown {crown} m (extra vault crown lidar {max(crowns):.1f} m); wings "
      f"{[(len(w['ring']), w['area'], w['height']) for w in wings]}")
