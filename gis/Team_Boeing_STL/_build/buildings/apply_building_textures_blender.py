"""Give every building in an airfield scene textured walls and roofs (CC0 ambientCG materials), in place.

Run: blender --background blender/<ICAO>/<ICAO>.blend --python apply_building_textures_blender.py -- <ICAO> [--preview DIR]
Picks a wall/roof material pair from the building type (OSM tag or aeroway class), footprint and height:
  terminals and towers: glass curtain wall; hangars: corrugated steel walls and roof;
  warehouses/industrial: steel panels; offices/commercial/civic: window facades; houses: siding and roof tiles.
Walls get UVs in metres (u along the wall, v up from the floor) so facade floors line up; roofs use plan metres.
Textures are referenced from blender/textures/ambientcg (relative paths), not packed.
Re-run after building heights change: it recomputes every UV. Backs the .blend up first.
"""
import hashlib
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path

import bpy
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from airfield import PROJECT, parse_args  # noqa: E402

args, field = parse_args(__doc__, lambda p: p.add_argument("--preview", help="Render the scene cameras into this folder"))
path = Path(bpy.data.filepath)
assert path.name == f"{field.icao}.blend", f"Open blender/{field.icao}/{field.icao}.blend, not {path.name}"
LIBRARY = PROJECT / "blender/textures/ambientcg"
# ambientCG id -> real-world size of one texture tile in metres (listed size, or measured by eye from the map)
TEXTURES = {"Facade001":24.0, "Facade006":28.0, "Facade018A":13.0, "Facade019A":13.0, "CorrugatedSteel005":3.0,
            "CorrugatedSteel007A":4.0, "RoofingTiles013A":2.9, "WoodSiding008":2.5, "Gravel023":2.0, "Concrete034":1.1}
STYLES = {  # style -> (wall texture, roof texture)
    "glass":("Facade001","Gravel023"), "tower":("Facade001","Concrete034"), "hangar":("CorrugatedSteel005","CorrugatedSteel005"),
    "warehouse":("CorrugatedSteel005","Gravel023"), "industrial":("CorrugatedSteel007A","Gravel023"),
    "parking":("Concrete034","Concrete034"), "office":("Facade006","Gravel023"),
    "brick":("Facade018A","Gravel023"), "commercial":("Facade019A","Concrete034"),
    "house":("WoodSiding008","RoofingTiles013A")}
HOUSES = {"house","detached","semidetached_house","terrace","residential","bungalow","garage","garages","shed","hut",
          "carport","cabin","farm"}
INDUSTRIAL = {"industrial","warehouse","manufacture","storage_tank","service","transportation","barn","farm_auxiliary"}
COMMERCIAL = {"commercial","retail","office","apartments","hotel","school","university","college","hospital","public",
              "government","civic","church","dormitory","kindergarten","fire_station"}

original_time = path.stat().st_mtime_ns
backup = path.parent / "backups" / f"{field.icao}_before_textures_{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}.blend"
backup.parent.mkdir(exist_ok=True)
assert not backup.exists()
shutil.copy2(path, backup)


def image(file):
    loaded = bpy.data.images.load(str(file), check_existing=True)
    loaded.filepath = bpy.path.relpath(str(file))
    return loaded


def material(texture):
    name = f"CC0 {texture}"
    existing = bpy.data.materials.get(name)
    if existing:
        bpy.data.materials.remove(existing)  # rebuild so changes to this script take effect
    folder = LIBRARY / texture
    # No metalness maps: metallic facades only reflect the dim sky fill and render nearly black.
    maps = {kind:next(folder.glob(f"*_{kind}.jpg"), None) for kind in ("Color","NormalGL","Roughness")}
    mat = bpy.data.materials.new(name)
    mat.use_nodes = True
    nodes, links = mat.node_tree.nodes, mat.node_tree.links
    shader = nodes.get("Principled BSDF")
    uv = nodes.new("ShaderNodeUVMap")
    uv.uv_map = "Building metres"
    for kind, file in maps.items():
        if file is None:
            continue
        node = nodes.new("ShaderNodeTexImage")
        node.image = image(file)
        links.new(uv.outputs["UV"], node.inputs["Vector"])
        if kind == "Color":
            links.new(node.outputs["Color"], shader.inputs["Base Color"])
            continue
        node.image.colorspace_settings.name = "Non-Color"
        if kind == "NormalGL":
            normal = nodes.new("ShaderNodeNormalMap")
            normal.uv_map = "Building metres"
            links.new(node.outputs["Color"], normal.inputs["Color"])
            links.new(normal.outputs["Normal"], shader.inputs["Normal"])
        else:
            links.new(node.outputs["Color"], shader.inputs["Roughness"])
    mat["source"] = f"ambientCG {texture} (CC0 1.0): https://ambientcg.com/view?id={texture}"
    mat["tile_metres"] = TEXTURES[texture]
    return mat


