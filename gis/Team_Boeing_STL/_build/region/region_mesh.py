"""The 15 NM region's outer terrain mesh (prepare_region_terrain.py), shared by the region scripts.

Coordinates are Blender-local metres, the same as the 10 km scene (terrain_mesh.py): X = easting - origin_easting,
Y = northing - origin_northing, Z = elevation - origin_elevation. Needs NumPy and SciPy (QGIS Python).
"""
import json

import numpy as np
from scipy.spatial import cKDTree

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from airfield import ROOT  # noqa: E402


def region_folder(icao):
    return ROOT / "_working/region" / icao


def osm_features(icao, layer):
    """Yield (tags, shapely geometry in UTM 15N) for each OSM feature of a layer of <ICAO>_region_osm.gpkg
    ("multipolygons" or "lines", fetch_region_data.py), each OSM id once (the state extracts overlap at the border).
    Needs GDAL and Shapely (QGIS Python)."""
    import re
    import shapely
    from osgeo import ogr, osr
    pair = re.compile(r'"((?:[^"\\]|\\.)*)"=>"((?:[^"\\]|\\.)*)"')
    utm = osr.SpatialReference()
    utm.ImportFromEPSG(32615)
    utm.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    ds = ogr.Open(str(region_folder(icao) / f"{icao}_region_osm.gpkg"))
    lyr = ds.GetLayerByName(layer)
    source = lyr.GetSpatialRef()
    source.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    to_utm = osr.CoordinateTransformation(source, utm)
    names = [lyr.GetLayerDefn().GetFieldDefn(i).GetName() for i in range(lyr.GetLayerDefn().GetFieldCount())]
    seen = set()
    for feature in lyr:
        key = feature.GetField("osm_way_id") if "osm_way_id" in names and feature.GetField("osm_way_id") else feature.GetField("osm_id")
        if key in seen:
            continue
        seen.add(key)
        tags = {n: feature.GetField(n) for n in names if n not in ("other_tags", "osm_id", "osm_way_id") and feature.GetField(n)}
        tags.update(pair.findall(feature.GetField("other_tags") or ""))
        geom = feature.GetGeometryRef()
        if geom is None:
            continue
        geom = geom.Clone()
        geom.Transform(to_utm)
        yield tags, shapely.from_wkb(bytes(geom.ExportToWkb()))
    ds = None


class RegionMesh:
    """The outer ring mesh: vertices, triangles and exact heights on it (barycentric, triangle by triangle)."""

    def __init__(self, icao):
        folder = region_folder(icao)
        self.region = json.loads((folder / f"{icao}_region.json").read_text(encoding="utf-8"))
        with np.load(folder / f"{icao}_region_mesh.npz") as data:
            self.vertices = data["vertices"].astype(np.float64)
            self.triangles = data["triangles"]
        corners = self.vertices[self.triangles]
        self.centroids = corners[:, :, :2].mean(axis=1)
        self.tree = cKDTree(self.centroids)
        self.reach = float(np.max(np.linalg.norm(corners[:, :, :2]-self.centroids[:, None], axis=2)))

    def elevation(self, x, y):
        """Height of the mesh surface at points (NaN off the ring, e.g. inside the 10 km core)."""
        xy = np.column_stack((np.ravel(x), np.ravel(y))).astype(np.float64)
        result = np.full(len(xy), np.nan)
        todo = np.arange(len(xy))
        for k in (4, 16, 64):
            if not len(todo):
                break
            _, near = self.tree.query(xy[todo], k=k, distance_upper_bound=self.reach*1.01)
            near = np.atleast_2d(near)
            found = np.zeros(len(todo), bool)
            for j in range(near.shape[1]):
                tri = near[:, j]
                ok = (tri < len(self.triangles)) & ~found
                if not ok.any():
                    continue
                a, b, c = (self.vertices[self.triangles[tri[ok], i]] for i in range(3))
                p = xy[todo[ok]]
                d = (b[:, 1]-c[:, 1])*(a[:, 0]-c[:, 0])+(c[:, 0]-b[:, 0])*(a[:, 1]-c[:, 1])
                w0 = ((b[:, 1]-c[:, 1])*(p[:, 0]-c[:, 0])+(c[:, 0]-b[:, 0])*(p[:, 1]-c[:, 1]))/d
                w1 = ((c[:, 1]-a[:, 1])*(p[:, 0]-c[:, 0])+(a[:, 0]-c[:, 0])*(p[:, 1]-c[:, 1]))/d
                w2 = 1-w0-w1
                inside = (w0 >= -1e-9) & (w1 >= -1e-9) & (w2 >= -1e-9)
                idx = np.flatnonzero(ok)[inside]
                result[todo[idx]] = (w0*a[:, 2]+w1*b[:, 2]+w2*c[:, 2])[inside]
                found[idx] = True
            todo = todo[~found]
        return result.reshape(np.shape(x))
