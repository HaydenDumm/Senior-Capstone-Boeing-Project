"""Prepare terrain-fitted OSM draft taxiway/apron surfaces for an airfield's Blender scene.

Run with QGIS Python after prepare_terrain.py:  python-qgis prepare_taxiways.py <ICAO>
Reads the OSM staging layers in _working/OSM/<ICAO>/ (read only). Drafts remain unverified.
Writes _working/terrain/<ICAO>/<ICAO>_taxiways_blender.json and _taxiways_summary.json.
"""
import json
import sys
from pathlib import Path

from shapely.ops import unary_union

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from airfield import ROOT, parse_args  # noqa: E402
from terrain_mesh import TerrainMesh, line_parts, polygon_parts  # noqa: E402

args, field = parse_args(__doc__)
terrain = TerrainMesh(field)
domain = terrain.domain


def osm(kind):
    return list(terrain.features(field.osm / f"{field.icao}_OSM_{kind}.gpkg", ROOT))


runways = unary_union([geom for _,geom in terrain.features(field.vectors / f"{field.icao}_Runways.gpkg", ROOT)])
apron_source = osm("Aprons")
taxi_source = osm("Taxiway_Draft_Polygons")
centre_source = osm("Taxiway_Centerlines")
boundary_source = osm("Aerodrome_Boundary")
skipped = 0

# Aprons claim pavement first, then taxiways; neither overlaps a runway or each other.
covered = runways
surfaces = {"aprons":[], "taxiways":[]}
geometries = {"aprons":[], "taxiways":[]}
for key, source in (("aprons", apron_source), ("taxiways", taxi_source)):
    for record,geom in source:
        pavement = geom.intersection(domain).difference(covered)
        if pavement.area < 1:
            skipped += 1
            print("Skipping", record["source_file"], record["source_fid"], "- already covered by other pavement", flush=True)
            continue
        assert pavement.intersection(covered).area < 0.001
        surfaces[key].append({**record,**terrain.drape(pavement,0.10)})
        geometries[key].append(pavement)
        covered = covered.union(pavement)
paving = unary_union(geometries["aprons"]+geometries["taxiways"])

centrelines = []
guide_shapes = []
for record,line in centre_source:
    clipped = line.intersection(domain)
    centrelines.append({**record,"paths":[terrain.densify(part,0.18) for part in line_parts(clipped)]})
    guide_shapes.append(clipped.buffer(0.09).intersection(paving))
guides = unary_union(guide_shapes)
assert guides.difference(paving).area < 0.001
guide_geometry = {**terrain.drape(guides,0.115),"lift":0.115} if guides.area > 0 else None   # 1.5 cm above the pavement
boundaries = []
for record,geom in boundary_source:
    paths = []
    for poly in polygon_parts(geom.intersection(domain)):
        paths.append(terrain.densify(poly.exterior,0.5))
        paths.extend(terrain.densify(ring,0.5) for ring in poly.interiors)
    boundaries.append({**record,"paths":paths})
stats = {"draft_taxiway_polygons":len(surfaces["taxiways"]),"apron_polygons":len(surfaces["aprons"]),
         "centerline_features":len(centrelines),"boundary_features":len(boundaries),
         "skipped_fully_covered":skipped,
         "taxiway_area_m2":sum(p.area for p in geometries["taxiways"]),
         "apron_area_m2":sum(p.area for p in geometries["aprons"]),
         "pavement_triangles":sum(len(p["faces"]) for p in surfaces["taxiways"]+surfaces["aprons"]),
         "all_drafts_unverified":True,"centerline_guides_are_nominal":True,
         "runway_overlap_m2":paving.intersection(runways).area,
         "taxiway_apron_overlap_m2":unary_union(geometries["taxiways"]).intersection(unary_union(geometries["aprons"])).area}
output = {"crs":"EPSG:32615","origin_easting":int(terrain.origin[0]),"origin_northing":int(terrain.origin[1]),
          "origin_elevation":terrain.meta["origin_elevation"],"stats":stats,**surfaces,
          "centrelines":centrelines,"boundaries":boundaries,"centerline_guides":guide_geometry}
field.working("taxiways_blender.json").write_text(json.dumps(output,separators=(",",":")),encoding="utf-8")
field.working("taxiways_summary.json").write_text(json.dumps(stats,indent=2),encoding="utf-8")
print(json.dumps(stats,indent=2),flush=True)
