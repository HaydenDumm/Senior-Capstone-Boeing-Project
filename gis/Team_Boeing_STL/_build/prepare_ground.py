"""Prepare an airfield's ground for Blender: soft land-cover weights for one blended terrain material, plus roads,
parking and rail ballast as geometry draped on the terrain.

Run with QGIS Python after classify_landcover.py:  python-qgis prepare_ground.py <ICAO>
1. Weights. The natural-ground class raster (roads, pavement and buildings already filled from their surroundings),
   with house-scale paved areas (driveways, unmapped roofs, road shadows) also filled, becomes one weight per class:
   one-hot at 2 m, Gaussian-blurred (sigma 2 m) so classes fade into each other.
   Written to _working/terrain/<ICAO>/ground/ as <ICAO>_ground_weights_a.png (RGBA = water, trees, grass, field) and
   _b.png (soil, asphalt, concrete, gravel), with <ICAO>_ground_weights.json giving their extent in Blender metres.
2. Roads. OSM highways at their typical width (airfield.ROAD_WIDTH; not driveways or parking aisles, which can't be
   seen from the air) and 4 m of rail ballast become ribbons along their centre lines, simplified to 1 m: a vertex
   pair every 20 m at terrain height, lifted 0.2 m so the straight spans stay above the ground, mitred at bends, two
   triangles per step, and none where they cross runway/taxiway/apron pavement the scene already has. OSM parking
   areas are cut by the terrain triangles instead (chopped into 200 m blocks first, so every test is small), so they
   lie exactly on the terrain, lifted 0.08 m. Written as 2.5 km tiles <ICAO>_roads_r<row>_c<col>.npz: vertices, the
   terrain's smooth normals at them, and one triangle array per kind (road, parking, rail).
"""
import json
import sys
from pathlib import Path

import numpy as np
import shapely
from osgeo import gdal
from pyproj import Transformer
from scipy import ndimage
from shapely.geometry import LineString, Polygon
from shapely.ops import transform

sys.path.insert(0, str(Path(__file__).resolve().parent))
from airfield import LANDCOVER, ROAD_WIDTH, ROOT, parse_args  # noqa: E402
from terrain_mesh import TerrainMesh  # noqa: E402

gdal.UseExceptions()
TILES = 4
BLOCKS = (3200, 800, 200)   # chopping passes in metres; each a multiple of the 20 m terrain grid
LIFT = {1:0.20, 2:0.08, 3:0.18}   # ribbons span 20 m between terrain samples; roads ride over parking
KINDS = {1:"road", 2:"parking", 3:"rail"}
STEP = 20.0                       # ribbon vertex spacing in metres (the terrain grid)
MINOR = {"driveway", "parking_aisle", "drive-through"}   # service roads too small to see from the air
SIGMA = 1.0                 # weight blur in 2 m cells (2 m)
args, field = parse_args(__doc__)
terrain = TerrainMesh(field)
meta = terrain.meta
origin = terrain.origin
out = field.work / "ground"
out.mkdir(exist_ok=True)
for old in list(out.glob("*.npz"))+list(out.glob("*.png"))+list(out.glob("*.json")):
    old.unlink()

# ---- 1. Land-cover weights
source = gdal.Open(str(ROOT / "_working/landcover" / f"{field.icao}_landcover_ground_2m.tif"))
classes = source.ReadAsArray()
x0, res, _, y1, _, _ = source.GetGeoTransform()
# Roads and parking are modelled from OSM, so the paved classes left here are mostly driveways, unmapped house roofs
# and road shadows: house-sized, and joined into large networks. Only paved areas that stay solid at ~20 m across
# and cover 3000 m2 (unmapped lots, big flat roofs) are kept; the rest takes the class of the nearest unpaved cell.
paved = np.isin(classes, (6, 7))
solid = ndimage.binary_opening(paved, structure=np.hypot(*np.mgrid[-5:6, -5:6]) <= 5)
labels, _ = ndimage.label(solid)
small = paved & ~((np.bincount(labels.ravel()) >= 3000/res**2)[labels] & solid)
_, (rows, cols) = ndimage.distance_transform_edt(small, return_indices=True)
classes = classes[rows, cols]
print(f"Folded {np.count_nonzero(small)*res**2/1e4:.0f} ha of small paved patches into their surroundings", flush=True)
height, width = classes.shape
for name, codes in (("a", (1, 2, 3, 4)), ("b", (5, 6, 7, 8))):
    image = gdal.GetDriverByName("MEM").Create("", width, height, 4, gdal.GDT_Byte)
    for band, code in enumerate(codes, start=1):
        weight = ndimage.gaussian_filter((classes == code).astype(np.float32), SIGMA, mode="nearest")
        image.GetRasterBand(band).WriteArray(np.round(weight*255).astype(np.uint8))
    gdal.GetDriverByName("PNG").CreateCopy(str(out / f"{field.icao}_ground_weights_{name}.png"), image)
