"""Add the other buildings of a group to a hand-made hero's massing, so one model covers a cluster of small buildings.

Run with QGIS Python, after export_hero_reference.py and massing_from_lidar.py for the group's first building:
    python-qgis group_massing.py <ICAO> <slug> <osm id> [<osm id> ...]
Each listed building (one of the reference pack's neighbours) becomes a block in <slug>'s massing.json: its OSM
footprint simplified 1 m, standing on the apron, at its lidar roof height; OSM building=roof outlines (canopies)
become open roofs on posts ("canopy"). Each stands on its own ground ("z0", the 2017 lidar terrain's median in a
3-15 m ring round it, relative to the group's floor), so canopies on a raised drive sit right. The single-building
massing is kept as massing_single.json and every run starts from it; the result is written as massing.json and as
massing_lidar.json, so clip_massing.py clips the whole group. List the ids in the hero spec's "replaces".
"""
import json
import sys
from pathlib import Path

import numpy as np
import shapely
from osgeo import gdal, ogr
from pyproj import Transformer

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from airfield import ROOT  # noqa: E402

ogr.UseExceptions()
gdal.UseExceptions()
icao, slug, ids = sys.argv[1], sys.argv[2], sys.argv[3:]
R = ROOT / "_working/hero_reference" / icao / slug
info = json.loads((R / "reference.json").read_text(encoding="utf-8"))
raw = R / "massing_single.json"
if not raw.exists():
    raw.write_text(((R / "massing_lidar.json") if (R / "massing_lidar.json").exists() else (R / "massing.json"))
                   .read_text(encoding="utf-8"), encoding="utf-8")
massing = json.loads(raw.read_text(encoding="utf-8"))
kinds, outlines = {}, {}
to_utm = Transformer.from_crs(4326, 32615, always_xy=True)
source = ogr.Open(str(ROOT / "St_Louis/OSM/Buildings" / f"{icao}_OSM_Buildings.gpkg"))
layer = source.GetLayer()
for feature in layer:
    if feature.GetField("osm_id") in ids:
        kinds[feature.GetField("osm_id")] = feature.GetField("building")
        g = shapely.from_wkb(bytes(feature.GetGeometryRef().ExportToWkb()))
        outlines[feature.GetField("osm_id")] = shapely.transform(g, lambda xy: np.column_stack(to_utm.transform(xy[:, 0], xy[:, 1])))
meta = json.loads((ROOT / "_working/terrain" / icao / f"{icao}_terrain_metadata.json").read_text(encoding="utf-8"))
floor = info["floor_navd88"]


def ground(geom):
    """Median 2017 lidar terrain in a 3-15 m ring round the outline (as export_hero_reference.py does)."""
    x0, y0, x1, y1 = geom.buffer(15).bounds
    dtm = gdal.Warp("", str(ROOT / "_working/lidar" / f"{icao}_DTM_1m.tif"), format="MEM", outputBounds=(x0, y0, x1, y1),
                    xRes=1.0, yRes=1.0).ReadAsArray().astype(float)
    dtm[dtm < -1000] = np.nan
    xx, yy = np.meshgrid(x0+0.5+np.arange(dtm.shape[1]), y1-0.5-np.arange(dtm.shape[0]))
    ring = shapely.contains_xy(geom.buffer(15).difference(geom.buffer(3)), xx, yy)
    return float(np.nanmedian(dtm[ring]))
neighbours = {n["osm_id"]: n for n in info["neighbours"]}
blocks = []
for osm_id in ids:
    n = neighbours[osm_id]
    ring = shapely.Polygon(n["footprint"]).buffer(0).simplify(1.0)
    blocks.append({"osm_id": osm_id, "ring": [[round(x, 2), round(y, 2)] for x, y in list(ring.exterior.coords)[:-1]],
                   "height": n["height"], "canopy": kinds.get(osm_id) == "roof", "area": round(ring.area),
                   "z0": round(ground(outlines[osm_id])-floor, 2)})
massing["blocks"] = massing.get("blocks", [])+blocks
massing["group"] = ids
(R / "massing.json").write_text(json.dumps(massing), encoding="utf-8")
(R / "massing_lidar.json").write_text(json.dumps(massing), encoding="utf-8")
print(f"{slug}: base {massing['base']['height']} m + {len(blocks)} buildings "
      f"{[(b['osm_id'], b['height'], b['z0'], 'canopy' if b['canopy'] else 'block') for b in blocks]}")
