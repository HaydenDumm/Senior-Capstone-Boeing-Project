"""Resolve and measure the footprints of an airfield's hero buildings (hero_buildings.json) for the hero builder.

Run with QGIS Python after prepare_terrain.py:  python-qgis prepare_hero_footprints.py <ICAO>
Each building in a hero spec gets its footprint from, in order:
  1. its record in _working/terrain/<ICAO>/<ICAO>_scene_additions.json (osm_id);
  2. the OSM aeroway or surrounding building layers in _working/OSM/<ICAO>/ (osm_id), for scenes built before those
     records existed (KSTL's terminals);
  3. a footprint traced by hand from current imagery ("footprint": [[x, y], ...]) for buildings newer than the lidar;
  4. a lidar trace ("trace": [x, y] in scene metres) for buildings OpenStreetMap doesn't have: the connected area more
     than 3 m (or "trace_above") above the terrain around that point, as its minimum rotated rectangle.
  Buildings without an OSM id use osm_id "trace/<name>".
Then, from the terrain mesh, the ground: the floor is the median ground along the door (or entrance) side when the
spec gives one, so doors meet the apron in front of them, else the median ground under the footprint; base is the
lowest ground less 0.3 m, below the floor, so walls reach into the ground everywhere (nothing floats); ground_grid is
the terrain from 30 m around the footprint every 2 m (aprons and posts reach out that far), for the builder. From the 2017 lidar (last returns,
1 m), heights above the floor: 50th/95th percentiles and median profiles along and across its minimum rectangle.
Optional per spec or building:
  "box_above": h  the main volume is the largest lidar area more than h m (h < 1: that fraction of the roof's 95th
                  percentile) above the ground (its minimum rectangle,
                  with its own heights and profiles); the rest of the footprint is "annex" polygons with their median
                  height (attached offices, lean-tos).
  "levels": n     the roof split into up to n height levels (lidar heights smoothed over 3 m and clustered), each a
                  polygon with its height: for buildings modelled as stepped flat roofs.
  "peaks_above": h each separate lidar area more than h m above the floor (vault crowns), with its rectangle and top.
  "levels_clear": d with peaks: the levels leave out the largest peak's rectangle grown by d m (the vaulted hall that
                  the builder models itself), so lower masses never cut through it.
Every building also gets roof_rgb, the median NAIP 2022 colour (sRGB 0-1) of its roof (of the main volume if any).
Writes _working/terrain/<ICAO>/<ICAO>_hero_footprints.json keyed by osm_id.
"""
import json
import sys
from pathlib import Path

import numpy as np
import shapely
from osgeo import gdal, ogr
from scipy import ndimage

sys.path.insert(0, str(Path(__file__).resolve().parent))
from airfield import ROOT, parse_args  # noqa: E402
from terrain_mesh import TerrainMesh  # noqa: E402

gdal.UseExceptions()
args, field = parse_args(__doc__)
terrain = TerrainMesh(field)
SPECS = json.loads((Path(__file__).resolve().parent / "hero_buildings.json").read_text(encoding="utf-8"))[field.icao]
records = {b["osm_id"]:b for b in json.loads(field.working("scene_additions.json").read_text(encoding="utf-8"))["buildings"]}
ox, oy = terrain.origin
oz = terrain.meta["origin_elevation"]
DSM = ROOT / "_working/lidar" / f"{field.icao}_DSM_1m.tif"
NAIP = sorted((ROOT / "St_Louis_Imagery/Data/Imagery").glob(f"{field.icao}_NAIP_*_1m.tif"))[-1]


def roof_colour(poly):
    """Median NAIP colour inside `poly` (shrunk 2 m), sRGB 0-1."""
    x0, y0, x1, y1 = poly.bounds
    ds = gdal.Warp("", str(NAIP), format="MEM", outputBounds=(ox+x0, oy+y0, ox+x1, oy+y1), xRes=1.0, yRes=1.0)
    rgb = ds.ReadAsArray()[:3].astype(float)/255
    rows, cols = np.mgrid[0:rgb.shape[1], 0:rgb.shape[2]]
    inside = shapely.contains_xy(poly.buffer(-2.0), x0+cols+0.5, y1-rows-0.5)
    return np.round(np.median(rgb[:, inside], axis=1), 3).tolist() if inside.sum() > 4 else [0.8, 0.8, 0.78]