extent = {"x0":x0-origin[0], "y0":y1-height*res-origin[1], "width":width*res, "height":height*res,
          "a":[LANDCOVER[c] for c in (1, 2, 3, 4)], "b":[LANDCOVER[c] for c in (5, 6, 7, 8)], "blur_sigma_m":SIGMA*res}
(out / f"{field.icao}_ground_weights.json").write_text(json.dumps(extent, indent=2), encoding="utf-8")
print(f"Wrote land-cover weights {width}x{height} at {res} m", flush=True)

# ---- 2. Roads, parking and rail as polygons in Blender metres
to_local = Transformer.from_crs(4326, 32615, always_xy=True)
def local(geom):
    return transform(lambda x, y, z=None: (np.asarray(x)-origin[0], np.asarray(y)-origin[1]), transform(to_local.transform, geom))


raw = json.loads((field.osm / f"{field.icao}_OSM_Landcover.overpass.json").read_text(encoding="utf-8"))
lines, parking = [], []   # lines: (code, LineString, width)
for element in raw["elements"]:
    tags = element.get("tags", {})
    coords = [(p["lon"], p["lat"]) for p in element.get("geometry", [])]
    if element["type"] != "way" or len(coords) < 2:
        continue
    if tags.get("highway") in ROAD_WIDTH and tags.get("area") != "yes" and tags.get("service") not in MINOR:
        lines.append((1, local(LineString(coords)).simplify(1.0), ROAD_WIDTH[tags["highway"]]))
    elif tags.get("railway") in ("rail", "light_rail"):
        lines.append((3, local(LineString(coords)).simplify(1.0), 4.0))
    elif tags.get("amenity") == "parking" and len(coords) >= 4 and coords[0] == coords[-1]:
        parking.append(shapely.make_valid(local(Polygon(coords))))
pavement = [geom for name in ("Runways", "Taxiways", "Ramps_Aprons")
            for _, geom in terrain.features(field.vectors / f"{field.icao}_{name}.gpkg", ROOT)]
airfield = shapely.intersection(shapely.union_all(pavement).buffer(0), terrain.domain) if pavement else Polygon()
shapely.prepare(airfield)
geom = shapely.intersection(shapely.union_all(parking), terrain.domain).difference(airfield)
polygons = np.array([p for p in shapely.get_parts(geom) if p.geom_type == "Polygon" and p.area > 0.5])
codes = np.full(len(polygons), 2)
print(f"  parking: {shapely.area(polygons).sum()/1e4:.1f} ha", flush=True)

# ---- 3. Cut them by the terrain triangles
with np.load(field.working("mesh_triangles.npz")) as data:
    vertices = data["vertices"].astype(np.float64)
    triangles = data["triangles"]
corners = vertices[triangles]                       # (T, 3, 3)
face_normals = np.cross(corners[:,1]-corners[:,0], corners[:,2]-corners[:,0])
normals = np.zeros_like(vertices)
for k in range(3):
    np.add.at(normals, triangles[:,k], face_normals)
normals /= np.linalg.norm(normals, axis=1, keepdims=True)

# Chop on a grid anchored at the terrain corner, coarse to fine, keeping polygon parts only.
corner = vertices[:,:2].min(axis=0)
for size in BLOCKS:
    bounds = shapely.bounds(polygons)
    lo = np.floor((bounds[:,:2]-corner)/size).astype(int)
    span = np.floor((bounds[:,2:]-corner)/size).astype(int)-lo+1
    count = span.prod(axis=1)
    owner = np.repeat(np.arange(len(polygons)), count)
    step = np.arange(count.sum())-np.repeat(np.cumsum(count)-count, count)
    ix, iy = lo[owner,0]+step % span[owner,0], lo[owner,1]+step//span[owner,0]
    pieces = shapely.intersection(polygons[owner], shapely.box(*(corner+np.column_stack((ix, iy))*size).T,
                                                                *(corner+np.column_stack((ix+1, iy+1))*size).T))
    parts, part_of = shapely.get_parts(pieces, return_index=True)
    keep = (shapely.get_type_id(parts) == 3) & (shapely.area(parts) > 1e-6)
    polygons, codes, block = parts[keep], codes[owner][part_of][keep], (ix*10000+iy)[part_of][keep]

