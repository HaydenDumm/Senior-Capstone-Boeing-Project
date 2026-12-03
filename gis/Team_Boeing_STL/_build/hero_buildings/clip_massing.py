"""Clip a hand-made hero's massing so it stops at the hand-made heroes it abuts instead of running into them.

Run with QGIS Python:  python-qgis clip_massing.py <ICAO> <slug> --by <other slug> [<other slug> ...] [--gap 0.3]
OSM footprints of attached buildings overlap (Terminal 1's frontage runs under the vaults' edges, concourse ends
run into the terminal wings), and each model is built from its own footprint, so their walls and roofs cross. This
cuts, out of every ring of <slug>'s massing.json, the plan area of the other models: their massing rings and, for a
model with vaults, the vault row with its edge overhang, grown by --gap. The first run keeps the lidar massing as
massing_lidar.json and every run clips from that, so it can be re-run after the others change. --open drops
parts narrower than twice its value (an OSM outline's thin tail between buildings); --rectangle then squares the
base up to its minimum rotated rectangle (a box building whose OSM outline has stray corners); --round swaps round
parts of the outline (a garage's helical ramp tower) for a clean 20-sided cylinder joined smoothly into the base. A base cut into
pieces keeps its largest piece as the base; the others become blocks at the base height.
"""
import argparse
import json
import math
import sys
from pathlib import Path

import numpy as np
import shapely

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from airfield import ROOT  # noqa: E402

RIM_OUT = 0.7          # vault shells run this far past the vault squares (remodel/kstl_concourse.py)
parser = argparse.ArgumentParser()
parser.add_argument("icao")
parser.add_argument("slug")
parser.add_argument("--by", nargs="*", default=[])
parser.add_argument("--gap", type=float, default=0.3)
parser.add_argument("--open", type=float, default=0.5, help="drop parts narrower than twice this (m), e.g. thin OSM tails")
parser.add_argument("--rectangle", action="store_true", help="square the base up to its minimum rotated rectangle first")
parser.add_argument("--round", action="store_true",
                    help="replace round parts of the OSM outline (ramp towers) with clean 20-sided cylinders")
args = parser.parse_args()
REF = ROOT / "_working/hero_reference" / args.icao


def frame(slug):
    x, y, _, h = json.loads((REF / slug / "reference.json").read_text(encoding="utf-8"))["placement"]
    return x, y, h


def to_world(slug, geom):
    x, y, h = frame(slug)
    c, s = math.cos(h), math.sin(h)
    return shapely.transform(geom, lambda p: np.column_stack((x+p[:, 0]*c-p[:, 1]*s, y+p[:, 0]*s+p[:, 1]*c)))


def to_local(slug, geom):
    x, y, h = frame(slug)
    c, s = math.cos(-h), math.sin(-h)
    return shapely.transform(geom, lambda p: np.column_stack(((p[:, 0]-x)*c-(p[:, 1]-y)*s, (p[:, 0]-x)*s+(p[:, 1]-y)*c)))


def occupied(slug):
    path = REF / slug / "massing.json"
    m = json.loads(path.read_text(encoding="utf-8"))
    parts = [shapely.Polygon(b["ring"]).buffer(0) for b in [m["base"]]+m["upper"]+m.get("blocks", [])]
    if "vaults" in m:
        v = m["vaults"]
        du = np.array([math.cos(v["row_angle"]), math.sin(v["row_angle"])])
        dv = np.array([-du[1], du[0]])
        half = v["half"]+RIM_OUT
        squares = [shapely.Polygon([tuple(np.asarray(c)+du*i*half+dv*j*half) for i, j in ((-1, -1), (1, -1), (1, 1), (-1, 1))])
                   for c in v["centres"]]
        parts.append(shapely.union_all(squares).convex_hull)
    return to_world(slug, shapely.union_all(parts))


raw = REF / args.slug / "massing_lidar.json"
current = REF / args.slug / "massing.json"
if not raw.exists():
    raw.write_text(current.read_text(encoding="utf-8"), encoding="utf-8")
m = json.loads(raw.read_text(encoding="utf-8"))
cut = to_local(args.slug, shapely.union_all([occupied(s) for s in args.by]).buffer(args.gap, join_style="mitre"))


def ring_of(p):
    return np.round(np.asarray(p.exterior.coords)[:-1], 2).tolist()