def osm_layer_footprint(osm_id):
    for name in ("OSM_Aero_Buildings", "OSM_Surrounding_Buildings"):
        for record, geom in terrain.features(field.osm / f"{field.icao}_{name}.gpkg", ROOT):
            if record["attributes"].get("osm_id") == osm_id:
                return shapely.unary_union(geom) if geom.geom_type != "Polygon" else geom
    return None


def surface(bounds, res=0.5):
    """Lidar surface (scene z) over `bounds` (scene metres) and its grid origin."""
    x0, y0, x1, y1 = bounds
    ds = gdal.Warp("", str(DSM), format="MEM", outputBounds=(ox+x0, oy+y0, ox+x1, oy+y1), xRes=res, yRes=res,
                   resampleAlg="max")
    z = ds.ReadAsArray().astype(float)-oz
    z[(z < -500) | (z > 1000)] = np.nan
    return z, x0, y1, res


def trace(point, above=3.0):
    """The lidar blob more than `above` m over the terrain around `point`, as its minimum rotated rectangle."""
    x, y = point
    z, x0, y1, res = surface((x-250, y-250, x+250, y+250))
    rows, cols = np.mgrid[0:z.shape[0], 0:z.shape[1]]
    ground = terrain.elevation(np.clip(x0+(cols+0.5)*res, *terrain.domain.bounds[::2]),
                               np.clip(y1-(rows+0.5)*res, *terrain.domain.bounds[1::2]))
    mask = ndimage.binary_opening(np.nan_to_num(z-ground) > above, iterations=2)
    labels, _ = ndimage.label(mask)
    label = labels[int((y1-y)/res), int((x-x0)/res)]
    assert label, f"No building above 3 m at {point}"
    r, c = np.nonzero(labels == label)
    return shapely.MultiPoint(np.column_stack((x0+(c+0.5)*res, y1-(r+0.5)*res))).minimum_rotated_rectangle


def min_rectangle(poly):
    c = np.asarray(poly.minimum_rotated_rectangle.exterior.coords)[:4]
    a, b = c[1]-c[0], c[2]-c[1]
    if np.linalg.norm(b) > np.linalg.norm(a):
        a, b = b, a
    return c.mean(axis=0), a/np.linalg.norm(a), float(np.linalg.norm(a)), float(np.linalg.norm(b))


COMPASS = {name:i*22.5 for i, name in enumerate(
    ("N", "NNE", "NE", "ENE", "E", "ESE", "SE", "SSE", "S", "SSW", "SW", "WSW", "W", "WNW", "NW", "NNW"))}


def rectangle(centre, axis, length, width):
    normal = np.array([-axis[1], axis[0]])
    return shapely.Polygon([centre+su*axis*length/2+sv*normal*width/2 for su, sv in ((-1, -1), (1, -1), (1, 1), (-1, 1))])


def measure(heights, u, v, length, width):
    def profile(coord, extent):
        edges = np.linspace(-extent/2, extent/2, 13)
        return [round(float(np.median(heights[(coord >= a) & (coord < b)])), 2) if np.any((coord >= a) & (coord < b))
                else None for a, b in zip(edges[:-1], edges[1:])]
    return {"lidar_p50":round(float(np.percentile(heights, 50)), 2), "lidar_p95":round(float(np.percentile(heights, 95)), 2),
            "profile_along":profile(u, length), "profile_across":profile(v, width)}


def polygons(mask, x0, y1, res, min_area):
    """Polygons of a boolean raster (scene metres), simplified to 1 m, dropping parts under `min_area`."""
    mem = gdal.GetDriverByName("MEM").Create("", mask.shape[1], mask.shape[0], 1, gdal.GDT_Byte)
    mem.SetGeoTransform((x0, res, 0, y1, 0, -res))
    mem.GetRasterBand(1).WriteArray(mask.astype(np.uint8))
    store = ogr.GetDriverByName("Memory").CreateDataSource("")   # keep a reference: the layer dies with it
    layer = store.CreateLayer("p", None, ogr.wkbPolygon)
    layer.CreateField(ogr.FieldDefn("v", ogr.OFTInteger))
    gdal.Polygonize(mem.GetRasterBand(1), mem.GetRasterBand(1), layer, 0)
    parts = [shapely.from_wkb(bytes(f.GetGeometryRef().ExportToWkb())).simplify(1.0) for f in layer]
    return [part for part in parts if part.area >= min_area]


