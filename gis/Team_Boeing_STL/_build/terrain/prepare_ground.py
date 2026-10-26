"""Prepare an airfield's ground for Blender: soft land-cover weights for one blended terrain material, plus roads,
parking and rail ballast as geometry draped on the terrain.

Run with QGIS Python after classify_landcover.py:  python-qgis prepare_ground.py <ICAO>
1. Roads, parking and rail. OSM highways (not driveways or parking aisles, which can't be seen from the air) are
   joined into continuous centre lines per road (same class, name, lanes and direction), simplified to 0.5 m and
   buffered with round joins and ends to their width: lanes x 3.5 m, at least airfield.ROAD_WIDTH. All roads are
   unioned into one surface, so bends are smooth and junctions have no overlapping lips. OSM parking areas and rail
   ballast (4 m) come next, each minus what came before and minus the runway/taxiway/apron pavement the scene
   already has. Every surface is cut by the terrain triangles (chopped into 200 m blocks first, so every test is
   small), so it lies exactly on the terrain, lifted 0.08 m: nothing clips and nothing floats.
   Each road vertex also gets lane coordinates from its nearest centre line, for the painted markings: lane_u
   (metres across, positive to the left of travel), lane_v (metres along), half_width, marked_half
   (half the width of its 3.5 m lanes, centred; the rest is shoulder), style (0 unmarked, 1 two-way with a
   centre line, 2 one-way) and junction (1 within 4 m of another road's surface, or on a triangle spanning two
   roads).
   Written as 2.5 km tiles <ICAO>_roads_r<row>_c<col>.npz: vertices, the terrain's smooth normals at them, those
   lane arrays, and one triangle array per kind (road, parking, rail).
2. Weights. The natural-ground class raster (roads, pavement and buildings already filled from their surroundings)
   is tidied so it reads as planned ground, not splotches: house-scale paved areas (driveways, unmapped roofs, road
   shadows) and paved strips lying along the modelled roads (shoulders, medians) take their surroundings' class;
   the paved lots left are split at the roads and made rectangles, or squared up on an 8 m grid, turned to each
   lot's own orientation and filled in; and small
   blocks enclosed by roads get one class. Natural edges are then warped at two scales (40 m and 150 m) and given a
   narrow core blur plus a wide 25 m tail, broad patches and small lumps, so the shader's height blend shows
   gradual, ragged transitions from far away. Water and pavement are blurred 2 m and kept sharp.
   One weight per class, written to _working/terrain/<ICAO>/ground/ as <ICAO>_ground_weights_a.png (RGBA = water,
   trees, grass, field) and _b.png (soil, asphalt, concrete, gravel), with <ICAO>_ground_weights.json giving their
   extent in Blender metres.
"""
import json
import sys
from pathlib import Path

import numpy as np
import shapely
from osgeo import gdal, ogr
from pyproj import Transformer
from scipy import ndimage
from shapely.geometry import LineString, Polygon
from shapely.ops import transform

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from airfield import LANDCOVER, ROAD_WIDTH, ROOT, parse_args  # noqa: E402
from terrain_mesh import TerrainMesh  # noqa: E402

gdal.UseExceptions()
ogr.UseExceptions()
TILES = 4
BLOCKS = (3200, 800, 200)   # chopping passes in metres; each a multiple of the 20 m terrain grid
LIFT = 0.08
KINDS = {1:"road", 2:"parking", 3:"rail"}
MINOR = {"driveway", "parking_aisle", "drive-through"}   # service roads too small to see from the air
LANE = 3.5                        # metres per lane
# Lanes when OSM doesn't say (whole road for two-way, one carriageway for one-way); classes left out are unmarked.
DEFAULT_LANES = {"motorway":2, "trunk":2, "primary":2, "secondary":2, "tertiary":2, "motorway_link":1, "trunk_link":1,
                 "primary_link":1, "secondary_link":1, "tertiary_link":1}
