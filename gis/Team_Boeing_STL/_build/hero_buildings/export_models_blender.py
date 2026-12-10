"""Export an airfield's detailed building models (build_hero_assets_blender.py) to the delivery as glTF (.glb).

Run: blender --background --factory-startup --python export_models_blender.py -- <ICAO>
Writes St_Louis/Data/Culture/Airfields_Boeing/<ICAO>/Models/<slug>__<osm id>.glb, one file per building, and
<ICAO>_models.csv giving each one's place in the world. A .glb opens in Windows 3D Viewer, web browsers and most
simulation tools, without Blender. The Blender materials are procedural, so for export each one becomes a plain
material: its colour, and its texture (if it has one) tinted the way the Blender material tints it, at 512 px.
Model frame: origin at the footprint centre on the building's floor; glTF axes (+Y up); the model's +X axis points
at the main door or entrance. The CSV gives longitude/latitude (WGS 84) of the origin, its elevation (metres NAVD88)
and heading_deg, the compass bearing of the model's +X axis.
"""
import csv
import json
import math
import sys
from pathlib import Path

import bpy
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from airfield import PROJECT, parse_args  # noqa: E402

args, field = parse_args(__doc__)
ASSETS = PROJECT / "blender/assets" / field.icao
OUT = field.models
OUT.mkdir(parents=True, exist_ok=True)
meta = json.loads(field.working("terrain_metadata.json").read_text(encoding="utf-8"))
SIZE = 512


def utm_to_lonlat(easting, northing, zone=15):
    """WGS 84 UTM (northern hemisphere) to longitude/latitude in degrees (Snyder's series, sub-centimetre here)."""
    a, f, k0 = 6378137.0, 1/298.257223563, 0.9996
    e2 = f*(2-f)
    ep2 = e2/(1-e2)
    x, m = easting-500000.0, northing/k0
    mu = m/(a*(1-e2/4-3*e2**2/64-5*e2**3/256))
    e1 = (1-math.sqrt(1-e2))/(1+math.sqrt(1-e2))
    phi1 = (mu+(3*e1/2-27*e1**3/32)*math.sin(2*mu)+(21*e1**2/16-55*e1**4/32)*math.sin(4*mu)
            + (151*e1**3/96)*math.sin(6*mu)+(1097*e1**4/512)*math.sin(8*mu))
    n1 = a/math.sqrt(1-e2*math.sin(phi1)**2)
    t1, c1 = math.tan(phi1)**2, ep2*math.cos(phi1)**2
    r1 = a*(1-e2)/(1-e2*math.sin(phi1)**2)**1.5
    d = x/(n1*k0)
    lat = phi1-(n1*math.tan(phi1)/r1)*(d**2/2-(5+3*t1+10*c1-4*c1**2-9*ep2)*d**4/24
                                       + (61+90*t1+298*c1+45*t1**2-252*ep2-3*c1**2)*d**6/720)
    lon = (d-(1+2*t1+c1)*d**3/6+(5-2*c1+28*t1-3*c1**2+8*ep2+24*t1**2)*d**5/120)/math.cos(phi1)
    return math.degrees(lon)+(zone-1)*6-180+3, math.degrees(lat)


def srgb_to_linear(c):
    return np.where(c <= 0.04045, c/12.92, ((c+0.055)/1.055)**2.4)


def linear_to_srgb(c):
    return np.where(c <= 0.0031308, c*12.92, 1.055*np.power(np.clip(c, 0, None), 1/2.4)-0.055)


