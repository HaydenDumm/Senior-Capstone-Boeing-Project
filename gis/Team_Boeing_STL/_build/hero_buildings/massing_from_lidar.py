"""Low-poly massing for a hand-remodelled hero building from its reference pack (export_hero_reference.py).

Run with QGIS Python:  python-qgis massing_from_lidar.py <ICAO> <slug> [--step 2.5] [--min-area 300]
The main roof is the most common lidar height inside the footprint (0.5 m bins, ignoring anything under 2.5 m).
Regions standing more than --step metres above it (smoothed, at least --min-area m2) become raised blocks at their
median height. Writes _working/hero_reference/<ICAO>/<slug>/massing.json:
  base   the footprint simplified 2 m, at the main roof height
  upper  raised blocks (simplified 2.5 m), each with its roof height
"""
import argparse
import json
import sys
from pathlib import Path

import numpy as np
import shapely
from scipy import ndimage
from scipy.interpolate import NearestNDInterpolator

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from airfield import ROOT  # noqa: E402

parser = argparse.ArgumentParser()
parser.add_argument("icao")
parser.add_argument("slug")
parser.add_argument("--step", type=float, default=2.5)
parser.add_argument("--min-area", type=float, default=300)
args = parser.parse_args()
R = ROOT / "_working/hero_reference" / args.icao / args.slug
info = json.loads((R / "reference.json").read_text(encoding="utf-8"))
pts = np.load(R / "lidar.npy")
fp = shapely.Polygon(info["footprint"])
x0, y0, x1, y1 = fp.bounds
xx, yy = np.meshgrid(np.arange(x0, x1, 1.0)+0.5, np.arange(y0, y1, 1.0)+0.5)
inside = shapely.contains_xy(fp, xx, yy)
h = NearestNDInterpolator(pts[:, :2], pts[:, 2])(xx, yy)
roof = h[inside & (h > 2.5)]
counts, edges = np.histogram(roof, bins=np.arange(2.5, roof.max()+0.5, 0.5))
main = float(edges[np.argmax(counts)]+0.25)
low = round(float(np.median(roof[np.abs(roof-main) < 1.0])), 1)
high = ndimage.binary_closing(ndimage.binary_opening(inside & (h > low+args.step), iterations=3), iterations=4) & inside
labels, n = ndimage.label(high)
upper = []
for i in range(1, n+1):
    cells = labels == i
    if cells.sum() < args.min_area:
        continue
    region = shapely.union_all([shapely.box(x-0.5, y-0.5, x+0.5, y+0.5) for x, y in zip(xx[cells], yy[cells])])
    region = region.simplify(2.5).intersection(fp.buffer(0.01))
    for part in getattr(region, "geoms", [region]):
        if part.geom_type == "Polygon" and part.area > args.min_area:
            sel = shapely.contains_xy(part, pts[:, 0], pts[:, 1])
            upper.append({"ring": np.round(np.asarray(part.exterior.coords)[:-1], 2).tolist(),
                          "height": round(float(np.median(pts[sel, 2])), 1), "area": round(part.area)})
base = fp.simplify(2.0)
massing = {"base": {"ring": np.round(np.asarray(base.exterior.coords)[:-1], 2).tolist(), "height": low},
           "upper": upper,
           "note": "base = whole footprint (simplified 2 m) to the main roof; upper = regions more than "
                   f"{args.step} m higher, stacked from the main roof up"}
(R / "massing.json").write_text(json.dumps(massing), encoding="utf-8")
print(f"{args.slug}: footprint {len(fp.exterior.coords)-1} -> {len(base.exterior.coords)-1} corners, main roof {low} m; "
      f"raised blocks: {[(len(u['ring']), u['area'], u['height']) for u in upper] or 'none'}")
