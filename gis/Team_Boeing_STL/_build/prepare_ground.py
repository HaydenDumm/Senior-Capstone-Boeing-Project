"""Split the terrain mesh by land-cover class so each class can get its own tiling ground material.

Run with QGIS Python after classify_landcover.py:  python-qgis prepare_ground.py <ICAO>
Terrain triangles that lie inside one land-cover polygon keep the terrain's own vertices; only triangles
on a class boundary are cut, and each piece sits on its triangle's plane, so the surface is unchanged.
Writes _working/terrain/<ICAO>/ground/<ICAO>_ground_r<row>_c<col>.npz (2.5 km tiles, matching the
imagery tiles), each holding vertices plus one triangle array per class.
"""
import json
import sys
from pathlib import Path

import numpy as np
import shapely
from osgeo import ogr

sys.path.insert(0, str(Path(__file__).resolve().parent))
from airfield import ROOT, parse_args  # noqa: E402

ogr.UseExceptions()
TILES = 4
args, field = parse_args(__doc__)
meta = json.loads(field.working("terrain_metadata.json").read_text(encoding="utf-8"))
origin = np.array([meta["origin_easting"], meta["origin_northing"]])
with np.load(field.working("mesh_triangles.npz")) as data:
    vertices = data["vertices"].astype(np.float64)
    triangles = data["triangles"]

ds = ogr.Open(str(ROOT / "_working/landcover" / f"{field.icao}_Landcover.gpkg"))
layer = ds.GetLayer()
polygons, codes = [], []
for feature in layer:
    geom = shapely.from_wkb(bytes(feature.GetGeometryRef().ExportToWkb()))
    polygons.append(shapely.transform(geom, lambda xy: xy-origin))
    codes.append(feature.GetField("code"))
polygons, codes = np.array(polygons), np.array(codes)
print(f"{len(polygons)} land-cover polygons, {len(triangles)} terrain triangles", flush=True)

corners = vertices[triangles]                       # (T, 3, 3)
tri_geoms = shapely.polygons(corners[:, :, :2])
tree = shapely.STRtree(polygons)
# Triangles entirely inside one polygon take that polygon's class as they are.
inside_tri, inside_poly = tree.query(tri_geoms, predicate="within")
whole = np.full(len(triangles), -1)
whole[inside_tri] = codes[inside_poly]
boundary = np.flatnonzero(whole < 0)
print(f"{len(triangles)-len(boundary)} whole triangles, {len(boundary)} on class boundaries", flush=True)

pairs_tri, pairs_poly = tree.query(tri_geoms[boundary], predicate="intersects")
pairs_tri = boundary[pairs_tri]
pieces = shapely.intersection(tri_geoms[pairs_tri], polygons[pairs_poly])
cut_vertices, cut_faces, cut_codes, cut_tile_points = [], [], [], []
for tri, code, piece in zip(pairs_tri, codes[pairs_poly], pieces):
    if piece.is_empty or piece.area < 1e-6:
        continue
    a, b, c = corners[tri]
    inverse = np.linalg.inv(np.column_stack((b[:2]-a[:2], c[:2]-a[:2])))
    parts = [piece] if piece.geom_type == "Polygon" else [g for g in getattr(piece, "geoms", []) if g.geom_type == "Polygon"]
    for part in parts:
        if part.area < 1e-6:
            continue
        for fragment in shapely.constrained_delaunay_triangles(part).geoms:
            xy = np.asarray(fragment.exterior.coords)[:3, :2]
            if np.cross(xy[1]-xy[0], xy[2]-xy[0]) < 0:
                xy = xy[::-1]
            w = (xy-a[:2])@inverse.T
            z = a[2]+w[:,0]*(b[2]-a[2])+w[:,1]*(c[2]-a[2])
            cut_vertices.append(np.column_stack((xy, z)))
            cut_codes.append(code)
cut_vertices = np.array(cut_vertices).reshape(-1, 3, 3) if cut_vertices else np.zeros((0, 3, 3))
cut_codes = np.array(cut_codes, dtype=np.int32)

# Area check: the class pieces must cover the terrain exactly once.
def area(tris):
    ab, ac = tris[:,1,:2]-tris[:,0,:2], tris[:,2,:2]-tris[:,0,:2]
    return np.abs(ab[:,0]*ac[:,1]-ab[:,1]*ac[:,0]).sum()/2
covered = area(corners[whole >= 0])+area(cut_vertices)
assert abs(covered-area(corners))/area(corners) < 0.002, (covered, area(corners))

out = field.work / "ground"
out.mkdir(exist_ok=True)
for old in out.glob("*.npz"):
    old.unlink()
x0, y1 = vertices[:,0].min(), vertices[:,1].max()
size = (vertices[:,0].max()-x0)/TILES+1e-6
def tile_of(points):
    return (np.clip(((y1-points[:,1])//size).astype(int), 0, TILES-1), np.clip(((points[:,0]-x0)//size).astype(int), 0, TILES-1))
whole_idx = np.flatnonzero(whole >= 0)
w_rows, w_cols = tile_of(corners[whole_idx].mean(axis=1))
c_rows, c_cols = tile_of(cut_vertices.mean(axis=1)) if len(cut_vertices) else (np.array([]), np.array([]))
summary = {}
for row in range(TILES):
    for col in range(TILES):
        sel_w = whole_idx[(w_rows == row) & (w_cols == col)]
        sel_c = np.flatnonzero((c_rows == row) & (c_cols == col))
        # Shared terrain vertices for whole triangles; cut pieces bring their own vertices.
        used, remap = np.unique(triangles[sel_w], return_inverse=True)
        tile_vertices = np.vstack((vertices[used], cut_vertices[sel_c].reshape(-1, 3))).astype(np.float32)
        faces_w = remap.reshape(-1, 3)
        faces_c = (len(used)+np.arange(len(sel_c)*3)).reshape(-1, 3)
        arrays = {"vertices":tile_vertices}
        for code in np.unique(np.concatenate((whole[sel_w], cut_codes[sel_c]))):
            arrays[f"class_{code}"] = np.vstack((faces_w[whole[sel_w] == code], faces_c[cut_codes[sel_c] == code])).astype(np.int32)
        np.savez_compressed(out / f"{field.icao}_ground_r{row}_c{col}.npz", **arrays)
        summary[f"r{row}c{col}"] = int(sum(len(v) for k,v in arrays.items() if k.startswith("class_")))
print(f"Saved {len(summary)} tiles, {sum(summary.values())} triangles "
      f"({len(cut_vertices)} from boundary cuts) -> {out}", flush=True)