tri_geoms = shapely.polygons(corners[:, :, :2])
tri_block = np.floor((corners[:,:,:2].mean(axis=1)-corner)/BLOCKS[-1]).astype(int)@[10000, 1]
pairs_tri, pairs_piece = shapely.STRtree(polygons).query(tri_geoms, predicate="intersects")
same = tri_block[pairs_tri] == block[pairs_piece]
pairs_tri, pairs_piece = pairs_tri[same], pairs_piece[same]
parts, part_of = shapely.get_parts(shapely.intersection(tri_geoms[pairs_tri], polygons[pairs_piece]), return_index=True)
keep = (shapely.get_type_id(parts) == 3) & (shapely.area(parts) > 1e-6)
parts, part_of = parts[keep], part_of[keep]
fragments, fragment_of = shapely.get_parts(shapely.constrained_delaunay_triangles(parts), return_index=True)
rings = shapely.get_coordinates(fragments)
assert len(rings) == 4*len(fragments)
xy = rings.reshape(-1, 4, 2)[:, :3]
parent = pairs_tri[part_of[fragment_of]]
kinds = codes[pairs_piece[part_of[fragment_of]]].astype(np.int32)
ab, ac = xy[:,1]-xy[:,0], xy[:,2]-xy[:,0]
twice_area = ab[:,0]*ac[:,1]-ab[:,1]*ac[:,0]
xy[twice_area < 0] = xy[twice_area < 0][:, ::-1]
sliver = np.abs(twice_area) < 2e-4                  # under 1 cm2: rounding dust from the cuts
xy, parent, kinds = xy[~sliver], parent[~sliver], kinds[~sliver]
# Heights and normals from each piece's parent triangle, by barycentric weights.
a, b, c = (corners[parent, k] for k in range(3))
inverse = np.linalg.inv(np.stack((b[:,:2]-a[:,:2], c[:,:2]-a[:,:2]), axis=2))
w = np.einsum("kij,kvj->kvi", inverse, xy-a[:,None,:2])
z = a[:,None,2]+w[...,0]*(b[:,None,2]-a[:,None,2])+w[...,1]*(c[:,None,2]-a[:,None,2])+LIFT[2]
cut_vertices = np.concatenate((xy, z[...,None]), axis=2)
weights = np.concatenate((1-w.sum(axis=2, keepdims=True), w), axis=2)
cut_normals = np.einsum("kvc,kcd->kvd", weights, normals[triangles[parent]])
cut_normals /= np.linalg.norm(cut_normals, axis=2, keepdims=True)
cut_area = np.abs(twice_area[~sliver]).sum()/2
assert abs(cut_area-shapely.area(polygons).sum())/shapely.area(polygons).sum() < 0.002, (cut_area, shapely.area(polygons).sum())


# ---- 4. Roads and rail as ribbons
def terrain_normals(xy):
    """Smooth terrain normals from the height gradient over +-10 m (about the 20 m mesh's own smoothing)."""
    lo, hi = np.asarray(terrain.domain.bounds[:2]), np.asarray(terrain.domain.bounds[2:])
    def height(dx, dy):
        q = np.clip(xy+(dx, dy), lo, hi)
        return terrain.elevation(q[:,0], q[:,1])
    gx, gy = (height(10, 0)-height(-10, 0))/20, (height(0, 10)-height(0, -10))/20
    n = np.column_stack((-gx, -gy, np.ones(len(xy))))
    return n/np.linalg.norm(n, axis=1, keepdims=True)


