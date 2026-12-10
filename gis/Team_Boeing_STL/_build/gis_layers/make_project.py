"""
Builds Team_Boeing_STL.qgz next to the data (relative paths), with:
  * basemaps listed in the Team Boeing design doc (XYZ tiles)
  * every GeoPackage grouped by airfield / category, styled
Run headless:  python3 make_project.py <path-to-Team_Boeing_STL>
or from the QGIS Python console (it reuses the running QGIS).
"""
import os, sys, glob
from pathlib import Path

STANDALONE = False
try:
    from qgis.utils import iface  # noqa: F401  (inside QGIS)
    if iface is None:
        raise ImportError
except Exception:
    STANDALONE = True
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from qgis.core import (QgsApplication, QgsProject, QgsVectorLayer, QgsRasterLayer, QgsCoordinateReferenceSystem,
                       QgsDataSourceUri, QgsSymbol, QgsRendererCategory, QgsCategorizedSymbolRenderer,
                       QgsSingleSymbolRenderer, QgsPalLayerSettings, QgsVectorLayerSimpleLabeling,
                       QgsTextFormat, QgsTextBufferSettings, QgsWkbTypes, QgsUnitTypes)
from qgis.PyQt.QtGui import QColor

if STANDALONE:
    app = QgsApplication([], False)
    app.initQgis()

ROOT = Path(sys.argv[1] if STANDALONE and len(sys.argv) > 1 else Path(__file__).resolve().parents[2])
AF = ROOT / "St_Louis" / "Data" / "Culture" / "Airfields_Boeing"  # <ICAO>/Vectors/*.gpkg

BASEMAPS = [  # (name, url, zmax, visible) - from the design doc "Map Services" list
    ("ArcGIS World Imagery", "https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}", 19, True),
    ("Google Satellite", "https://mt1.google.com/vt/lyrs=s&x={x}&y={y}&z={z}", 20, False),
    ("Google Hybrid", "https://mt0.google.com/vt/lyrs=y&hl=en&x={x}&y={y}&z={z}", 20, False),
    ("Google Terrain", "https://mt0.google.com/vt/lyrs=p&hl=en&x={x}&y={y}&z={z}", 20, False),
    ("ArcGIS NatGeo", "https://server.arcgisonline.com/arcgis/rest/services/NatGeo_World_Map/MapServer/tile/{z}/{y}/{x}", 16, False),
    ("OSM Standard", "https://tile.openstreetmap.org/{z}/{x}/{y}.png", 19, False),
    ("ArcGIS Boundaries & Places", "https://server.arcgisonline.com/arcgis/rest/services/Reference/World_Boundaries_and_Places/MapServer/tile/{z}/{y}/{x}", 19, False),
    ("Mapzen Terrarium (encoded elevation - for DEM work, not viewing)", "https://s3.amazonaws.com/elevation-tiles-prod/terrarium/{z}/{x}/{y}.png", 15, False),
]

GROUPS = {
    "Surfaces": ["Runways", "Runway_Shoulders", "Runway_Overruns_Stopways", "Taxiways", "Ramps_Aprons",
                 "Airfield_Boundary", "Runway_Centerlines", "Runway_Ends", "Runway_Thresholds"],
    "Markings": ["Runway_Markings", "Runway_Designations", "Taxiway_Markings"],
    "Lighting": ["Runway_Lighting", "Approach_Lighting", "Glideslope_Indicators", "Taxiway_Lighting",
                 "Rotating_Beacon", "Apron_Floodlights"],
    "Signs & Other": ["Airfield_Signs", "Arresting_Gear", "Navaids", "Airport_Reference_Point"],
}
LIGHT_COLORS = {"WHITE": "#ffffff", "YELLOW": "#ffd600", "RED": "#ff1a1a", "GREEN": "#00e040",
                "BLUE": "#2f6bff", "WHITE_FLASH": "#9ffcff", "": "#bbbbbb"}
FILL = {"Runways": ("#5a5a5a", "#00e5ff"), "Runway_Shoulders": ("#8a8a7a", "#555"),
        "Runway_Overruns_Stopways": ("#6b6b4f", "#ffd600"), "Taxiways": ("#6e6e6e", "#ffd600"),
        "Ramps_Aprons": ("#7a7a7a", "#bbbbbb"), "Airfield_Boundary": (None, "#ff6d00"),
        "Runway_Markings": ("#ffffff", None)}


def xyz(name, url, zmax):
    u = QgsDataSourceUri()
    u.setParam("type", "xyz")
    u.setParam("url", url)
    u.setParam("zmin", "0")
    u.setParam("zmax", str(zmax))
    return QgsRasterLayer(bytes(u.encodedUri()).decode(), name, "wms")


