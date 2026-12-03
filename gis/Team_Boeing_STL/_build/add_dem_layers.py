"""Add each airfield's 10 m terrain DEM (from prepare_terrain.py) to Team_Boeing_STL.qgz.

Run headless:  python-qgis add_dem_layers.py    (close the project in QGIS first)
Puts "<ICAO> DEM 10 m (UTM 15N)" in a Terrain group under each airfield, hidden by default.
Safe to re-run: an existing DEM layer is replaced. Run it again after make_project.py rebuilds the project.
"""
import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from qgis.core import (QgsApplication, QgsContrastEnhancement, QgsProject, QgsRasterLayer,  # noqa: E402
                       QgsSingleBandGrayRenderer)

sys.path.insert(0, str(Path(__file__).resolve().parent))
from airfield import ADIP_KEYS, ROOT  # noqa: E402

app = QgsApplication([], False)
app.initQgis()
project = QgsProject.instance()
path = ROOT / "Team_Boeing_STL.qgz"
if not project.read(str(path)):
    raise RuntimeError(f"Could not read {path}")
tree = project.layerTreeRoot()
added = []
for icao in ADIP_KEYS:
    dem = ROOT / "_working/terrain" / icao / f"{icao}_DEM_UTM15N_10m.tif"
    group = tree.findGroup(icao)
    if not dem.exists() or group is None:
        print("Skipping", icao, "- no DEM yet" if not dem.exists() else "- no airfield group in the project")
        continue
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