def ribbon(line, width, lift):
    """Triangles (K, 3, 3) of a strip `width` wide along `line`, a vertex pair every STEP metres on the terrain."""
    xy = np.asarray(line.coords)[:, :2]
    points = [xy[0]]
    for start, end in zip(xy[:-1], xy[1:]):
        n = max(1, int(np.ceil(np.linalg.norm(end-start)/STEP)))
        points.extend(start+(end-start)*t for t in np.arange(1, n+1)/n)
    points = np.asarray(points)
    points = points[np.r_[True, np.linalg.norm(np.diff(points, axis=0), axis=1) > 1e-3]]
    if len(points) < 2:
        return np.zeros((0, 3, 3))
    along = np.diff(points, axis=0)
    along /= np.linalg.norm(along, axis=1, keepdims=True)
    side = np.column_stack((-along[:,1], along[:,0]))                 # to the left of travel
    before, after = np.vstack((side[:1], side)), np.vstack((side, side[-1:]))
    joint = before+after
    length = np.linalg.norm(joint, axis=1, keepdims=True)
    joint = np.where(length > 1e-6, joint/np.maximum(length, 1e-6), before)   # hairpins fall back to one side
    miter = 1/np.maximum((joint*before).sum(axis=1), 0.5)                    # keep the width at bends, capped at 2x
    offset = joint*(miter*width/2)[:, None]
    left, right = points+offset, points-offset
    middle = (points[:-1]+points[1:])/2
    keep = ~shapely.contains_xy(airfield, middle[:,0], middle[:,1])        # the runways and aprons are already there
    i = np.flatnonzero(keep)
    quads = np.stack((left[i], right[i], right[i+1], left[i+1]), axis=1)    # counter-clockwise from above
    tris = np.concatenate((quads[:, [0, 1, 2]], quads[:, [0, 2, 3]]))
    z = terrain.elevation(tris[...,0].ravel(), tris[...,1].ravel()).reshape(tris.shape[:2])+lift
    return np.concatenate((tris, z[...,None]), axis=2)


inner = terrain.domain.buffer(-12)   # room for the widest half-road plus the normals' 10 m gradient
strips, strip_kinds = [], []
for code, line, width in lines:
    for part in shapely.get_parts(shapely.intersection(line, inner)):
        if part.geom_type == "LineString" and part.length > 0.5:
            tris = ribbon(part, width, LIFT[code])
            strips.append(tris)
            strip_kinds.append(np.full(len(tris), code))
strips = np.concatenate(strips) if strips else np.zeros((0, 3, 3))
strip_normals = terrain_normals(strips.reshape(-1, 3)[:, :2]).reshape(strips.shape)
print(f"  roads and rail: {len(lines)} lines, {len(strips)} ribbon triangles", flush=True)
cut_vertices = np.concatenate((cut_vertices, strips))
cut_normals = np.concatenate((cut_normals, strip_normals))
kinds = np.concatenate([kinds]+strip_kinds).astype(np.int32)

x0, y1 = vertices[:,0].min(), vertices[:,1].max()
size = (vertices[:,0].max()-x0)/TILES+1e-6
centres = cut_vertices.mean(axis=1)
rows = np.clip(((y1-centres[:,1])//size).astype(int), 0, TILES-1)
cols = np.clip(((centres[:,0]-x0)//size).astype(int), 0, TILES-1)
total = 0
for row in range(TILES):
    for col in range(TILES):
        sel = np.flatnonzero((rows == row) & (cols == col))
        if not len(sel):
            continue
        points = cut_vertices[sel].reshape(-1, 3)
        point_normals = cut_normals[sel].reshape(-1, 3)
        # Pieces share corners: merge points within a millimetre.
        _, first, merged = np.unique(np.round(points*1000).astype(np.int64), axis=0, return_index=True, return_inverse=True)
        faces = merged.reshape(-1)[np.arange(len(points)).reshape(-1, 3)]
        distinct = (faces[:,0] != faces[:,1]) & (faces[:,1] != faces[:,2]) & (faces[:,0] != faces[:,2])
        arrays = {"vertices":points[first].astype(np.float32), "normals":point_normals[first].astype(np.float32)}
        for code, kind in KINDS.items():
            arrays[kind] = faces[distinct & (kinds[sel] == code)].astype(np.int32)
        np.savez_compressed(out / f"{field.icao}_roads_r{row}_c{col}.npz", **arrays)
        total += int(np.count_nonzero(distinct))
print(f"Saved {total} road, parking and rail triangles -> {out}", flush=True)