def style(layer, kind):
    gt = layer.geometryType()
    if kind in FILL and gt == QgsWkbTypes.PolygonGeometry:
        fill, line = FILL[kind]
        sym = QgsSymbol.defaultSymbol(gt)
        sl = sym.symbolLayer(0)
        if fill:
            sl.setFillColor(QColor(fill))
            sym.setOpacity(0.85 if kind != "Runway_Markings" else 1.0)
        else:
            sl.setFillColor(QColor(0, 0, 0, 0))
        if line:
            sl.setStrokeColor(QColor(line))
            sl.setStrokeWidth(0.4)
        else:
            sl.setStrokeStyle(0)
        layer.setRenderer(QgsSingleSymbolRenderer(sym))
    elif kind in ("Runway_Lighting", "Taxiway_Lighting"):
        field = "color_a" if kind == "Runway_Lighting" else "color"
        cats = []
        for val, col in LIGHT_COLORS.items():
            sym = QgsSymbol.defaultSymbol(gt)
            sym.setColor(QColor(col))
            sym.setSize(1.4)
            sym.symbolLayer(0).setStrokeColor(QColor("#000000"))
            cats.append(QgsRendererCategory(val, sym, val or "other"))
        layer.setRenderer(QgsCategorizedSymbolRenderer(field, cats))
    elif kind == "Approach_Lighting":
        cats = []
        for val, col, size in (("CENTERLINE_BAR", "#ffffff", 2.0), ("CROSSBAR_500", "#ffffff", 2.0),
                               ("CROSSBAR_1000", "#ffffff", 2.0), ("SIDE_ROW_BAR", "#ff1a1a", 2.0),
                               ("SEQ_FLASHER", "#9ffcff", 2.4)):
            sym = QgsSymbol.defaultSymbol(gt)
            sym.setColor(QColor(col))
            sym.setSize(size)
            sym.symbolLayer(0).setStrokeColor(QColor("#000000"))
            cats.append(QgsRendererCategory(val, sym, val))
        layer.setRenderer(QgsCategorizedSymbolRenderer("element", cats))
    elif gt == QgsWkbTypes.PointGeometry:
        col = {"Glideslope_Indicators": "#ff8800", "Runway_Ends": "#ff1a1a", "Runway_Thresholds": "#00e040",
               "Navaids": "#c77dff", "Airport_Reference_Point": "#ffffff", "Runway_Designations": "#ffd600",
               "Rotating_Beacon": "#00ffaa", "Apron_Floodlights": "#fff3a0", "Airfield_Signs": "#ff3b3b"}.get(kind, "#cccccc")
        sym = QgsSymbol.defaultSymbol(gt)
        sym.setColor(QColor(col))
        sym.setSize(2.4 if kind != "Airport_Reference_Point" else 3.5)
        layer.setRenderer(QgsSingleSymbolRenderer(sym))
    elif gt == QgsWkbTypes.LineGeometry:
        sym = QgsSymbol.defaultSymbol(gt)
        sym.setColor(QColor({"Runway_Centerlines": "#00e5ff", "Taxiway_Markings": "#ffd600",
                             "Arresting_Gear": "#ff3b3b"}.get(kind, "#dddddd")))
        sym.setWidth(0.35)
        layer.setRenderer(QgsSingleSymbolRenderer(sym))

    label_field = {"Runway_Designations": "text", "Runway_Ends": "end_id", "Navaids": "navaid_id",
                   "Airport_Reference_Point": "name", "Airfield_Signs": "legend"}.get(kind)
    if label_field:
        pal = QgsPalLayerSettings()
        pal.fieldName = label_field
        fmt = QgsTextFormat()
        fmt.setSize(9)
        fmt.setColor(QColor("#ffffff"))
        buf = QgsTextBufferSettings()
        buf.setEnabled(True)
        buf.setSize(1)
        buf.setColor(QColor("#000000"))
        fmt.setBuffer(buf)
        pal.setFormat(fmt)
        layer.setLabeling(QgsVectorLayerSimpleLabeling(pal))
        layer.setLabelsEnabled(True)


def build():
    prj = QgsProject.instance()
    prj.clear()
    prj.setTitle("Team Boeing - St. Louis Gaming Area (KSTL / KSUS / 1H0)")
    prj.setCrs(QgsCoordinateReferenceSystem("EPSG:32615"))   # display/measure in metres; data stays EPSG:4326
    prj.setEllipsoid("EPSG:7030")
    prj.setDistanceUnits(QgsUnitTypes.DistanceFeet)
    prj.writeEntry("Paths", "/Absolute", False)
    root = prj.layerTreeRoot()

    missing = []
    for icao in ("KSTL", "KSUS", "1H0"):
        g_af = root.addGroup(icao)
        for gname, kinds in GROUPS.items():
            g = g_af.addGroup(gname)
            for kind in kinds:
                f = AF / icao / "Vectors" / f"{icao}_{kind}.gpkg"
                if not f.exists():
                    continue
                lay = QgsVectorLayer(f"{f}|layername={f.stem}", f"{icao} {kind.replace('_', ' ')}", "ogr")
                if not lay.isValid():
                    missing.append(str(f))
                    continue
                style(lay, kind)
                prj.addMapLayer(lay, False)
                node = g.addLayer(lay)
                if lay.featureCount() == 0:
                    node.setItemVisibilityChecked(False)
            g.setExpanded(False)
        g_af.setExpanded(icao == "KSTL")

    ga = ROOT / "St_Louis" / "Gaming_Area_15NM.gpkg"
    if ga.exists():
        lay = QgsVectorLayer(f"{ga}|layername=Gaming_Area_15NM", "Gaming area 15 NM", "ogr")
        sym = QgsSymbol.defaultSymbol(lay.geometryType())
        sym.symbolLayer(0).setFillColor(QColor(0, 0, 0, 0))
        sym.symbolLayer(0).setStrokeColor(QColor("#ff2d55"))
        sym.symbolLayer(0).setStrokeWidth(0.6)
        lay.setRenderer(QgsSingleSymbolRenderer(sym))
        prj.addMapLayer(lay, False)
        root.addLayer(lay)

    gb = root.addGroup("Basemaps (design doc map services)")
    for name, url, zmax, vis in BASEMAPS:
        lay = xyz(name, url, zmax)
        prj.addMapLayer(lay, False)
        gb.addLayer(lay).setItemVisibilityChecked(vis)
    gb.setExpanded(False)

    out = ROOT / "Team_Boeing_STL.qgz"
    ok = prj.write(str(out))
    print("wrote", out, ok, "invalid:", missing)
    return out


if __name__ == "__main__" or not STANDALONE:
    build()
    if STANDALONE:
        app.exitQgis()