def simplify(mat):
    """Replace a hero material's nodes with an export-friendly Principled BSDF (colour, tinted texture, roughness)."""
    nodes = mat.node_tree.nodes
    shader = next((n for n in nodes if n.type == "BSDF_PRINCIPLED"), None)
    image = next((n.image for n in nodes if n.type == "TEX_IMAGE" and n.image and
                  n.image.colorspace_settings.name == "sRGB"), None)
    tint = next((tuple(n.inputs["Color2"].default_value)[:3] for n in nodes
                 if n.type == "MIX_RGB" and n.blend_type == "MULTIPLY"), None)
    roughness = shader.inputs["Roughness"].default_value if shader else 0.7
    metallic = shader.inputs["Metallic"].default_value if shader else 0.0
    emission = shader.inputs["Emission Strength"].default_value if shader else 0.0
    colour = tuple(mat.diffuse_color)[:3]
    nodes.clear()
    out = nodes.new("ShaderNodeOutputMaterial")
    bsdf = nodes.new("ShaderNodeBsdfPrincipled")
    mat.node_tree.links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])
    bsdf.inputs["Base Color"].default_value = (*colour, 1)
    bsdf.inputs["Roughness"].default_value = roughness
    bsdf.inputs["Metallic"].default_value = min(metallic, 0.5)
    if emission:
        bsdf.inputs["Emission Color"].default_value = (*colour, 1)
        bsdf.inputs["Emission Strength"].default_value = emission
    if image is not None and tint is not None:
        baked = image.copy()
        baked.name = f"{mat.name}.png"
        baked.scale(SIZE, SIZE)
        pixels = np.empty(SIZE*SIZE*4, dtype=np.float32)
        baked.pixels.foreach_get(pixels)
        pixels = pixels.reshape(-1, 4)
        pixels[:, :3] = linear_to_srgb(np.clip(srgb_to_linear(pixels[:, :3])*np.asarray(tint), 0, 1))
        baked.pixels.foreach_set(pixels.ravel())
        baked.update()
        baked.pack()
        node = nodes.new("ShaderNodeTexImage")
        node.image = baked
        mat.node_tree.links.new(node.outputs["Color"], bsdf.inputs["Base Color"])


SPECS = {s["slug"]: s for s in json.loads((Path(__file__).resolve().parent / "hero_buildings.json").read_text(
    encoding="utf-8")).get(field.icao, [])}
rows = []
for old in OUT.glob("*.glb"):
    old.unlink()
for asset in sorted(ASSETS.glob("*.blend")):
    bpy.ops.wm.open_mainfile(filepath=str(asset))
    for mat in list(bpy.data.materials):
        if mat.use_nodes and not mat.get("baked_atlas") and not mat.library:   # baked atlases export as they are
            simplify(mat)
    for collection in bpy.data.collections:
        if "placement" not in collection or collection.library:   # linked neighbours belong to their own files
            continue
        x, y, floor, heading = collection["placement"]
        osm_id = collection["osm_id"]
        name = f"{asset.stem}__{osm_id.replace('/', '_')}"
        bpy.ops.object.select_all(action="DESELECT")
        objects = [o for o in collection.all_objects if o.type == "MESH" and len(o.data.polygons)]
        objects.sort(key=lambda o: -len(o.data.polygons))
        for obj in objects:
            obj.select_set(True)
        bpy.context.view_layer.objects.active = objects[0]
        path = OUT / f"{name}.glb"
        bpy.ops.export_scene.gltf(filepath=str(path), export_format="GLB", use_selection=True,
                                  export_image_format="JPEG", export_apply=True)
        lon, lat = utm_to_lonlat(meta["origin_easting"]+x, meta["origin_northing"]+y)
        mesh = objects[0]
        spec = SPECS.get(asset.stem, {})
        rows.append({"file": path.name, "building": spec.get("name") or mesh.name.split(" [")[0], "osm_id": osm_id,
                     "tier": collection.get("tier", spec.get("tier", "")), "longitude": round(lon, 7), "latitude": round(lat, 7),
                     "elevation_m_navd88": round(meta["origin_elevation"]+floor, 2),
                     "heading_deg": round((90-math.degrees(heading)) % 360, 2),
                     "triangles": sum(len(p.vertices)-2 for o in objects for p in o.data.polygons),
                     "size_kb": round(path.stat().st_size/1024)})
        print("EXPORTED", path.name, rows[-1]["triangles"], "triangles", rows[-1]["size_kb"], "KB", flush=True)
table = OUT / f"{field.icao}_models.csv"
with table.open("w", newline="", encoding="utf-8") as f:
    writer = csv.DictWriter(f, fieldnames=list(rows[0]))
    writer.writeheader()
    writer.writerows(rows)
print("WROTE", table, len(rows), "models", flush=True)
