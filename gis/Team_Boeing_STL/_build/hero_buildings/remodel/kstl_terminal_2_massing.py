"""Massing for the Terminal 2 remodel: its hall under one long curved roof.

Run with QGIS Python:  python-qgis remodel/kstl_terminal_2_massing.py
Reads the reference pack _working/hero_reference/KSTL/KSTL_terminal_2 (export_hero_reference.py) and writes its
massing.json for remodel/kstl_concourse.py:
  base  the hall's footprint squared up (OSM way/1024742753), at HALL_LOWER: the concrete lower storeys' top
  hall  the roof: its cross-section across the hall from the 2017 lidar (median roof height in 2.5 m strips, the same
        all along the 110 m length), nearly flat at about 18.9 m over one half and curving down to about 15.5 m at
        the other long side (kstl_terminals.png, kstl_ge_t2.png); glass curtain walls fill from HALL_LOWER up to it.
"""
import json
import sys
from pathlib import Path

import numpy as np
import shapely

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))
from airfield import ROOT  # noqa: E402

HALL_LOWER = 7.0
R = ROOT / "_working/hero_reference/KSTL/KSTL_terminal_2"
info = json.loads((R / "reference.json").read_text(encoding="utf-8"))
pts = np.load(R / "lidar.npy")
fp = shapely.Polygon(info["footprint"]).buffer(0)
x0, y0, x1, y1 = fp.bounds
inner = shapely.contains_xy(fp.buffer(-2.5), pts[:, 0], pts[:, 1]) & (np.abs(pts[:, 0]) < (x1-x0)/2-8)
edges = np.linspace(y0, y1, 15)
profile = []
for a, b in zip(edges, edges[1:]):
    sel = inner & (pts[:, 1] >= a) & (pts[:, 1] < b)
    if sel.sum() > 20:
        profile.append([round(float((a+b)/2), 2), round(float(np.median(pts[sel, 2])), 2)])
profile = np.asarray(profile)
z = np.convolve(np.pad(profile[:, 1], 1, mode="edge"), np.ones(3)/3, mode="valid")      # smooth the strip medians
# extend to the walls (straight-line continuation of the end strips) and keep it monotonic where it falls
z_lo = z[0]+(z[0]-z[1])*(profile[0, 0]-y0)/(profile[1, 0]-profile[0, 0])
z_hi = z[-1]+(z[-1]-z[-2])*(y1-profile[-1, 0])/(profile[-1, 0]-profile[-2, 0])
section = [[round(y0, 2), round(float(z_lo), 2)]]+[[float(y), round(float(h), 2)] for y, h in zip(profile[:, 0], z)] + \
          [[round(y1, 2), round(float(z_hi), 2)]]
ring = [[round(x0, 2), round(y0, 2)], [round(x1, 2), round(y0, 2)], [round(x1, 2), round(y1, 2)], [round(x0, 2), round(y1, 2)]]
massing = {"base": {"ring": ring, "height": HALL_LOWER},
           "upper": [],
           "hall": {"x0": round(x0, 2), "x1": round(x1, 2), "y0": round(y0, 2), "y1": round(y1, 2),
                    "section": section, "overhang": 2.5},
           "note": "Terminal 2 hall: concrete lower storeys to HALL_LOWER, glass above, one roof following the lidar "
                   "cross-section (kstl_terminal_2_massing.py)"}
(R / "massing.json").write_text(json.dumps(massing), encoding="utf-8")
print(f"Terminal 2 hall {x1-x0:.1f} x {y1-y0:.1f} m, roof section {[(round(y, 1), h) for y, h in section]}")