def style(obj):
    kind = str(obj.get("building_type") or "").lower()
    walls = " ".join(m.name for m in obj.data.materials if m).lower()
    label = obj.name.lower()
    area = float(obj.get("footprint_area_m2", 0) or 0)
    height = float(obj.get("height_metres", 8) or 8)
    pick = int(hashlib.md5(str(obj.get("osm_id", obj.name)).encode()).hexdigest()[:4], 16)
    if obj.get("is_tower") or kind == "tower":
        return "tower"
    if kind in ("parking","garage_parking") or "garage" in label or "parking" in label:
        return "parking"
    if kind in ("terminal","tower") or "terminal" in label or "concourse" in label or "control tower" in label \
            or "terminal walls" in walls:
        return "glass"
    if kind == "hangar" or "hangar" in label or "hangar walls" in walls:
        return "hangar"
    if obj.get("category") == "airport" and kind in ("yes","") and area > 400:
        return "hangar"  # untyped large buildings on the airfield are almost always hangars/FBOs
    if kind in HOUSES or (kind in ("yes","") and area < 250 and height <= 9):
        return "house"
    if kind in INDUSTRIAL or (kind in ("yes","") and area > 3000):
        if height > 15:
            return "office"  # big and tall untyped buildings are hotels and offices, not warehouses
        return "industrial" if area < 1500 else "warehouse"
    if kind in COMMERCIAL or kind in ("yes",""):
        if height > 18:
            return "office"
        return "brick" if pick % 2 else "commercial"
    return "commercial"


def texture(obj, wall, roof):
    mesh = obj.data
    mesh.materials.clear()
    mesh.materials.append(wall)
    mesh.materials.append(roof)
    normals = np.empty(len(mesh.polygons)*3)
    mesh.polygons.foreach_get("normal", normals)
    normals = normals.reshape(-1, 3)
    is_roof = normals[:,2] > 0.5
    mesh.polygons.foreach_set("material_index", is_roof.astype(np.int32))
    layer = mesh.uv_layers.get("Building metres") or mesh.uv_layers.new(name="Building metres")
    mesh.uv_layers.active = layer
    coords = np.empty(len(mesh.vertices)*3)
    mesh.vertices.foreach_get("co", coords)
    coords = coords.reshape(-1, 3)
    loop_vertex = np.empty(len(mesh.loops), dtype=np.int32)
    mesh.loops.foreach_get("vertex_index", loop_vertex)
    loop_total = np.empty(len(mesh.polygons), dtype=np.int32)
    mesh.polygons.foreach_get("loop_total", loop_total)
    loop_polygon = np.repeat(np.arange(len(mesh.polygons)), loop_total)
    points = coords[loop_vertex]
    # Wall direction: horizontal unit vector along each vertical face (perpendicular to its normal).
    along = np.column_stack((-normals[:,1], normals[:,0]))
    length = np.linalg.norm(along, axis=1, keepdims=True)
    along = np.where(length > 1e-6, along/np.maximum(length, 1e-6), [1.0, 0.0])
    wall_tile, roof_tile = wall["tile_metres"], roof["tile_metres"]
    face_roof = is_roof[loop_polygon] | (normals[loop_polygon,2] < -0.5)
    u_wall = np.sum(points[:,:2]*along[loop_polygon], axis=1)/wall_tile
    v_wall = points[:,2]/wall_tile
    uv = np.where(face_roof[:,None], points[:,:2]/roof_tile, np.column_stack((u_wall, v_wall)))
    layer.data.foreach_set("uv", uv.astype(np.float32).ravel())


materials = {texture:material(texture) for texture in TEXTURES}
counts = {}
for obj in bpy.data.objects:
    # Buildings are the meshes with a height; aprons also carry an osm_id but are pavement.
    if obj.type != "MESH" or not obj.get("osm_id") or obj.get("height_metres") is None:
        continue
    if obj.get("model"):
        continue  # apply_building_models_blender.py owns its materials and UVs; it reads the style set here
    chosen = style(obj)
    wall, roof = (materials[t] for t in STYLES[chosen])
    texture(obj, wall, roof)
    obj["texture_style"] = chosen
    counts[chosen] = counts.get(chosen, 0)+1
for old in [m for m in bpy.data.materials if m.users == 0 and m.name.startswith("Buildings")]:
    bpy.data.materials.remove(old)  # only the flat placeholder building colours this replaced

note = bpy.data.texts.get(f"{field.icao} building textures - CC0") or bpy.data.texts.new(f"{field.icao} building textures - CC0")
note.clear()
note.write(
    "Building walls and roofs use CC0 1.0 textures from ambientCG (https://ambientcg.com), stored in blender/textures/ambientcg.\n"
    "CC0: free for any use including commercial delivery; no attribution required.\n"
    f"Styles chosen from OSM building type, footprint and height: {counts}.\n"
    "UV map 'Building metres': walls u = metres along the wall, v = metres above the floor; roofs = plan metres.\n"
    "Re-run apply_building_textures_blender.py after heights change.\n"
    f"Backup of the previous file: {backup.name}\n"
)
if path.stat().st_mtime_ns != original_time:
    raise RuntimeError("The .blend changed while updating; refusing to overwrite another edit")
bpy.ops.wm.save_as_mainfile(filepath=str(path), relative_remap=True)
print("SAVED", path, "BACKUP", backup, "STYLES", counts, flush=True)
if args.preview:
    scene = bpy.context.scene
    Path(args.preview).mkdir(parents=True, exist_ok=True)
    for cam in [o for o in bpy.data.objects if o.type == "CAMERA" and ("detail" in o.name)][:2]:
        scene.camera = cam
        scene.render.filepath = str(Path(args.preview) / f"{field.icao}_textures_{cam.name.replace(' ', '_')}.png")
        bpy.ops.render.render(write_still=True)
        print("PREVIEW", scene.render.filepath, flush=True)
