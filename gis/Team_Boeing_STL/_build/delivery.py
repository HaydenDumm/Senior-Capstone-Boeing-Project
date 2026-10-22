"""Helpers for the export_* scripts that publish delivery layers into St_Louis/Data. Needs QGIS Python.

publish(entries) adds each layer to Team_Boeing_STL.qgz (under its airfield's group, optionally in a subgroup, hidden)
and replaces its row in _build/LAYER_CATALOG.csv. Close the project in QGIS before running an export.
"""
import csv
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from qgis.core import QgsApplication, QgsProject, QgsRasterLayer, QgsVectorLayer  # noqa: E402

from airfield import ROOT  # noqa: E402


class Entry:
    """One delivery file: where it is, how it appears in the project, and its catalog row."""
    def __init__(self, path, icao, layer, geometry, features, status, fields, title, group=None, style=None,
                 raster=False):
        self.path, self.icao, self.layer, self.geometry = path, icao, layer, geometry
        self.features, self.status, self.fields = features, status, fields
        self.title, self.group, self.style, self.raster = title, group, style, raster


def publish(entries):
    app = QgsApplication([], False)
    app.initQgis()
    project = QgsProject.instance()
    qgz = ROOT / "Team_Boeing_STL.qgz"
    if not project.read(str(qgz)):
        raise RuntimeError(f"Could not read {qgz}")
    tree = project.layerTreeRoot()
    for entry in entries:
        for old in project.mapLayersByName(entry.title):
            project.removeMapLayer(old)
        layer = QgsRasterLayer(str(entry.path), entry.title) if entry.raster else \
            QgsVectorLayer(str(entry.path), entry.title, "ogr")
        if not layer.isValid():
            raise RuntimeError(f"Invalid layer {entry.path}")
        if entry.style:
            entry.style(layer)
        project.addMapLayer(layer, False)
        parent = tree.findGroup(entry.icao) or tree
        if entry.group:
            parent = parent.findGroup(entry.group) or parent.addGroup(entry.group)
            parent.setExpanded(False)
        parent.addLayer(layer).setItemVisibilityChecked(False)
    if not project.write(str(qgz)):
        raise RuntimeError(f"Could not write {qgz}")
    app.exitQgis()

    catalog = ROOT / "_build/LAYER_CATALOG.csv"
    with catalog.open(encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f)
        columns, rows = reader.fieldnames, list(reader)
    files = {entry.path.relative_to(ROOT).as_posix() for entry in entries}
    rows = [r for r in rows if r["file"] not in files]
    for entry in entries:
        rows.append({"file": entry.path.relative_to(ROOT).as_posix(), "airfield": entry.icao, "layer": entry.layer,
                     "geometry": entry.geometry, "features": entry.features, "status_by_method": entry.status,
                     "fields": entry.fields})
    rows.sort(key=lambda r: r["file"])
    with catalog.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=columns)
        writer.writeheader()
        writer.writerows(rows)
    print(f"Published {len(entries)} layers to {qgz.name} and {catalog.name}", flush=True)