PAVED = (6, 7, 8)             # asphalt, concrete, gravel land cover
VERGE = 20.0                  # metres: paved land cover mostly this close to modelled roads is shoulder, not a lot
LOT_CELL = 8.0                # metres: grid that irregular paved lots are squared up on
LOT_MIN = 400.0               # m2: smaller paved pieces (once split at the roads) go back to their surroundings
RECTANGULAR = 0.65            # a lot filling this much of its rotated rectangle becomes the whole rectangle
ENCLOSED = 20000.0            # m2: blocks enclosed by roads smaller than this get one class
WARP = (4.0, 12.0)            # metres (spread) that natural edges wander at 40 m and 150 m scales
NATURAL_BLUR = ((5.0, 0.6), (25.0, 0.4))   # (sigma m, share): a narrow core and a wide tail
SHARP_BLUR = 2.0              # sigma m for water and pavement
PATCHES = 0.3                 # natural classes reach up to this much further or shorter in 120 m patches
LUMPS = 0.08                  # weight noise in 6 m lumps that breaks the fades up
args, field = parse_args(__doc__)
terrain = TerrainMesh(field)
meta = terrain.meta
origin = terrain.origin
out = field.work / "ground"
out.mkdir(exist_ok=True)
for old in list(out.glob("*.npz"))+list(out.glob("*.png"))+list(out.glob("*.json")):
    old.unlink()

# ---- 1. Roads, parking and rail as polygons in Blender metres
to_local = Transformer.from_crs(4326, 32615, always_xy=True)
def local(geom):
    return transform(lambda x, y, z=None: (np.asarray(x)-origin[0], np.asarray(y)-origin[1]), transform(to_local.transform, geom))


raw = json.loads((field.osm / f"{field.icao}_OSM_Landcover.overpass.json").read_text(encoding="utf-8"))
groups, rails, parking = {}, [], []
for element in raw["elements"]:
    tags = element.get("tags", {})
    coords = [(p["lon"], p["lat"]) for p in element.get("geometry", [])]
    if element["type"] != "way" or len(coords) < 2:
        continue
    highway = tags.get("highway")
    if highway in ROAD_WIDTH and tags.get("area") != "yes" and tags.get("service") not in MINOR:
        oneway = tags.get("oneway") in ("yes", "1", "-1") or highway in ("motorway", "motorway_link")
        line = local(LineString(coords[::-1] if tags.get("oneway") == "-1" else coords))
        lanes = tags.get("lanes", "")
        lanes = int(lanes) if lanes.isdigit() and 0 < int(lanes) < 12 else DEFAULT_LANES.get(highway, 0)
        width = max(ROAD_WIDTH[highway], lanes*LANE)
        style = 0 if highway not in DEFAULT_LANES else 2 if oneway else 1
        key = (highway, tags.get("name", ""), lanes, width, style)
        groups.setdefault(key, []).append(line)
    elif tags.get("railway") in ("rail", "light_rail"):
        rails.append(local(LineString(coords)).buffer(2.0, cap_style="flat"))
    elif tags.get("amenity") == "parking" and len(coords) >= 4 and coords[0] == coords[-1]:
        parking.append(shapely.make_valid(local(Polygon(coords))))
# One continuous centre line per road, so lane markings run unbroken from junction to junction.
road_lines, road_info = [], []
for (highway, name, lanes, width, style), lines in groups.items():
    merged = shapely.line_merge(shapely.union_all(lines)) if len(lines) > 1 else lines[0]
    for line in shapely.get_parts(merged):
        line = line.simplify(0.5)
        if line.length > 1:
            road_lines.append(line)
            road_info.append((width/2, lanes*LANE/2, style))
road_lines, road_info = np.array(road_lines), np.array(road_info, dtype=np.float64)
pavement = [geom for name in ("Runways", "Taxiways", "Ramps_Aprons")
            for _, geom in terrain.features(field.vectors / f"{field.icao}_{name}.gpkg", ROOT)]
taken = shapely.intersection(shapely.union_all(pavement).buffer(0), terrain.domain) if pavement else Polygon()
surfaces = {"road":shapely.union_all(shapely.buffer(road_lines, road_info[:,0], quad_segs=4)),
            "rail":shapely.union_all(rails), "parking":shapely.union_all(parking)}
polygons, codes = [], []
for code, kind in KINDS.items():   # roads first, then rail, then parking; nothing overlaps
    geom = shapely.intersection(surfaces[kind], terrain.domain).difference(taken)
    taken = shapely.union(taken, geom)
    parts = [p for p in shapely.get_parts(geom) if p.geom_type == "Polygon" and p.area > 0.5]
    polygons += parts
    codes += [code]*len(parts)
    print(f"  {kind}: {sum(p.area for p in parts)/1e4:.1f} ha", flush=True)
polygons, codes = np.array(polygons), np.array(codes)
print(f"  {len(road_lines)} road centre lines", flush=True)