def pieces(ring, min_area):
    g = shapely.Polygon(ring).buffer(0).difference(cut)
    g = g.buffer(-args.open, join_style="mitre").buffer(args.open, join_style="mitre").intersection(g)   # drop slivers
    out = [p.simplify(0.5) for p in getattr(g, "geoms", [g]) if p.geom_type == "Polygon" and p.area >= min_area]
    return sorted(out, key=lambda p: -p.area)


before = shapely.Polygon(m["base"]["ring"]).area
if args.rectangle:          # a plain box building whose OSM outline has stray corners and tails
    opened = shapely.Polygon(m["base"]["ring"]).buffer(0).buffer(-args.open, join_style="mitre").buffer(args.open, join_style="mitre")
    opened = max(getattr(opened, "geoms", [opened]), key=lambda g: g.area)
    m["base"]["ring"] = ring_of(opened.minimum_rotated_rectangle)
rounds = []
if args.round:              # arcs in the detailed OSM outline: runs of 6+ corners turning gently the same way
    fp = np.asarray(json.loads((REF / args.slug / "reference.json").read_text(encoding="utf-8"))["footprint"])
    k = len(fp)
    turn = np.array([np.cross(fp[i]-fp[i-1], fp[(i+1) % k]-fp[i]) /
                     (np.linalg.norm(fp[i]-fp[i-1])*np.linalg.norm(fp[(i+1) % k]-fp[i])+1e-9) for i in range(k)])
    gentle = (np.abs(turn) > 0.02) & (np.abs(turn) < 0.6)
    start = next((i for i in range(k) if not gentle[i]), 0)
    run = []
    for step in range(1, k+1):
        i = (start+step) % k
        if gentle[i] and (not run or np.sign(turn[i]) == np.sign(turn[run[-1]])):
            run.append(i)
            continue
        if len(run) >= 6:
            pts = fp[run]
            A = np.column_stack((2*pts, np.ones(len(pts))))
            (cx, cy, c0), *_ = np.linalg.lstsq(A, (pts**2).sum(axis=1), rcond=None)
            r = float(np.sqrt(c0+cx*cx+cy*cy))
            if 3 < r < 30:
                rounds.append((cx, cy, r))
        run = [i] if gentle[i] else []
    for cx, cy, r in rounds:
        # Cut OSM's lumpy arc away, then join a clean 20-sided cylinder back on with a smooth, tangent neck (the
        # convex hull of the cylinder and the deck next to it), so it is one building with continuous walls
        disc = shapely.Point(cx, cy).buffer(r+0.3, quad_segs=16)
        g = shapely.Polygon(m["base"]["ring"]).buffer(0).difference(disc)
        g = max(getattr(g, "geoms", [g]), key=lambda q: q.area)
        drum = shapely.Polygon([(cx+r*math.cos(2*math.pi*i/20), cy+r*math.sin(2*math.pi*i/20)) for i in range(20)])
        neck = shapely.union_all([drum, g.intersection(drum.buffer(4.0))]).convex_hull
        joined = shapely.union_all([g, neck]).simplify(0.2)
        m["base"]["ring"] = ring_of(max(getattr(joined, "geoms", [joined]), key=lambda q: q.area))
base_parts = pieces(m["base"]["ring"], 30)
out = dict(m)
out["base"] = {**m["base"], "ring": ring_of(base_parts[0])}
out["blocks"] = [{"ring": ring_of(p), "height": m["base"]["height"], "area": round(p.area)} for p in base_parts[1:]]
for b in m.get("blocks", []):
    out["blocks"] += [{**b, "ring": ring_of(p), "area": round(p.area)} for p in pieces(b["ring"], 5 if b.get("canopy") else 30)]
out["upper"] = [{**u, "ring": ring_of(p), "area": round(p.area)} for u in m["upper"] for p in pieces(u["ring"], 50)]
out["clipped_by"] = args.by
current.write_text(json.dumps(out), encoding="utf-8")
removed = before-sum(p.area for p in base_parts)
print(f"{args.slug}: clipped by {args.by}: base {before:.0f} -> {before-removed:.0f} m2 in {len(base_parts)} piece(s), "
      f"{len(out['upper'])} raised block(s), {len(out['blocks'])} block(s)")
