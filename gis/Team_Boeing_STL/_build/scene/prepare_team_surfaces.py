"""Drape the team's final taxiway / apron / shoulder surfaces and taxiway paint lines for an airfield's Blender scene.

Run with QGIS Python after prepare_terrain.py:  python-qgis prepare_team_surfaces.py <ICAO>
Reads the team's GIS layers (St_Louis/Data/Culture/Airfields_Boeing/<ICAO>/Vectors/, the delivery):
  <ICAO>_Surfaces.gpkg       TAXIWAY, APRON, TAXIWAY_SHOULDER, RUNWAY_SHOULDER and STOPWAY polygons (runways stay as
                             built from the FAA survey, which these match); each draped on the terrain (lift 0.10 m),
                             clipped so none overlaps a runway or another (aprons first, then taxiways, stopways,
                             shoulders). Pavement type from `surface` (CONC concrete, ASPH asphalt); where it only says
                             PAVED (or nothing), the commoner of concrete / asphalt in our NAIP land cover under it.
  <ICAO>_Marking_Lines.gpkg  taxiway paint as FAA-style strips: `width_in` per line, `style` SOLID, DOUBLE_SOLID (edge:
                             two lines a width apart), DOUBLE_DASHED_15_25 (dashed edge, 15 ft on 25 ft off),
                             HOLD_4LINE (two solid, two dashed 3 ft / 3 ft), ILS_LADDER (two rails and rungs),
                             SOLID_DASHED_PAIR (non-movement boundary), DASHED_SINGLE; colour from `color` (yellow when
                             empty). Runway lines (RWY_*) are skipped: that paint is the scene's (identical to the
                             team's Marking_Areas), unpainted styles (BOUNDARY, NOT_PAINTED, zero width) too. Paint is
                             clipped to pavement and draped 1.5 cm above it.
Writes _working/terrain/<ICAO>/<ICAO>_team_surfaces_blender.json; apply_team_surfaces_blender.py puts it in the scene.
"""
import json
import sys
from pathlib import Path

import numpy as np
import shapely
from osgeo import gdal
from shapely.geometry import LineString
from shapely.ops import substring, unary_union

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from airfield import ROOT, parse_args  # noqa: E402
from terrain_mesh import TerrainMesh, line_parts, polygon_parts  # noqa: E402

FT, IN = 0.3048, 0.0254
ORDER = ("APRON", "TAXIWAY", "STOPWAY", "TAXIWAY_SHOULDER", "RUNWAY_SHOULDER")
args, field = parse_args(__doc__)
terrain = TerrainMesh(field)
domain = terrain.domain
src = field.vectors
surfaces = list(terrain.features(src / f"{field.icao}_Surfaces.gpkg", ROOT, repair=True))
lines = list(terrain.features(src / f"{field.icao}_Marking_Lines.gpkg", ROOT, repair=True))

# ---- land cover for PAVED surfaces (classify_landcover.py: 6 asphalt, 7 concrete)
lc_ds = gdal.Open(str(ROOT / "_working/landcover" / f"{field.icao}_landcover_2m.tif"))
lc, lgt = lc_ds.ReadAsArray(), lc_ds.GetGeoTransform()


def guess(poly):
    """Concrete or asphalt by the land cover under a polygon (local metres)."""
    pts = shapely.get_coordinates(poly.representative_point())
    x0, y0, x1, y1 = poly.bounds
    xs, ys = np.meshgrid(np.arange(x0, x1, 4.0), np.arange(y0, y1, 4.0))
    xs, ys = xs.ravel(), ys.ravel()
    inside = shapely.contains_xy(poly, xs, ys)
    if not inside.any():
        xs, ys = pts[:, 0], pts[:, 1]
    else:
        xs, ys = xs[inside], ys[inside]
    c = ((xs+terrain.origin[0]-lgt[0])/lgt[1]).astype(int)
    r = ((ys+terrain.origin[1]-lgt[3])/lgt[5]).astype(int)
    ok = (r >= 0) & (r < lc.shape[0]) & (c >= 0) & (c < lc.shape[1])
    v = lc[r[ok], c[ok]]
    return "concrete" if np.sum(v == 7) >= np.sum(v == 6) else "asphalt"