# ---- 2. Land-cover weights
source = gdal.Open(str(ROOT / "_working/landcover" / f"{field.icao}_landcover_ground_2m.tif"))
classes = source.ReadAsArray()
gx0, res, _, gy1, _, _ = source.GetGeoTransform()
height, width = classes.shape
rng = np.random.default_rng(1)


def rasterize(geoms):
    """Mask of the 2 m land-cover cells whose centres fall in these Blender-metre geometries."""
    target = gdal.GetDriverByName("MEM").Create("", width, height, 1, gdal.GDT_Byte)
    target.SetGeoTransform((gx0-origin[0], res, 0, gy1-origin[1], 0, -res))
    memory = ogr.GetDriverByName("MEM").CreateDataSource("")
    layer = memory.CreateLayer("m", None, ogr.wkbUnknown)
    for geom in geoms:
        if not geom.is_empty:
            feature = ogr.Feature(layer.GetLayerDefn())
            feature.SetGeometry(ogr.CreateGeometryFromWkb(shapely.to_wkb(geom)))
            layer.CreateFeature(feature)
    gdal.RasterizeLayer(target, [1], layer, burn_values=[1])
    return target.ReadAsArray().astype(bool)


def fold(cells):
    """`classes` with these cells given the class of the nearest unpaved cell outside them."""
    rows, cols = ndimage.distance_transform_edt(cells | np.isin(classes, PAVED), return_distances=False, return_indices=True)
    return np.where(cells, classes[rows, cols], classes)


