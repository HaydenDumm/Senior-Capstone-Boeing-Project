"""
Fetch OpenStreetMap aeroway features (taxiways, aprons, holding positions, blast pads, airfield buildings,
windsocks...) for KSTL / KSUS / 1H0 into a STAGING area for review:

    Team_Boeing_STL/_working/OSM/<ICAO>/<ICAO>_OSM_<kind>.gpkg

Nothing is written into the deliverable Vectors folders. OSM is community data: per the team research doc it
must be validated against imagery / FAA diagrams before features are copied into the deliverable layers.

Run in QGIS:  Plugins > Python Console > Show Editor > open this file > Run.
(Uses QGIS's own network stack, so proxies/certificates configured in QGIS are respected.)
Offline test: python3 fetch_osm_aeroways.py <Team_Boeing_STL dir> --sample <overpass.json>
"""
import json, math, os, sys
from pathlib import Path

INSIDE_QGIS = True
try:
    from qgis.utils import iface
    if iface is None:
        raise ImportError
except Exception:
    INSIDE_QGIS = False
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from qgis.core import (QgsApplication, QgsVectorLayer, QgsFeature, QgsGeometry, QgsPointXY, QgsField,
                       QgsVectorFileWriter, QgsCoordinateTransformContext, QgsProject, QgsBlockingNetworkRequest,
                       QgsRectangle, QgsDistanceArea, QgsCoordinateReferenceSystem, QgsCoordinateTransform)
from qgis.PyQt.QtCore import QUrl, QVariant, QUrlQuery
from qgis.PyQt.QtNetwork import QNetworkRequest

if not INSIDE_QGIS:
    _app = QgsApplication([], False)
    _app.initQgis()

OVERPASS = "https://overpass-api.de/api/interpreter"
AIRFIELDS = ("KSTL", "KSUS", "1H0")
FT = 0.3048


def project_root():
    if not INSIDE_QGIS:
        return Path(sys.argv[1])
    p = QgsProject.instance().fileName()
    if p:
        return Path(p).parent
    return Path(__file__).resolve().parent.parent


def runway_bbox(root, icao, pad_deg=0.012):
    f = root / "St_Louis" / "Data" / "Culture" / "Airfields_Boeing" / icao / "Vectors" / f"{icao}_Runways.gpkg"
    lay = QgsVectorLayer(f"{f}|layername={f.stem}", "rw", "ogr")
    e = lay.extent()
    return (e.yMinimum() - pad_deg, e.xMinimum() - pad_deg, e.yMaximum() + pad_deg, e.xMaximum() + pad_deg)


def query(bbox):
    s, w, n, e = bbox
    b = f"({s:.6f},{w:.6f},{n:.6f},{e:.6f})"
    return f"""[out:json][timeout:120];
(
  way["aeroway"]{b};
  node["aeroway"]{b};
  relation["aeroway"]{b};
);
out geom;"""


MIRRORS = [OVERPASS, "https://overpass.kumi.systems/api/interpreter",
           "https://overpass.private.coffee/api/interpreter", "https://maps.mail.ru/osm/tools/overpass/api/interpreter"]


def fetch(q):
    """Try each public Overpass server (they are often overloaded and answer 504/429)."""
    body = QUrlQuery()
    body.addQueryItem("data", q)
    payload = body.toString(QUrl.FullyEncoded).encode()
    errors = []
    for ep in MIRRORS:
        req = QgsBlockingNetworkRequest()
        nr = QNetworkRequest(QUrl(ep))
        nr.setHeader(QNetworkRequest.ContentTypeHeader, "application/x-www-form-urlencoded")
        nr.setRawHeader(b"User-Agent", b"TeamBoeing-Mizzou-Capstone/1.0 (QGIS)")
        err = req.post(nr, payload)
        if err == QgsBlockingNetworkRequest.NoError:
            try:
                data = json.loads(bytes(req.reply().content()).decode("utf-8"))
                print(f"  ok via {ep}")
                return data
            except ValueError as e:
                errors.append(f"{ep}: bad JSON ({e})")
        else:
            errors.append(f"{ep}: {req.errorMessage()}")
        print(f"  {errors[-1]} - trying next server")
    raise RuntimeError("All Overpass servers failed:\n" + "\n".join(errors))


