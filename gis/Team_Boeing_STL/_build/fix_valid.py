"""Repair any polygon left invalid by the reprojection to WGS 84 (buffer(0) in place). usage: fix_valid.py FILE LAYER"""
import sys, geopandas as gpd
f, lay = sys.argv[1:3]
s = gpd.read_file(f); a0 = s.to_crs(32615).area.sum(); rows = []
for _, r in s.iterrows():
    g = r.geometry if r.geometry.is_valid else r.geometry.buffer(0)
    for q in (list(g.geoms) if g.geom_type == "MultiPolygon" else [g]):
        d = r.to_dict(); d["geometry"] = q; rows.append(d)
o = gpd.GeoDataFrame(rows, geometry="geometry", crs=s.crs)
o.to_file(f, layer=lay, driver="GPKG", geometry_type="Polygon")
print(f"fixed {(~s.is_valid).sum()} | features {len(o)} | area change {o.to_crs(32615).area.sum() - a0:.1f} m2 | all valid {o.is_valid.all()}")