def noise(metres):
    """Smooth random field with blobs about `metres` across and unit spread, on the 2 m grid."""
    step = max(1, int(metres/res/4))
    coarse = ndimage.gaussian_filter(rng.standard_normal((height//step+2, width//step+2)).astype(np.float32),
                                     metres/res/step/2, mode="wrap")
    return ndimage.zoom(coarse/coarse.std(), step, order=1)[:height, :width]


# Roads and parking are modelled from OSM, so the paved classes left here are mostly driveways, unmapped house roofs
# and road shadows: house-sized, and joined into large networks. Only paved areas that stay solid at ~20 m across
# and cover 3000 m2 (unmapped lots, big flat roofs) are kept; the rest takes the class of the nearest unpaved cell.
paved = np.isin(classes, PAVED)
solid = ndimage.binary_opening(paved, structure=np.hypot(*np.mgrid[-5:6, -5:6]) <= 5)
labels, _ = ndimage.label(solid)
small = paved & ~((np.bincount(labels.ravel()) >= 3000/res**2)[labels] & solid)
classes = fold(small)
print(f"Folded {np.count_nonzero(small)*res**2/1e4:.0f} ha of small paved patches into their surroundings", flush=True)
# Paved land cover hugging the modelled roads, parking and airfield is their shoulders, medians and overspill:
# the grey halos along highways. Within VERGE of them, pavement stays only where it belongs to a lot with a solid
# core (1000 m2) further out; the rest becomes verge (its surroundings).
modelled = rasterize([surfaces["road"], surfaces["rail"], surfaces["parking"]]+pavement)
paved = np.isin(classes, PAVED)
core = paved & (ndimage.distance_transform_edt(~modelled)*res >= VERGE)
labels, _ = ndimage.label(core)
core &= (np.bincount(labels.ravel()) >= 1000/res**2)[labels]
halo = paved & (ndimage.distance_transform_edt(~core)*res > VERGE)
classes = fold(halo)
print(f"Folded {np.count_nonzero(halo)*res**2/1e4:.0f} ha of paved road shoulders and halos", flush=True)
# The paved patches left are lots, yards and flat roofs, split at the modelled roads so each lies in one block and
# takes that block's orientation (its minimum rotated rectangle). A lot that fills RECTANGULAR of its rectangle
# becomes the whole rectangle; any other is squared up on a LOT_CELL grid turned the same way, grid squares at least
# half paved being paved all over. Either way the lot is one class (its commonest) and the rest goes back to its
# surroundings; pieces under LOT_MIN go back entirely.
lots, count = ndimage.label(np.isin(classes, PAVED) & ~modelled)
squared, claimed, dropped = classes.copy(), np.zeros_like(modelled), np.zeros_like(modelled)
pad = int(LOT_CELL/res)
for k, box in enumerate(ndimage.find_objects(lots), start=1):
    window = tuple(slice(max(s.start-pad, 0), min(s.stop+pad, n)) for s, n in zip(box, classes.shape))
    rr, cc = np.mgrid[window]
    member = lots[window] == k
    if np.count_nonzero(member)*res**2 < LOT_MIN:
        dropped[window] |= member
        continue
    x, y = cc*res, -rr*res
    corners = shapely.get_coordinates(shapely.minimum_rotated_rectangle(shapely.multipoints(np.column_stack((x[member], y[member])))))
    angle = np.arctan2(*(corners[1]-corners[0])[::-1]) if len(corners) > 1 else 0.0
    u, v = x*np.cos(angle)+y*np.sin(angle), y*np.cos(angle)-x*np.sin(angle)
    u0, u1, v0, v1 = u[member].min(), u[member].max(), v[member].min(), v[member].max()
    if np.count_nonzero(member)*res**2 >= RECTANGULAR*(u1-u0+res)*(v1-v0+res):
        inside = (u >= u0) & (u <= u1) & (v >= v0) & (v <= v1)
    else:
        i, j = np.floor((u-u0)/LOT_CELL).astype(int), np.floor((v-v0)/LOT_CELL).astype(int)
        valid = (i >= 0) & (j >= 0)
        columns = j[valid].max()+1
        square = np.where(valid, i*columns+j, -1)+1   # 0 = before the lot's first row or column
        paved_share = np.bincount(square[member], minlength=square.max()+1)/np.maximum(np.bincount(square.ravel()), 1)
        inside = (paved_share >= 0.5)[square] & valid
    inside &= (classes[window] != 1) & ~modelled[window]
    squared[window][inside] = np.bincount(classes[window][member], minlength=9)[6:9].argmax()+6
    claimed[window] |= inside
    dropped[window] |= member & ~inside
classes = squared
classes = fold(dropped & ~claimed)
print(f"Squared up {count} paved lots on a {LOT_CELL:.0f} m grid", flush=True)
# Small blocks enclosed by roads (interchange loops, medians, town blocks) get one natural class, their commonest,
# or are paved all over if mostly paved already.
blocks, count = ndimage.label(~modelled)
edge = np.unique(np.concatenate((blocks[0], blocks[-1], blocks[:, 0], blocks[:, -1])))
mix = np.bincount((blocks*9+classes.astype(np.int64)).ravel(), minlength=(count+1)*9).reshape(-1, 9).astype(float)
enclosed = mix[:, 1:].sum(axis=1) < ENCLOSED/res**2
enclosed[edge] = enclosed[0] = False
natural = mix[:, 2:6].argmax(axis=1)+2
lot = (mix[:, 6:9].sum(axis=1) > 0.6*mix[:, 1:].sum(axis=1)) & enclosed
in_block = enclosed[blocks] & (classes != 1)
classes = np.where(in_block & np.isin(classes, (2, 3, 4, 5)), natural[blocks], classes)
classes = np.where(lot[blocks] & (classes != 1), mix[:, 6:9].argmax(axis=1)[blocks]+6, classes).astype(np.uint8)
print(f"Evened out {np.count_nonzero(enclosed)} small blocks between roads", flush=True)

# Natural ground (trees, grass, field, soil) is warped at two scales so its edges wander like real ones, then given
# a narrow core blur plus a wide tail, so neighbours reach well into each other and edges read as gradients from
# far away. Broad patches scale each class's reach and small lumps break the fades up; the shader adds the textures'
# grain and keeps only the classes near the top (height blending). Water and pavement keep sharp mapped edges.
NATURAL = (2, 3, 4, 5)
rows, cols = np.indices(classes.shape, dtype=np.float32)
rows += (noise(40)*WARP[0]+noise(150)*WARP[1])/res
cols += (noise(40)*WARP[0]+noise(150)*WARP[1])/res
moved = ndimage.map_coordinates(classes, (rows, cols), order=0, mode="nearest")
del rows, cols
classes = np.where(np.isin(classes, NATURAL) & np.isin(moved, NATURAL), moved, classes)
for name, bands in (("a", (1, 2, 3, 4)), ("b", (5, 6, 7, 8))):
    image = gdal.GetDriverByName("MEM").Create("", width, height, 4, gdal.GDT_Byte)
    for band, code in enumerate(bands, start=1):
        cover = (classes == code).astype(np.float32)
        if code in NATURAL:
            weight = sum(share*ndimage.gaussian_filter(cover, sigma/res, mode="nearest") for sigma, share in NATURAL_BLUR)
            weight = weight*np.clip(1+PATCHES*noise(120), 0.5, 1.5)+LUMPS*noise(6)
        else:
            weight = ndimage.gaussian_filter(cover, SHARP_BLUR/res, mode="nearest")
        image.GetRasterBand(band).WriteArray(np.round(np.clip(weight, 0, 1)*255).astype(np.uint8))
    gdal.GetDriverByName("PNG").CreateCopy(str(out / f"{field.icao}_ground_weights_{name}.png"), image)
extent = {"x0":gx0-origin[0], "y0":gy1-height*res-origin[1], "width":width*res, "height":height*res,
          "a":[LANDCOVER[c] for c in (1, 2, 3, 4)], "b":[LANDCOVER[c] for c in (5, 6, 7, 8)],
          "natural_blur_m":NATURAL_BLUR, "sharp_blur_m":SHARP_BLUR, "warp_m":WARP}
(out / f"{field.icao}_ground_weights.json").write_text(json.dumps(extent, indent=2), encoding="utf-8")
print(f"Wrote land-cover weights {width}x{height} at {res} m", flush=True)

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
z = a[:,None,2]+w[...,0]*(b[:,None,2]-a[:,None,2])+w[...,1]*(c[:,None,2]-a[:,None,2])+LIFT
cut_vertices = np.concatenate((xy, z[...,None]), axis=2)
weights = np.concatenate((1-w.sum(axis=2, keepdims=True), w), axis=2)
cut_normals = np.einsum("kvc,kcd->kvd", weights, normals[triangles[parent]])
cut_normals /= np.linalg.norm(cut_normals, axis=2, keepdims=True)
cut_area = np.abs(twice_area[~sliver]).sum()/2
assert abs(cut_area-shapely.area(polygons).sum())/shapely.area(polygons).sum() < 0.002, (cut_area, shapely.area(polygons).sum())


# ---- 4. Lane coordinates for the painted markings
road_tree = shapely.STRtree(road_lines)


def lane_attributes(xy):
    """Per point: lane_u, lane_v, half_width, marked_half, style, junction, from the nearest road centre line."""
    points = shapely.points(xy)
    which = np.zeros(len(xy), dtype=np.int64)
    found_in, found_line = road_tree.query_nearest(points, all_matches=False)
    which[found_in] = found_line
    lines = road_lines[which]
    along = shapely.line_locate_point(lines, points)
    length = shapely.length(lines)
    foot = shapely.get_coordinates(shapely.line_interpolate_point(lines, along))
    ahead = shapely.get_coordinates(shapely.line_interpolate_point(lines, np.minimum(along+0.5, length)))
    behind = shapely.get_coordinates(shapely.line_interpolate_point(lines, np.maximum(along-0.5, 0)))
    tangent = ahead-behind
    tangent /= np.maximum(np.linalg.norm(tangent, axis=1, keepdims=True), 1e-9)
    offset = xy-foot
    across = tangent[:,0]*offset[:,1]-tangent[:,1]*offset[:,0]
    # Inside another road's surface (plus 4 m): a junction, where markings would cross each other.
    junction = np.zeros(len(xy))
    pairs_in, pairs_line = road_tree.query(points, predicate="dwithin", distance=road_info[:,0].max()+4)
    other = pairs_line != which[pairs_in]
    pairs_in, pairs_line = pairs_in[other], pairs_line[other]
    close = shapely.distance(points[pairs_in], road_lines[pairs_line]) < road_info[pairs_line, 0]+4
    junction[pairs_in[close]] = 1
    info = road_info[which]
    return {"lane_u":across, "lane_v":along, "half_width":info[:,0], "marked_half":info[:,1], "style":info[:,2],
            "junction":junction, "which":which}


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
        lanes = lane_attributes(points[first][:, :2].astype(np.float64))
        # A triangle whose corners belong to different centre lines would blend two roads' lane positions.
        which = lanes.pop("which")
        mixed = faces[distinct & (kinds[sel] == 1)]
        mixed = mixed[(which[mixed[:,0]] != which[mixed[:,1]]) | (which[mixed[:,1]] != which[mixed[:,2]])]
        lanes["junction"][mixed.ravel()] = 1
        arrays.update({key:value.astype(np.float32) for key, value in lanes.items()})
        for code, kind in KINDS.items():
            arrays[kind] = faces[distinct & (kinds[sel] == code)].astype(np.int32)
        np.savez_compressed(out / f"{field.icao}_roads_r{row}_c{col}.npz", **arrays)
        total += int(np.count_nonzero(distinct))
print(f"Saved {total} road, parking and rail triangles -> {out}", flush=True)