# ---- classification -------------------------------------------------------
LINE_KINDS = {"taxiway": "Taxiway_Centerlines", "taxilane": "Taxiway_Centerlines",
              "holding_position": "Holding_Position_Lines", "runway": "Runway_Lines_OSM",
              "parking_position": "Parking_Position_Lines", "stopway": "Stopway_Lines"}
AREA_KINDS = {"apron": "Aprons", "taxiway": "Taxiway_Areas", "blast_pad": "Blastpads_Stopways",
              "blastpad": "Blastpads_Stopways", "stopway": "Blastpads_Stopways", "hangar": "Aero_Buildings",
              "terminal": "Aero_Buildings", "tower": "Aero_Buildings", "control_tower": "Aero_Buildings",
              "helipad": "Helipads", "runway": "Runway_Areas_OSM", "aerodrome": "Aerodrome_Boundary",
              "jet_bridge": "Aero_Buildings", "gate": "Aero_Buildings"}
POINT_KINDS = {"holding_position": "Holding_Positions", "windsock": "Windsocks", "navigationaid": "Navaid_Points",
               "gate": "Gates", "parking_position": "Parking_Positions", "beacon": "Beacons",
               "helipad": "Helipad_Points", "tower": "Tower_Points", "control_tower": "Tower_Points"}
TAGS = ["aeroway", "ref", "name", "width", "surface", "lit", "ele", "building", "height",
        "holding_position:type", "navigationaid", "airside", "operator"]


def is_area(tags, coords):
    closed = len(coords) >= 4 and coords[0] == coords[-1]
    if not closed:
        return False
    if tags.get("area") == "yes":
        return True
    return tags.get("aeroway") in ("apron", "hangar", "terminal", "helipad", "aerodrome", "blast_pad", "blastpad",
                                   "jet_bridge", "tower", "control_tower") or "building" in tags


def parse(data):
    out = {}  # layer -> (geomtype, [(geom_wkt_or_geometry, attrs)])

    def add(layer, gtype, geom, tags, osm_id):
        attrs = {t: tags.get(t, "") for t in TAGS}
        attrs["osm_id"] = osm_id
        out.setdefault(layer, (gtype, []))[1].append((geom, attrs))

    for el in data.get("elements", []):
        tags = el.get("tags", {})
        aw = tags.get("aeroway")
        if not aw:
            continue
        oid = f"{el['type']}/{el['id']}"
        if el["type"] == "node":
            add(POINT_KINDS.get(aw, "Other_Points"), "Point", QgsGeometry.fromPointXY(QgsPointXY(el["lon"], el["lat"])),
                tags, oid)
        elif el["type"] == "way" and el.get("geometry"):
            coords = [(p["lon"], p["lat"]) for p in el["geometry"]]
            if is_area(tags, coords):
                g = QgsGeometry.fromPolygonXY([[QgsPointXY(x, y) for x, y in coords]])
                add(AREA_KINDS.get(aw, "Other_Areas"), "Polygon", g, tags, oid)
            else:
                g = QgsGeometry.fromPolylineXY([QgsPointXY(x, y) for x, y in coords])
                add(LINE_KINDS.get(aw, "Other_Lines"), "LineString", g, tags, oid)
        elif el["type"] == "relation" and tags.get("type") == "multipolygon":
            outers = [m for m in el.get("members", []) if m.get("role") == "outer" and m.get("geometry")]
            inners = [m for m in el.get("members", []) if m.get("role") == "inner" and m.get("geometry")]
            lines = [QgsGeometry.fromPolylineXY([QgsPointXY(p["lon"], p["lat"]) for p in m["geometry"]])
                     for m in outers]
            if not lines:
                continue
            merged = QgsGeometry.unaryUnion(lines).mergeLines()
            polys = QgsGeometry.polygonize([merged])
            for ln in inners:
                ring = QgsGeometry.fromPolygonXY([[QgsPointXY(p["lon"], p["lat"]) for p in ln["geometry"]]])
                polys = polys.difference(ring)
            for part in polys.asGeometryCollection() if polys.isMultipart() else [polys]:
                if part.type() == 2 and not part.isEmpty():  # polygon
                    for single in (part.asGeometryCollection() if part.isMultipart() else [part]):
                        add(AREA_KINDS.get(aw, "Other_Areas"), "Polygon", single, tags, oid)
    return out