out = {}
for spec in SPECS:
    for entry in spec["buildings"]:
        merged = {**spec, **entry}
        osm_id = entry["osm_id"]
        if osm_id in records:
            record = records[osm_id]
            xy = np.asarray(record["vertices"])[:len(record["vertices"])//2, :2]+np.asarray(record["location"][:2])
            poly, source = shapely.Polygon(xy), "scene_additions.json"
        elif "footprint" in entry:   # traced by hand from current imagery (built after the 2017 lidar)
            poly, source = shapely.Polygon(entry["footprint"]), "traced from imagery"
        elif "trace" in entry:
            poly, source = trace(entry["trace"], entry.get("trace_above", 3.0)), f"lidar trace from {entry['trace']}"
        else:
            poly, source = osm_layer_footprint(osm_id), "OSM layer"
            assert poly is not None, f"{osm_id} not found"
        poly = shapely.make_valid(poly)
        if poly.geom_type != "Polygon":
            poly = max(shapely.get_parts(poly), key=lambda p: p.area)
        x0, y0, x1, y1 = poly.bounds
        # Lidar surface over the footprint, and the terrain under it.
        z, sx0, sy1, res = surface((x0-2, y0-2, x1+2, y1+2))
        rows, cols = np.mgrid[0:z.shape[0], 0:z.shape[1]]
        px, py = sx0+(cols+0.5)*res, sy1-(rows+0.5)*res
        lo, hi = np.asarray(terrain.domain.bounds[:2]), np.asarray(terrain.domain.bounds[2:])
        under = terrain.elevation(np.clip(px, lo[0], hi[0]).ravel(), np.clip(py, lo[1], hi[1]).ravel()).reshape(px.shape)
        roof = shapely.contains_xy(poly.buffer(-1.0), px, py) & np.isfinite(z)
        ground_median = float(np.median(under[shapely.contains_xy(poly, px, py)]))
        # Main volume: the largest lidar area well above the ground, as a rectangle.
        box = None
        if merged.get("box_above"):
            above = merged["box_above"]
            if above < 1:   # a fraction of the building's own height (lean-tos on hangars of different sizes)
                above *= float(np.percentile((z-under)[roof], 95))
            tall = ndimage.binary_opening(roof & (z-under > above), iterations=2)
            labels, n = ndimage.label(tall)
            if n:   # nothing that tall (a lower building in a group): the whole footprint is the volume
                biggest = np.argmax(np.bincount(labels.ravel())[1:])+1
                r, c = np.nonzero(labels == biggest)
                box = shapely.MultiPoint(np.column_stack((px[r, c], py[r, c]))).minimum_rotated_rectangle
        centre, axis, length, width = min_rectangle(box or poly)
        normal = np.array([-axis[1], axis[0]])
        # Floor: the ground along the door side, else the median ground.
        lead = merged.get("door_faces") or merged.get("entrance_faces")
        floor = ground_median
        if lead:
            angle = np.radians(COMPASS[lead])
            facing = np.array([np.sin(angle), np.cos(angle)])
            rect = np.asarray(rectangle(centre, axis, length, width).exterior.coords)[:4]
            mids = [(rect[i]+rect[(i+1) % 4])/2 for i in range(4)]
            k = int(np.argmax([(m-centre)@facing for m in mids]))
            a, b = rect[k], rect[(k+1) % 4]
            edge = a+(b-a)*np.linspace(0.05, 0.95, 20)[:, None]+facing*1.5
            floor = float(np.median(terrain.elevation(edge[:, 0], edge[:, 1])))
        outline = np.asarray(poly.exterior.segmentize(2.0).coords)
        ground = np.concatenate((terrain.elevation(outline[:, 0], outline[:, 1]), under[shapely.contains_xy(poly, px, py)]))
        heights = z[roof]-floor
        uv = np.column_stack((px[roof], py[roof]))-centre
        result = {"source":source, "footprint":np.round(np.asarray(poly.exterior.coords)[:-1], 3).tolist(),
                  "area_m2":round(poly.area, 1), "floor":round(floor, 3), "base":round(float(ground.min())-floor-0.3, 3),
                  "ground_range":round(float(np.ptp(ground)), 2), "centre":np.round(centre, 3).tolist(),
                  "axis":np.round(axis, 5).tolist(), "length":round(length, 2), "width":round(width, 2),
                  "box":box is not None, **measure(heights, uv@axis, uv@normal, length, width)}
        if box is not None:
            # Opening by 1.5 m drops the thin rims left where the volume nearly fills the footprint.
            rest = poly.difference(box.buffer(0.3, join_style="mitre")).buffer(-1.5, join_style="mitre").buffer(1.5, join_style="mitre")
            annex = []
            for part in shapely.get_parts(rest):
                if part.geom_type == "Polygon" and part.area > 30 and not part.interiors:
                    inside = shapely.contains_xy(part.buffer(-0.7), px, py) & np.isfinite(z)
                    if inside.sum() > 10:
                        annex.append({"footprint":np.round(np.asarray(part.exterior.coords)[:-1], 3).tolist(),
                                      "height":round(float(np.median(z[inside]-floor)), 2)})
            result["annex"] = annex
        result["roof_rgb"] = roof_colour(box or poly)
        if merged.get("peaks_above"):
            labels, n = ndimage.label(ndimage.binary_opening(roof & (z-floor > merged["peaks_above"]), iterations=2))
            peaks = []
            for k in range(1, n+1):
                r, c = np.nonzero(labels == k)
                if len(r)*res*res < 50:
                    continue
                pc, pa, pl, pw = min_rectangle(shapely.MultiPoint(np.column_stack((px[r, c], py[r, c]))))
                peaks.append({"centre":np.round(pc, 3).tolist(), "axis":np.round(pa, 5).tolist(), "length":round(pl, 2),
                              "width":round(pw, 2), "top":round(float(np.percentile(z[r, c]-floor, 95)), 2)})
            result["peaks"] = peaks
        if merged.get("levels"):
            smooth = ndimage.median_filter(np.where(np.isfinite(z), z, floor), size=7)-floor
            inside = shapely.contains_xy(poly, px, py)
            if merged.get("levels_clear") and result.get("peaks"):
                band = max(result["peaks"], key=lambda q: q["length"])
                hall = rectangle(np.asarray(band["centre"]), np.asarray(band["axis"]), band["length"]+2*merged["levels_clear"],
                                 band["width"]+2*merged["levels_clear"])
                inside &= ~shapely.contains_xy(hall, px, py)
            values = smooth[inside & roof]
            centres = np.percentile(values, np.linspace(10, 90, merged["levels"]))
            for _ in range(20):
                assign = np.argmin(np.abs(values[:, None]-centres[None]), axis=1)
                centres = np.array([values[assign == k].mean() if np.any(assign == k) else centres[k]
                                    for k in range(len(centres))])
            nearest = np.argmin(np.abs(smooth[..., None]-centres[None, None]), axis=2)
            levels = []
            for k, height in enumerate(centres):
                for part in polygons((nearest == k) & inside, sx0, sy1, res, 60.0):
                    part = part.intersection(poly)
                    if merged.get("levels_clear") and result.get("peaks"):
                        part = part.difference(hall)
                    for piece in shapely.get_parts(part):
                        if piece.geom_type == "Polygon" and piece.area >= 60:
                            levels.append({"footprint":np.round(np.asarray(piece.exterior.coords)[:-1], 3).tolist(),
                                           "height":round(float(height), 2)})
            result["levels"] = levels
        # Terrain around the building every 2 m (scene z), for the builder and the quality check.
        gx = np.arange(x0-30, x1+30.01, 2.0)
        gy = np.arange(y0-30, y1+30.01, 2.0)
        mx, my = np.meshgrid(gx, gy)
        grid = terrain.elevation(np.clip(mx, lo[0], hi[0]).ravel(), np.clip(my, lo[1], hi[1]).ravel()).reshape(mx.shape)
        result["ground_grid"] = {"x0":round(float(gx[0]), 3), "y0":round(float(gy[0]), 3), "step":2.0,
                                 "z":np.round(grid, 3).tolist()}
        out[osm_id] = result
        r = result
        print(f"{spec['slug']:22s} {osm_id:22s} {r['length']:6.1f} x {r['width']:5.1f} m  floor {r['floor']:6.2f} base {r['base']:5.2f}"
              f"  p50 {r['lidar_p50']:5.1f} p95 {r['lidar_p95']:5.1f}  [{source}]", flush=True)
        print("    along ", r["profile_along"], "\n    across", r["profile_across"], flush=True)
        for a in r.get("annex", []):
            print(f"    annex {shapely.Polygon(a['footprint']).area:7.0f} m2 at {a['height']} m", flush=True)
        for peak in r.get("peaks", []):
            print(f"    peak at {peak['centre']} {peak['length']} x {peak['width']} top {peak['top']}", flush=True)
        if r.get("levels"):
            print("    levels", [(round(shapely.Polygon(l["footprint"]).area), l["height"]) for l in r["levels"]], flush=True)
field.working("hero_footprints.json").write_text(json.dumps(out, indent=1), encoding="utf-8")
print(f"Saved {len(out)} footprints -> {field.working('hero_footprints.json')}", flush=True)
