"""Publish each airfield's 10 m terrain DEM (from prepare_terrain.py) and add it to Team_Boeing_STL.qgz.

Run headless:  python-qgis add_dem_layers.py    (close the project in QGIS first)
Copies _working/terrain/<ICAO>/<ICAO>_DEM_UTM15N_10m.tif into the delivery as
St_Louis/Elevation/<ICAO>_DEM_10m_UTM15N.tif (compressed GeoTIFF: elevation in
metres NAVD88 on a 10 m grid, EPSG:32615, the 10 x 10 km area around the airport), lists it in LAYER_CATALOG.csv and
puts "<ICAO> DEM 10 m (UTM 15N)" in a Terrain group under each airfield, hidden by default.
Safe to re-run: an existing DEM layer is replaced. Run it again after make_project.py rebuilds the project.
"""
import csv
import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from osgeo import gdal  # noqa: E402
from qgis.core import (QgsApplication, QgsContrastEnhancement, QgsProject, QgsRasterLayer,  # noqa: E402
                       QgsSingleBandGrayRenderer)

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from airfield import ADIP_KEYS, ELEVATION, ROOT  # noqa: E402

app = QgsApplication([], False)
app.initQgis()
project = QgsProject.instance()
path = ROOT / "Team_Boeing_STL.qgz"
if not project.read(str(path)):
    raise RuntimeError(f"Could not read {path}")
tree = project.layerTreeRoot()
added, published = [], []
for icao in ADIP_KEYS:
    source = ROOT / "_working/terrain" / icao / f"{icao}_DEM_UTM15N_10m.tif"
    group = tree.findGroup(icao)
    if not source.exists() or group is None:
        print("Skipping", icao, "- no DEM yet" if not source.exists() else "- no airfield group in the project")
        continue
    dem = ELEVATION / f"{icao}_DEM_10m_UTM15N.tif"
    gdal.Translate(str(dem), str(source), creationOptions=["COMPRESS=DEFLATE", "PREDICTOR=3", "TILED=YES"])
    published.append((icao, dem))
    name = f"{icao} DEM 10 m (UTM 15N)"
    for layer in project.mapLayersByName(name):
        project.removeMapLayer(layer)
    layer = QgsRasterLayer(str(dem), name)
    if not layer.isValid():
        raise RuntimeError(f"Invalid raster {dem}")
    renderer = QgsSingleBandGrayRenderer(layer.dataProvider(), 1)
    stats = layer.dataProvider().bandStatistics(1)
    enhancement = QgsContrastEnhancement(layer.dataProvider().dataType(1))
    enhancement.setContrastEnhancementAlgorithm(QgsContrastEnhancement.StretchToMinimumMaximum)
    enhancement.setMinimumValue(stats.minimumValue)
    enhancement.setMaximumValue(stats.maximumValue)
    renderer.setContrastEnhancement(enhancement)
    layer.setRenderer(renderer)
    project.addMapLayer(layer, False)
    terrain = group.findGroup("Terrain") or group.insertGroup(0, "Terrain")
    terrain.addLayer(layer).setItemVisibilityChecked(False)
    terrain.setExpanded(False)
    added.append(name)
if not project.write(str(path)):
    raise RuntimeError(f"Could not write {path}")
print("Added", added, "to", path)
app.exitQgis()

catalog = ROOT / "_build/LAYER_CATALOG.csv"
with catalog.open(encoding="utf-8", newline="") as f:
    reader = csv.DictReader(f)
    columns, rows = reader.fieldnames, list(reader)
files = {dem.relative_to(ROOT).as_posix() for _, dem in published}
rows = [r for r in rows if r["file"] not in files]
for icao, dem in published:
    rows.append({"file": dem.relative_to(ROOT).as_posix(), "airfield": icao, "layer": "DEM_10m", "geometry": "Raster",
                 "features": 1, "status_by_method": "USGS 3DEP 1/3 arc-second, resampled to 10 m (UTM 15N)",
                 "fields": "elevation (m, NAVD88)"})
rows.sort(key=lambda r: r["file"])
with catalog.open("w", encoding="utf-8", newline="") as f:
    writer = csv.DictWriter(f, fieldnames=columns)
    writer.writeheader()
    writer.writerows(rows)
