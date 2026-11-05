"""Low-poly buildings for an airfield's 15 NM outer ring: every OSM building as a flat-roofed box on the ring terrain.

Run with QGIS Python after fetch_region_data.py and prepare_region_terrain.py:  python-qgis prepare_region_buildings.py <ICAO>
Buildings inside the 10 km square are left to the scene (it has its own, with lidar heights near the airfield).
Each footprint (OSM way or multipolygon from the region's clip of the state extracts, ODbL, unverified) is simplified to 0.5 m; footprints under MIN_AREA go.
Height: the OSM height or levels tags, else a placeholder by building type (airfield.building_height): no lidar out
here. The walls reach from the lowest terrain under the footprint less 0.3 m (so nothing floats) to the median
terrain plus the height; the roof is flat (triangulated). Each building gets a wall and a roof colour from a muted
palette by kind (homes: sidings and shingle greys; commercial and industrial: light concretes and dark membranes).
Writes _working/region/<ICAO>/buildings/<ICAO>_buildings_r<row>_c<col>.npz per 8 km tile: vertices (Blender metres),
triangles, face_kind (0 wall, 1 roof) and face_rgb (sRGB 0-1); plus <ICAO>_buildings.json with the counts.
"""
import json
import sys
from pathlib import Path

import numpy as np
import shapely
from shapely.geometry import Polygon

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from airfield import building_height, parse_args  # noqa: E402
from region_mesh import RegionMesh, osm_features, region_folder  # noqa: E402

MIN_AREA = 12.0
TILE = 8000.0
HOMES = {"house", "detached", "semidetached_house", "terrace", "residential", "bungalow", "garage", "garages", "shed",
         "apartments", "dormitory", "cabin"}
HOME_WALLS = [(0.78, 0.76, 0.70), (0.70, 0.68, 0.62), (0.62, 0.62, 0.60), (0.55, 0.47, 0.38), (0.60, 0.40, 0.32),
              (0.82, 0.82, 0.80), (0.50, 0.52, 0.50)]
HOME_ROOFS = [(0.22, 0.22, 0.22), (0.30, 0.28, 0.26), (0.18, 0.18, 0.20), (0.36, 0.30, 0.25), (0.26, 0.24, 0.22)]
OTHER_WALLS = [(0.70, 0.69, 0.66), (0.62, 0.60, 0.56), (0.76, 0.74, 0.70), (0.52, 0.50, 0.48), (0.66, 0.58, 0.48)]
OTHER_ROOFS = [(0.55, 0.55, 0.54), (0.70, 0.70, 0.68), (0.25, 0.25, 0.26), (0.42, 0.42, 0.42)]
args, field = parse_args(__doc__)
folder = region_folder(field.icao)
ring = RegionMesh(field.icao)
region = ring.region
ox, oy = region["origin_easting"], region["origin_northing"]
cx, cy = region["centre_local"]
radius = region["radius_m"]
core = [v-o for v, o in zip(region["core_bounds_utm"], (ox, oy, ox, oy))]
# ---- Footprints (each OSM id once), in Blender metres
footprints = []
for tags, geom in osm_features(field.icao, "multipolygons"):
    if tags.get("building") in (None, "no"):
        continue
    geom = shapely.transform(shapely.make_valid(geom), lambda xy: xy-(ox, oy)).simplify(0.5)
    for part in shapely.get_parts(geom):
        if part.geom_type != "Polygon" or part.area < MIN_AREA:
            continue
        px, py = part.centroid.x, part.centroid.y
        if core[0] < px < core[2] and core[1] < py < core[3]:
            continue
        if np.hypot(px-cx, py-cy) > radius-20:
            continue
        footprints.append((part, tags))
print(f"{len(footprints)} footprints in the outer ring", flush=True)

# ---- Extrude, tile by tile
x0, y0 = region["bounds_utm"][0]-ox, region["bounds_utm"][1]-oy
out = folder / "buildings"
out.mkdir(exist_ok=True)
for old in out.glob("*.npz"):
    old.unlink()
