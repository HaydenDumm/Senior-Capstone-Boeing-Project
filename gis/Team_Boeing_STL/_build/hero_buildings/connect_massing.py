"""Add a link block joining a hand-made hero to a neighbouring hero model (a corridor between two buildings).

Run with QGIS Python, after clip_massing.py (which rewrites massing.json from the lidar massing):
    python-qgis connect_massing.py <ICAO> <slug> --to <other slug> [--width 8] [--height 4.5]
OSM sometimes maps a connecting corridor as a thin tail of one building's outline; clipping drops such tails, so the
link is rebuilt here as a plain block: --width wide, --height tall, along the shortest line between <slug>'s base and
the other model's massing, reaching 1 m into <slug>'s base and stopping flush at the other model's wall.
"""
import argparse
import json
import math
import sys
from pathlib import Path

import numpy as np
import shapely
from shapely.ops import nearest_points

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from airfield import ROOT  # noqa: E402

parser = argparse.ArgumentParser()
parser.add_argument("icao")
parser.add_argument("slug")
parser.add_argument("--to", required=True)
parser.add_argument("--width", type=float, default=8.0)
parser.add_argument("--height", type=float, default=4.5)
args = parser.parse_args()
REF = ROOT / "_working/hero_reference" / args.icao


def placement(slug):
    return json.loads((REF / slug / "reference.json").read_text(encoding="utf-8"))["placement"]


def to_world(slug, geom):
    x, y, _, h = placement(slug)
    c, s = math.cos(h), math.sin(h)
    return shapely.transform(geom, lambda p: np.column_stack((x+p[:, 0]*c-p[:, 1]*s, y+p[:, 0]*s+p[:, 1]*c)))


def to_local(slug, geom):
    x, y, _, h = placement(slug)
    c, s = math.cos(-h), math.sin(-h)
    return shapely.transform(geom, lambda p: np.column_stack(((p[:, 0]-x)*c-(p[:, 1]-y)*s, (p[:, 0]-x)*s+(p[:, 1]-y)*c)))


path = REF / args.slug / "massing.json"
m = json.loads(path.read_text(encoding="utf-8"))
m["blocks"] = [b for b in m.get("blocks", []) if not b.get("link")]          # re-runnable
mine = shapely.Polygon(m["base"]["ring"]).buffer(0)
o = json.loads((REF / args.to / "massing.json").read_text(encoding="utf-8"))
other = to_local(args.slug, to_world(args.to, shapely.union_all(
    [shapely.Polygon(b["ring"]).buffer(0) for b in [o["base"]]+o["upper"]+o.get("blocks", [])])))
a, b = (np.asarray(p.coords[0]) for p in nearest_points(mine, other))
d = (b-a)/np.linalg.norm(b-a)
n = np.array([-d[1], d[0]])*args.width/2
start, end = a-d*1.0, b+d*2.0
link = shapely.Polygon([start+n, end+n, end-n, start-n]).difference(other).difference(mine.buffer(-1.5))
link = max(getattr(link, "geoms", [link]), key=lambda g: g.area)
m["blocks"].append({"ring": np.round(np.asarray(link.exterior.coords)[:-1], 2).tolist(), "height": args.height,
                    "link": args.to, "area": round(link.area)})
path.write_text(json.dumps(m), encoding="utf-8")
print(f"{args.slug}: link to {args.to}, gap {np.linalg.norm(b-a):.1f} m, block {link.area:.0f} m2 at {args.height} m")