runways = unary_union([g for rec, g in surfaces if rec["attributes"].get("surface_class") == "RUNWAY"])
covered = runways
pavement, stats = [], {}
for cls in ORDER:
    for rec, geom in [(r, g) for r, g in surfaces if r["attributes"].get("surface_class") == cls]:
        piece = shapely.make_valid(geom).intersection(domain).difference(covered)
        piece = unary_union(polygon_parts(piece, 1.0))
        if piece.is_empty or piece.area < 1:
            continue
        code = (rec["attributes"].get("surface") or "").upper()
        kind = "concrete" if code.startswith("CONC") else "asphalt" if code.startswith("ASPH") else guess(piece)
        pavement.append({**rec, **terrain.drape(piece, 0.10), "surface_class": cls, "pavement": kind,
                         "pavement_from": "surface field" if code[:4] in ("CONC", "ASPH") else "NAIP land cover"})
        covered = covered.union(piece)
        stats[f"{cls} {kind}"] = stats.get(f"{cls} {kind}", 0)+1
paved = covered


def dashed(line, on, off):
    out, d, L = [], 0.0, line.length
    while d < L:
        out.append(substring(line, d, min(d+on, L)))
        d += on+off
    return out


def offset(line, dist):
    if abs(dist) < 1e-6:
        return [line]
    o = line.offset_curve(dist, join_style="mitre", mitre_limit=3.0)
    return line_parts(o)


def strip(parts, width):
    return [p.buffer(width/2, cap_style="flat", join_style="mitre", mitre_limit=3.0) for p in parts if p.length > 0.05]


paint = {"YELLOW": [], "WHITE": []}
skipped = {}
for rec, geom in lines:
    a = rec["attributes"]
    kind, style = a.get("mark_type") or "", a.get("style") or "SOLID"
    w = float(a.get("width_in") or 0)*IN
    if kind.startswith("RWY_") or style in ("BOUNDARY", "NOT_PAINTED") or w <= 0:
        skipped[kind or "?"] = skipped.get(kind or "?", 0)+1
        continue
    colour = "WHITE" if (a.get("color") or "").upper() == "WHITE" else "YELLOW"
    shapes = []
    for line in line_parts(geom.intersection(domain)):
        if style == "DOUBLE_SOLID":                 # edge: two lines, a line width apart
            shapes += strip(offset(line, w)+offset(line, -w), w)
        elif style == "DOUBLE_DASHED_15_25":
            for side in (w, -w):
                for o in offset(line, side):
                    shapes += strip(dashed(o, 15*FT, 25*FT), w)
        elif style == "HOLD_4LINE":                 # two solid, two dashed (3 ft / 3 ft), lines and gaps 6 in
            lw = 6*IN
            for k, solid in ((-1.5, True), (-0.5, True), (0.5, False), (1.5, False)):
                for o in offset(line, k*2*lw):
                    shapes += strip([o] if solid else dashed(o, 3*FT, 3*FT), lw)
        elif style == "ILS_LADDER":                 # two rails, rungs every 1.5 m
            rail = 12*IN
            for side in (w/2-rail/2, -(w/2-rail/2)):
                shapes += strip(offset(line, side), rail)
            d = 0.75
            while d < line.length:
                p = line.interpolate(d)
                q = line.interpolate(min(d+0.1, line.length))
                t = np.array([q.x-p.x, q.y-p.y])
                n = np.array([-t[1], t[0]])/max(np.linalg.norm(t), 1e-9)*w/2
                shapes.append(LineString([(p.x-n[0], p.y-n[1]), (p.x+n[0], p.y+n[1])]).buffer(rail/2, cap_style="flat"))
                d += 1.5
        elif style == "SOLID_DASHED_PAIR":          # non-movement boundary: solid line and dashed line, 6 in apart
            lw = max(w, 6*IN)
            shapes += strip(offset(line, -lw), lw)
            for o in offset(line, lw):
                shapes += strip(dashed(o, 3*FT, 3*FT), lw)
        elif style in ("DASHED_SINGLE", "DASHED_120_80"):
            on, off = (3*FT, 3*FT) if style == "DASHED_SINGLE" else (120*FT, 80*FT)
            shapes += strip(dashed(line, on, off), w)
        else:                                       # SOLID
            shapes += strip([line], w)
    paint[colour] += shapes
painted = {}
for colour, shapes in paint.items():
    if not shapes:
        continue
    g = unary_union(shapes).intersection(paved)
    if g.area > 0:
        painted[colour.lower()] = {**terrain.drape(g, 0.115), "lift": 0.115, "area_m2": g.area}
stats.update({"paint_m2": {k: round(v["area_m2"], 1) for k, v in painted.items()}, "lines_skipped": skipped,
              "surfaces_draped": len(pavement)})
out = {"origin_easting": int(terrain.origin[0]), "origin_northing": int(terrain.origin[1]),
       "source": str(src.relative_to(ROOT)), "pavement": pavement, "paint": painted, "stats": stats}
field.working("team_surfaces_blender.json").write_text(json.dumps(out, separators=(",", ":")), encoding="utf-8")
print(field.icao, json.dumps(stats), flush=True)