rng = np.random.default_rng(64)
tiles = {}
for poly, tags in footprints:
    c = poly.centroid
    tiles.setdefault((int((c.y-y0)//TILE), int((c.x-x0)//TILE)), []).append((poly, tags))
total_tris, heights_tagged = 0, 0
for (row, col), items in sorted(tiles.items()):
    polys = np.array([p for p, _ in items])
    rings = [np.asarray(p.exterior.coords)[:-1] for p in polys]
    ground_pts = np.concatenate(rings)
    ground = ring.elevation(ground_pts[:, 0], ground_pts[:, 1])
    split = np.cumsum([len(r) for r in rings])[:-1]
    grounds = np.split(ground, split)
    tri_parts = shapely.get_parts(shapely.constrained_delaunay_triangles(polys), return_index=True)
    roof_tris, roof_of = tri_parts
    roof_coords = shapely.get_coordinates(roof_tris).reshape(-1, 4, 2)[:, :3]
    verts, faces, kinds, rgbs = [], [], [], []
    tops = np.zeros(len(polys))
    n = 0
    for i, ((poly, tags), r, g) in enumerate(zip(items, rings, grounds)):
        g = g[np.isfinite(g)]
        if not len(g):
            continue
        h, source, placeholder = building_height(tags)
        heights_tagged += not placeholder
        base, top = float(g.min())-0.3, float(np.median(g))+h
        tops[i] = top
        home = tags.get("building") in HOMES
        wall = np.array((HOME_WALLS if home else OTHER_WALLS)[rng.integers(len(HOME_WALLS if home else OTHER_WALLS))])
        roof = np.array((HOME_ROOFS if home else OTHER_ROOFS)[rng.integers(len(HOME_ROOFS if home else OTHER_ROOFS))])
        wall, roof = np.clip(wall*rng.uniform(0.92, 1.08), 0, 1), np.clip(roof*rng.uniform(0.9, 1.1), 0, 1)
        if Polygon(r).exterior.is_ccw is False:
            r = r[::-1]
        m = len(r)
        verts.append(np.column_stack((np.tile(r, (2, 1)), np.r_[np.full(m, base), np.full(m, top)])))
        k = np.arange(m)
        k1 = (k+1) % m
        quads = np.column_stack((n+k, n+k1, n+m+k1, n+m+k))
        faces.append(np.vstack((quads[:, [0, 1, 2]], quads[:, [0, 2, 3]])))
        kinds.append(np.zeros(2*m, np.uint8))
        rgbs.append(np.tile(wall, (2*m, 1)))
        n += 2*m
        mine = roof_coords[roof_of == i]
        if len(mine):
            t = len(mine)
            verts.append(np.column_stack((mine.reshape(-1, 2), np.full(3*t, top))))
            idx = n+np.arange(3*t).reshape(-1, 3)
            ab, ac = mine[:, 1]-mine[:, 0], mine[:, 2]-mine[:, 0]
            cw = (ab[:, 0]*ac[:, 1]-ab[:, 1]*ac[:, 0]) < 0
            idx[cw] = idx[cw][:, ::-1]
            faces.append(idx)
            kinds.append(np.ones(t, np.uint8))
            rgbs.append(np.tile(roof, (t, 1)))
            n += 3*t
    if not faces:
        continue
    triangles = np.vstack(faces).astype(np.int32)
    np.savez_compressed(out / f"{field.icao}_buildings_r{row}_c{col}.npz", vertices=np.vstack(verts).astype(np.float32),
                        triangles=triangles, face_kind=np.concatenate(kinds), face_rgb=np.vstack(rgbs).astype(np.float16))
    total_tris += len(triangles)
    print(f"  tile r{row} c{col}: {len(items)} buildings, {len(triangles)} triangles", flush=True)
summary = {"buildings": len(footprints), "triangles": int(total_tris), "tiles": len(tiles),
           "height_from_osm_tags": int(heights_tagged), "source": "OpenStreetMap contributors (ODbL), unverified"}
(folder / f"{field.icao}_buildings.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
print(json.dumps(summary), flush=True)
