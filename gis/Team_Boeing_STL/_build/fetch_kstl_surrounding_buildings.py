"""Download public OSM building polygons for the existing terrain crop.

Run with QGIS Python. Raw response stays in the unverified OSM working folder.
"""
import json
import urllib.parse
import urllib.request
from pathlib import Path

from osgeo import osr

osr.UseExceptions()
ROOT = Path(__file__).resolve().parent.parent
meta = json.loads((ROOT / "_working/terrain/KSTL/KSTL_terrain_metadata.json").read_text(encoding="utf-8"))
output = ROOT / "_working/OSM/KSTL/KSTL_OSM_Surrounding_Buildings.overpass.json"
if output.exists():
    cached = json.loads(output.read_text(encoding="utf-8"))
    if cached.get("elements") and not cached.get("remark"):
        print("Using cached OSM download:", len(cached["elements"]), "elements", flush=True)
        raise SystemExit(0)
utm, geographic = osr.SpatialReference(), osr.SpatialReference()
utm.ImportFromEPSG(32615)
geographic.ImportFromEPSG(4326)
for crs in (utm, geographic):
    crs.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
transform = osr.CoordinateTransformation(utm, geographic)
x0,y0,x1,y1 = meta["crop_bounds_utm"]
corners = [transform.TransformPoint(x,y) for x,y in ((x0,y0),(x0,y1),(x1,y0),(x1,y1))]
west,east = min(p[0] for p in corners),max(p[0] for p in corners)
south,north = min(p[1] for p in corners),max(p[1] for p in corners)
bbox = f"({south:.7f},{west:.7f},{north:.7f},{east:.7f})"
query = f'''[out:json][timeout:55];
(way["building"]["building"!="no"]{bbox};
 relation["building"]["building"!="no"]["type"="multipolygon"]{bbox};);
out body geom;'''
(output.parent / "KSTL_OSM_Surrounding_Buildings.query.txt").write_text(query, encoding="utf-8")
errors = []
for endpoint in ("https://overpass-api.de/api/interpreter", "https://overpass.kumi.systems/api/interpreter", "https://overpass.private.coffee/api/interpreter"):
    print("Downloading public building footprints from", endpoint, "for", bbox, flush=True)
    request = urllib.request.Request(endpoint,
        data=urllib.parse.urlencode({"data":query}).encode(),
        headers={"User-Agent":"KSTL-Capstone-GIS/1.0","Content-Type":"application/x-www-form-urlencoded"})
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            raw = response.read()
        data = json.loads(raw)
        if data.get("remark") or not data.get("elements"):
            raise RuntimeError(data.get("remark") or "Empty OSM response")
        output.write_bytes(raw)
        print("Saved", len(data["elements"]), "elements;",len(raw),"bytes to",output, flush=True)
        break
    except Exception as error:
        errors.append(f"{endpoint}: {error}")
        print(errors[-1], flush=True)
else:
    raise RuntimeError("All OSM endpoints failed: " + "; ".join(errors))
