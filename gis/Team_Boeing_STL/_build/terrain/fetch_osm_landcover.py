"""Download OSM land cover and roads for an airfield's 10 km terrain crop.

Run with QGIS Python after prepare_terrain.py:  python-qgis fetch_osm_landcover.py <ICAO>
Gets water, natural areas, land use, parks, golf courses, parking and every highway line.
The raw response is cached as _working/OSM/<ICAO>/<ICAO>_OSM_Landcover.overpass.json (unverified OSM).
"""
import json
import sys
import urllib.parse
import urllib.request
from pathlib import Path

from osgeo import osr

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from airfield import parse_args  # noqa: E402

osr.UseExceptions()
args, field = parse_args(__doc__)
meta = json.loads(field.working("terrain_metadata.json").read_text(encoding="utf-8"))
output = field.osm / f"{field.icao}_OSM_Landcover.overpass.json"
if output.exists() and json.loads(output.read_text(encoding="utf-8")).get("elements"):
    print("Using cached OSM download:", output)
    raise SystemExit(0)
utm, geographic = osr.SpatialReference(), osr.SpatialReference()
utm.ImportFromEPSG(32615)
geographic.ImportFromEPSG(4326)
for crs in (utm, geographic):
    crs.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
transform = osr.CoordinateTransformation(utm, geographic)
x0,y0,x1,y1 = meta["crop_bounds_utm"]
corners = [transform.TransformPoint(x,y) for x,y in ((x0,y0),(x0,y1),(x1,y0),(x1,y1))]
bbox = (f"({min(p[1] for p in corners):.7f},{min(p[0] for p in corners):.7f},"
        f"{max(p[1] for p in corners):.7f},{max(p[0] for p in corners):.7f})")
query = f'''[out:json][timeout:170];
(
  nwr["natural"~"^(water|wood|scrub|grassland|wetland|sand|bare_rock|heath)$"]{bbox};
  nwr["waterway"~"^(riverbank|river|stream|canal|ditch)$"]{bbox};
  nwr["landuse"]{bbox};
  nwr["leisure"~"^(park|golf_course|pitch|playground|track|garden|nature_reserve|stadium)$"]{bbox};
  nwr["golf"]{bbox};
  nwr["amenity"="parking"]{bbox};
  way["highway"]{bbox};
  way["railway"~"^(rail|light_rail)$"]{bbox};
);
out body geom;'''
output.parent.mkdir(parents=True, exist_ok=True)
(output.parent / f"{field.icao}_OSM_Landcover.query.txt").write_text(query, encoding="utf-8")
errors = []
for endpoint in ("https://overpass-api.de/api/interpreter", "https://overpass.kumi.systems/api/interpreter",
                 "https://overpass.private.coffee/api/interpreter"):
    print("Downloading OSM land cover from", endpoint, flush=True)
    request = urllib.request.Request(endpoint, data=urllib.parse.urlencode({"data":query}).encode(),
        headers={"User-Agent":"TeamBoeing-Capstone-GIS/1.0","Content-Type":"application/x-www-form-urlencoded"})
    try:
        with urllib.request.urlopen(request, timeout=200) as response:
            raw = response.read()
        data = json.loads(raw)
        if data.get("remark") or not data.get("elements"):
            raise RuntimeError(data.get("remark") or "Empty OSM response")
        output.write_bytes(raw)
        print("Saved", len(data["elements"]), "elements to", output, flush=True)
        break
    except Exception as error:
        errors.append(f"{endpoint}: {error}")
        print(errors[-1], flush=True)
else:
    raise RuntimeError("All OSM endpoints failed: " + "; ".join(errors))
