"""
BlenderGIS imports Shapefile (not GeoPackage). This exports every deliverable GeoPackage to
    Team_Boeing_STL/_working/blender_shp/<ICAO>/<layer>.shp
re-projected to UTM 15N (EPSG:32615, metres) so BlenderGIS can place everything in one scene CRS.
The .gpkg files (WGS 84) remain the Boeing deliverable; these shapefiles are a working copy for Blender.

Run in the QGIS Python console, or:  python3 export_for_blender.py <Team_Boeing_STL dir>
"""
import sys
from pathlib import Path
from osgeo import gdal, ogr

gdal.UseExceptions()
ogr.UseExceptions()
try:
    from qgis.core import QgsProject
    _p = QgsProject.instance().fileName()
except Exception:
    _p = ""
ROOT = Path(sys.argv[1]) if len(sys.argv) > 1 and Path(sys.argv[1]).is_dir() else \
    (Path(_p).parent if _p else Path(__file__).resolve().parents[2])
AF = ROOT / "St_Louis" / "Data" / "Culture" / "Airfields_Boeing"  # <ICAO>/Vectors/*.gpkg
OUT = ROOT / "_working" / "blender_shp"

n = 0
for gpkg in sorted(AF.glob("*/Vectors/*.gpkg")):
    ds = ogr.Open(str(gpkg))
    if ds.GetLayer(0).GetFeatureCount() == 0:
        continue  # nothing to model yet
    icao = gpkg.parent.parent.name
    dst = OUT / icao / (gpkg.stem + ".shp")
    dst.parent.mkdir(parents=True, exist_ok=True)
    gdal.VectorTranslate(str(dst), str(gpkg), format="ESRI Shapefile", dstSRS="EPSG:32615",
                         accessMode="overwrite", layerCreationOptions=["ENCODING=UTF-8"])
    n += 1
print(f"exported {n} layers to {OUT}")