def draft_taxiway_polygons(lines, icao):
    """Buffer OSM taxiway centrelines by their width tag (default 75 ft) in a local metric CRS."""
    if not lines:
        return []
    c = lines[0][0].centroid().asPoint()
    tm = QgsCoordinateReferenceSystem.fromProj(f"+proj=tmerc +lat_0={c.y()} +lon_0={c.x()} +k=1 +ellps=WGS84 +units=m")
    wgs = QgsCoordinateReferenceSystem("EPSG:4326")
    fwd = QgsCoordinateTransform(wgs, tm, QgsProject.instance())
    back = QgsCoordinateTransform(tm, wgs, QgsProject.instance())
    res = []
    for g, a in lines:
        try:
            wid_m = float(str(a.get("width", "")).replace("m", "").strip()) if a.get("width") else 75 * FT
        except ValueError:
            wid_m = 75 * FT
        gg = QgsGeometry(g)
        gg.transform(fwd)
        poly = gg.buffer(wid_m / 2, 8)  # round caps/joins so segments meet cleanly at junctions
        poly.transform(back)
        a2 = dict(a)
        a2["width_used_m"] = round(wid_m, 2)
        res.append((poly, a2))
    return res


def write(layer_name, gtype, rows, path):
    keys = list(rows[0][1].keys()) if rows else TAGS + ["osm_id"]
    vl = QgsVectorLayer(f"{gtype}?crs=EPSG:4326", layer_name, "memory")
    pr = vl.dataProvider()
    pr.addAttributes([QgsField(k, QVariant.Double if k == "width_used_m" else QVariant.String) for k in keys] +
                     [QgsField("method", QVariant.String), QgsField("verified", QVariant.Int)])
    vl.updateFields()
    feats = []
    for g, a in rows:
        f = QgsFeature(vl.fields())
        f.setGeometry(g)
        for k in keys:
            f[k] = a.get(k)
        f["method"] = "OSM_BUFFERED" if "width_used_m" in a else "OSM"
        f["verified"] = 0
        feats.append(f)
    pr.addFeatures(feats)
    opts = QgsVectorFileWriter.SaveVectorOptions()
    opts.driverName = "GPKG"
    opts.layerName = path.stem
    path.parent.mkdir(parents=True, exist_ok=True)
    err = QgsVectorFileWriter.writeAsVectorFormatV3(vl, str(path), QgsCoordinateTransformContext(), opts)
    return err[0] == QgsVectorFileWriter.NoError


def run(sample=None):
    root = project_root()
    report = {}
    for icao in AIRFIELDS:
        print(f"{icao}: fetching OSM aeroways...")
        data = json.loads(Path(sample).read_text()) if sample else fetch(query(runway_bbox(root, icao)))
        layers = parse(data)
        if "Taxiway_Centerlines" in layers:
            layers["Taxiway_Draft_Polygons"] = ("Polygon", draft_taxiway_polygons(layers["Taxiway_Centerlines"][1], icao))
        outdir = root / "_working" / "OSM" / icao
        report[icao] = {}
        for name, (gtype, rows) in layers.items():
            p = outdir / f"{icao}_OSM_{name}.gpkg"
            ok = write(f"{icao}_OSM_{name}", gtype, rows, p)
            report[icao][name] = (len(rows), ok)
            if INSIDE_QGIS and ok:
                lay = QgsVectorLayer(f"{p}|layername={p.stem}", f"{icao} OSM {name} (unverified)", "ogr")
                grp = QgsProject.instance().layerTreeRoot().findGroup("_working OSM (unverified)") or \
                    QgsProject.instance().layerTreeRoot().insertGroup(0, "_working OSM (unverified)")
                QgsProject.instance().addMapLayer(lay, False)
                grp.addLayer(lay)
        if sample:
            break
    print(json.dumps(report, indent=1))
    return report


if INSIDE_QGIS:
    run()
elif __name__ == "__main__":
    run(sys.argv[sys.argv.index("--sample") + 1] if "--sample" in sys.argv else None)
