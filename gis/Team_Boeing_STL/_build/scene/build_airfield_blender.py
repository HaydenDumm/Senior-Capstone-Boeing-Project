"""Build an airfield's main Blender scene from the prepared working files.

Run: blender --background blender/<ICAO>/<ICAO>.blend --python build_airfield_blender.py -- <ICAO> [--preview DIR]
Needs prepare_terrain.py, prepare_scene.py and prepare_taxiways.py to have run first.
Fills the file's 00_REFERENCE ... 07_LIGHTING collections with terrain, runways, paint, buildings, taxiways,
aprons and daylight. Backs the .blend up first and refuses to run on a scene that already has terrain.
--preview renders overview PNGs into DIR.
"""
import json
import math
import re
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path

import bmesh
import bpy
import numpy as np
from mathutils import Vector
from mathutils.bvhtree import BVHTree

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from airfield import UNPAVED, parse_args  # noqa: E402

args, field = parse_args(__doc__, lambda p: p.add_argument("--preview", help="Render overview PNGs into this folder"))
icao = field.icao
path = Path(bpy.data.filepath)
assert path.name == f"{icao}.blend", f"Open blender/{icao}/{icao}.blend, not {path.name}"
meta = json.loads(field.working("terrain_metadata.json").read_text(encoding="utf-8"))
additions = json.loads(field.working("scene_additions.json").read_text(encoding="utf-8"))
pavement = json.loads(field.working("taxiways_blender.json").read_text(encoding="utf-8"))
with np.load(field.working("mesh_triangles.npz")) as data:
    terrain_vertices = data["vertices"]
    terrain_faces = data["triangles"]
assert pavement["origin_easting"] == meta["origin_easting"] and pavement["origin_northing"] == meta["origin_northing"]
scene = bpy.context.scene
terrain_name = f"{icao}_Terrain_10km"
if bpy.data.objects.get(terrain_name):
    raise RuntimeError("Scene already contains terrain; start from the empty template or a backup")
original_time = path.stat().st_mtime_ns
backup = path.parent / "backups" / f"{icao}_before_build_{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}.blend"
backup.parent.mkdir(exist_ok=True)
assert not backup.exists()
shutil.copy2(path, backup)


def airport_root():
    # The templates nest 00_REFERENCE ... 10_MISC under one collection per airport (1H0's was still named KSTL).
    for top in scene.collection.children:
        if "00_REFERENCE" in top.children:
            top.name = icao
            return top
    root = bpy.data.collections.get(icao) or bpy.data.collections.new(icao)
    if root.name not in scene.collection.children:
        scene.collection.children.link(root)
    return root


root = airport_root()


def collection(name, parent=None):
    result = bpy.data.collections.get(name)
    if result is None:
        result = bpy.data.collections.new(name)
        (parent or root).children.link(result)
    return result


reference = collection("00_REFERENCE")
terrain_collection = collection("01_TERRAIN")
runway_collection = collection("02_RUNWAYS")
taxiway_parent = collection("03_TAXIWAYS")
marking_collection = collection("04_MARKINGS")
airport_collection = collection("05_AIRPORT_BUILDINGS")
surrounding_collection = collection("06_RESIDENTIAL_BUILDINGS")
lighting = collection("07_LIGHTING")


def material(name, colour, roughness=0.9):
    result = bpy.data.materials.new(name)
    result.diffuse_color = (*colour,1)
    result.use_nodes = True
    shader = result.node_tree.nodes.get("Principled BSDF")
    shader.inputs["Base Color"].default_value = (*colour,1)
    shader.inputs["Roughness"].default_value = roughness
    return result


# ---- Terrain and georeferencing
mesh = bpy.data.meshes.new(f"{icao}_Terrain_20m_Mesh")
mesh.from_pydata(terrain_vertices.tolist(), [], terrain_faces.tolist())
mesh.update()
mesh.polygons.foreach_set("use_smooth", np.ones(len(mesh.polygons), dtype=bool))
terrain = bpy.data.objects.new(terrain_name, mesh)
terrain_collection.objects.link(terrain)
terrain.data.materials.append(material("Terrain - basic grass", (0.24,0.32,0.13), 0.95))
terrain["dem_spacing_metres"] = 10
terrain["mesh_spacing_metres"] = 20
terrain["source_dem"] = meta["source_files"][0]
terrain["description"] = "USGS bare-earth terrain, triangulated exactly as the draped pavement. Simple grass material; no aerial imagery."
assert min(p.normal.z for p in mesh.polygons) > 0
for key in ("crs","origin_easting","origin_northing","origin_elevation","vertical_datum"):
    scene["terrain_"+key] = meta[key]
scene["terrain_coordinates"] = "X=easting-origin_easting; Y=northing-origin_northing; Z=elevation-origin_elevation"
scene["terrain_vertical_exaggeration"] = 1.0
# BlenderGIS georeferencing properties use the same horizontal offset.
scene["SRID"] = "EPSG:32615"
scene["crs x"] = meta["origin_easting"]
scene["crs y"] = meta["origin_northing"]
scene.unit_settings.system = "METRIC"
scene.unit_settings.scale_length = 1.0
origin = bpy.data.objects.new(f"{icao} coordinate origin", None)
origin.empty_display_type = "PLAIN_AXES"
origin.empty_display_size = 100
reference.objects.link(origin)
origin.hide_render = True
for key in ("easting","northing","elevation"):
    origin[key] = meta["origin_"+key]


def reference_curve(name, paths, target, width, mat=None):
    curve = bpy.data.curves.new(name+" curve","CURVE")
    curve.dimensions = "3D"
    curve.resolution_u = 1
    curve.bevel_depth = width
    curve.bevel_resolution = 0
    for points, cyclic in paths:
        spline = curve.splines.new("POLY")
        spline.points.add(len(points)-1)
        spline.points.foreach_set("co",np.column_stack((points,np.ones(len(points)))).astype(np.float32).ravel())
        spline.use_cyclic_u = cyclic
    obj = bpy.data.objects.new(name,curve)
    target.objects.link(obj)
    if mat:
        curve.materials.append(mat)
    obj.hide_render = True
    obj.hide_set(True)
    obj["reference_only"] = True
    obj["verified"] = 0
    return obj


outline = material("Runway reference - yellow", (1.0,0.72,0.08))
for runway in meta["runways"]:
    reference_curve("Runway "+runway["name"]+" reference", [(runway["points"],True)], reference, 1.5, outline)

# ---- Pavement materials. Concrete uses metre-based UVs; every texture is procedural and embedded.
concrete = material("Runway - weathered concrete (procedural)", (0.36,0.35,0.32))
concrete["description"] = "Procedural concrete: 5 m slab joints, broad weathering and fine roughness. No external image texture."
nodes, links = concrete.node_tree.nodes, concrete.node_tree.links
shader = nodes.get("Principled BSDF")
coordinates = nodes.new("ShaderNodeTexCoord")
weather = nodes.new("ShaderNodeTexNoise")
weather.inputs["Scale"].default_value = 0.18
weather.inputs["Detail"].default_value = 3
links.new(coordinates.outputs["UV"],weather.inputs["Vector"])
ramp = nodes.new("ShaderNodeValToRGB")
ramp.color_ramp.elements[0].position = 0.15
ramp.color_ramp.elements[0].color = (0.25,0.245,0.225,1)
ramp.color_ramp.elements[1].position = 0.85
ramp.color_ramp.elements[1].color = (0.43,0.42,0.385,1)
links.new(weather.outputs["Fac"],ramp.inputs["Fac"])
split = nodes.new("ShaderNodeSeparateXYZ")
links.new(coordinates.outputs["UV"],split.inputs["Vector"])
joints = []
for axis in ("X","Y"):
    modulo = nodes.new("ShaderNodeMath")
    modulo.operation = "FLOORED_MODULO"
    modulo.inputs[1].default_value = 5
    links.new(split.outputs[axis],modulo.inputs[0])
    less = nodes.new("ShaderNodeMath")
    less.operation = "LESS_THAN"
    less.inputs[1].default_value = 0.025
    links.new(modulo.outputs[0],less.inputs[0])
    joints.append(less)
maximum = nodes.new("ShaderNodeMath")
maximum.operation = "MAXIMUM"
for i,node in enumerate(joints):
    links.new(node.outputs[0],maximum.inputs[i])
mix = nodes.new("ShaderNodeMixRGB")
mix.blend_type = "MIX"
links.new(maximum.outputs[0],mix.inputs[0])
links.new(ramp.outputs["Color"],mix.inputs[1])
mix.inputs[2].default_value = (0.10,0.10,0.095,1)
links.new(mix.outputs["Color"],shader.inputs["Base Color"])
grain = nodes.new("ShaderNodeTexNoise")
grain.inputs["Scale"].default_value = 50
grain.inputs["Detail"].default_value = 2
links.new(coordinates.outputs["UV"],grain.inputs["Vector"])
bump = nodes.new("ShaderNodeBump")
bump.inputs["Strength"].default_value = 0.22
bump.inputs["Distance"].default_value = 0.008
links.new(grain.outputs["Fac"],bump.inputs["Height"])
links.new(bump.outputs["Normal"],shader.inputs["Normal"])


def pavement_material(name, low, high):
    mat = concrete.copy()
    mat.name = name
    mat.diffuse_color = (*((np.asarray(low)+np.asarray(high))/2),1)
    colour_ramp = next(node for node in mat.node_tree.nodes if node.type=="VALTORGB")
    colour_ramp.color_ramp.elements[0].color = (*low,1)
    colour_ramp.color_ramp.elements[1].color = (*high,1)
    return mat


asphalt = pavement_material("Runway - asphalt (procedural)",(0.11,0.11,0.105),(0.20,0.20,0.19))
turf = material("Runway - mowed turf",(0.30,0.40,0.15),0.95)
turf["description"] = "Plain mowed-grass colour for unpaved runways; no paint."
taxi_material = pavement_material("Taxiway - draft concrete",(0.22,0.215,0.195),(0.38,0.37,0.335))
apron_material = pavement_material("Apron - draft concrete",(0.28,0.27,0.25),(0.46,0.445,0.41))
for mat in (taxi_material, apron_material):
    mat["description"] = "Embedded procedural concrete for initial OSM draft pavement; confirm materials against imagery."
paint = material("Runway - white pavement paint",(0.87,0.86,0.81))
yellow = material("Runway - yellow pavement paint",(0.80,0.59,0.04))
guide_paint = material("Taxiway - yellow centerline guide paint",(0.80,0.59,0.04))


def surface(name, record, target, mat, uv=None):
    # Thin ribbons can produce sub-millimetre slivers; drop them at Blender's float32 precision.
    coords = np.asarray(record["vertices"],dtype=np.float32)
    triangles = np.asarray(record["faces"],dtype=np.int32)
    points = coords[triangles,:2].astype(np.float64)
    ab,ac = points[:,1]-points[:,0],points[:,2]-points[:,0]
    valid = (ab[:,0]*ac[:,1]-ab[:,1]*ac[:,0])>0.0001
    assert np.any(valid), name
    mesh = bpy.data.meshes.new(name+" mesh")
    mesh.from_pydata(coords.tolist(),[],triangles[valid].tolist())
    mesh.update()
    assert min(p.normal.z for p in mesh.polygons)>0, name
    obj = bpy.data.objects.new(name,mesh)
    target.objects.link(obj)
    mesh.materials.append(mat)
    layer = mesh.uv_layers.new(name="Pavement metres")
    indices = np.empty(len(mesh.loops),dtype=np.int32)
    mesh.loops.foreach_get("vertex_index",indices)
    uv = coords[:,:2] if uv is None else uv
    layer.data.foreach_set("uv",np.asarray(uv,dtype=np.float32)[indices].ravel())
    obj["verified"] = 0
    obj["tiny_triangle_count_removed"] = int(np.count_nonzero(~valid))
    for key in ("source_file","source_fid"):
        if key in record:
            obj[key] = record[key]
    for key,value in record.get("attributes",{}).items():
        if value is not None:
            obj[key] = value
    return obj


# ---- Runways, paint and designation lettering
for runway in additions["runways"]:
    kind = runway["attributes"]["surface"]
    mat = turf if kind in UNPAVED else asphalt if kind.startswith("ASPH") else concrete
    xy = np.asarray(runway["vertices"])[:,:2]-runway["uv_origin"]
    uv = np.column_stack((xy@np.asarray(runway["axis"]),xy@np.asarray(runway["across"])))
    obj = surface("Runway "+runway["name"]+" pavement",runway,runway_collection,mat,uv)
    obj["placement_method"] = "FAA surveyed footprint intersected with terrain triangles; lift 0.10 m"
for index,marking in enumerate(additions["markings"]):
    attrs = marking["attributes"]
    obj = surface(f"{attrs['rwy_id']} {attrs['mark_type']} {index:03d}",marking,marking_collection,
                  yellow if attrs["color"]=="YELLOW" else paint)
    obj["paint_lift"] = marking.get("lift",0.14)   # metres above the terrain; apply_ground_textures_blender.py reads it
bvh = BVHTree.FromObject(terrain,bpy.context.evaluated_depsgraph_get())
for designation in additions["designations"]:
    attrs = designation["attributes"]
    numeral,letter = re.fullmatch(r"(\d+)([LRC]?)",attrs["end_id"]).groups()
    direction = Vector((*designation["direction"],0))
    labels = [(letter,0),(numeral,30)] if letter else [(attrs["text"],0)]
    for label,offset in labels:
        curve = bpy.data.curves.new("Runway designation "+label,"FONT")
        curve.body = label
        curve.align_x = "CENTER"
        curve.align_y = "CENTER"
        curve.resolution_u = 2
        text = bpy.data.objects.new("Runway "+attrs["end_id"]+" painted "+label,curve)
        marking_collection.objects.link(text)
        bpy.context.view_layer.update()
        lettering = bpy.data.meshes.new_from_object(text.evaluated_get(bpy.context.evaluated_depsgraph_get()))
        coords = np.asarray([tuple(v.co) for v in lettering.vertices])
        coords[:,:2] *= 18.288/(coords[:,1].max()-coords[:,1].min())  # 60 ft numerals
        coords[:,0] *= 0.65
        angle = math.atan2(-direction.x,direction.y)
        rotation = np.array([[math.cos(angle),-math.sin(angle)],[math.sin(angle),math.cos(angle)]])
        xy = coords[:,:2]@rotation.T+np.asarray(designation["xy"])+np.asarray(direction)[:2]*offset
        for vertex,point in zip(lettering.vertices,xy):
            hit,_,_,_ = bvh.ray_cast(Vector((float(point[0]),float(point[1]),1000)),Vector((0,0,-1)))
            assert hit is not None
            vertex.co = (float(point[0]),float(point[1]),hit.z+0.115)
        name = text.name
        bpy.data.objects.remove(text,do_unlink=True)
        bpy.data.curves.remove(curve)
        obj = bpy.data.objects.new(name,lettering)
        marking_collection.objects.link(obj)
        lettering.materials.append(paint)
        obj["method"] = "FAA designation point and runway direction; approximate generic lettering"
        obj["verified"] = 0
        obj["end_id"] = attrs["end_id"]
        obj["paint_lift"] = 0.115

# ---- Buildings: aeroway layer in 05, other OSM airport buildings in a subcollection, surroundings in 06
wall = material("Buildings - light walls",(0.57,0.52,0.44))
industrial = material("Buildings - hangar/industrial walls",(0.47,0.51,0.52))
roofs = [material("Buildings roof - "+name,colour) for name,colour in (
    ("slate",(0.21,0.23,0.25)),("brown",(0.29,0.24,0.20)),("grey",(0.35,0.35,0.33)),("brick",(0.36,0.24,0.19)))]
extra_airport = collection("Additional OSM airport buildings",airport_collection)
created = []
for index,building in enumerate(additions["buildings"]):
    mesh = bpy.data.meshes.new(f"OSM footprint {building['osm_id']} part {building['part']}")
    mesh.from_pydata(building["vertices"],[],building["faces"])
    mesh.update()
    if building["source_layer"] == "aero":
        target = airport_collection
    elif building["category"] == "airport":
        target = extra_airport
    else:
        tx,ty = building["tile"]
        target = collection(f"OSM neighborhood E{tx:+d} N{ty:+d}",surrounding_collection)
    height_label = "estimated" if building["height_is_placeholder"] else "OSM height"
    obj = bpy.data.objects.new(f"{building['name']} [{building['osm_id']}] [{height_label}]",mesh)
    target.objects.link(obj)
    obj.location = building["location"]
    mesh.materials.append(industrial if building["building_type"] in ("industrial","warehouse","hangar") else wall)
    mesh.materials.append(roofs[int(building["osm_id"].split("/")[1])%len(roofs)])
    for polygon in mesh.polygons[building["roof_start"]:building["roof_start"]+building["roof_count"]]:
        polygon.material_index = 1
    for key in ("osm_id","part","building_type","category","source_layer","height_metres","height_source",
                "height_is_placeholder","verified","footprint_area_m2"):
        obj[key] = building[key]
    bm = bmesh.new()
    bm.from_mesh(mesh)
    assert all(edge.is_manifold for edge in bm.edges),obj.name
    assert bm.calc_volume(signed=True)>0,obj.name
    bm.free()
    created.append(obj)
    if (index+1)%1000 == 0:
        print("Built",index+1,"building meshes",flush=True)
airport_collection["description"] = "OSM aeroway buildings; Additional OSM airport buildings are other OSM footprints inside the aerodrome boundary. Heights are placeholders unless tagged."
airport_collection["verified"] = False
surrounding_collection["description"] = "Surrounding OSM buildings outside the aerodrome boundary. Heights mostly estimated."

# ---- Taxiways, aprons, centerline guides and the aerodrome boundary (all OSM drafts)
taxi_collection = collection("Taxiway pavement (OSM draft)",taxiway_parent)
apron_collection = collection("Apron pavement (OSM draft)",taxiway_parent)
centreline_collection = collection("Taxiway centerlines (OSM reference)",taxiway_parent)
boundary_collection = collection("Airport boundary (OSM reference)",reference)
guide_collection = collection("Taxiway centerline guides (unverified)",marking_collection)
for record in pavement["taxiways"]:
    surface(f"{icao} Taxiway draft {record['source_fid']:02d}",record,taxi_collection,taxi_material)
for record in pavement["aprons"]:
    name = record["attributes"].get("name") or f"Apron {record['source_fid']:02d}"
    obj = surface(f"{icao} {name} [OSM draft]",record,apron_collection,apron_material)
    obj["surface_material_is_placeholder"] = record["attributes"].get("surface")!="concrete"
if pavement["centerline_guides"]:
    guide = surface("Taxiway yellow centerline guides [unverified]",pavement["centerline_guides"],guide_collection,guide_paint)
    guide["method"] = "OSM_CENTERLINE_VISUAL_GUIDE"
    guide["paint_lift"] = pavement["centerline_guides"].get("lift",0.145)
    guide["description"] = "Nominal 0.18 m yellow ribbons clipped to taxiway/apron pavement; not surveyed paint."
for record in pavement["centrelines"]:
    if not record["paths"]:
        continue
    attrs = record["attributes"]
    label = attrs.get("ref") or attrs.get("aeroway") or "centerline"
    obj = reference_curve(f"OSM {label} centerline {record['source_fid']:03d}",[(p,False) for p in record["paths"]],
                          centreline_collection,0.08)
    obj["source_file"] = record["source_file"]
for record in pavement["boundaries"]:
    obj = reference_curve(f"{icao} airport boundary [OSM reference]",[(p,False) for p in record["paths"]],
                          boundary_collection,0.5)
    obj["source_file"] = record["source_file"]
    obj.show_in_front = True
taxiway_parent["description"] = "Initial taxiway/apron pavement from OSM drafts, with hidden source-centerline references."
taxiway_parent["verified"] = False

# ---- Presentation daylight: one sun plus an embedded procedural sky
sun_data = bpy.data.lights.new(f"{icao} Daylight Sun","SUN")
sun_data.energy = 3.0
sun_data.color = (1.0,0.96,0.90)
sun_data.angle = math.radians(1.0)
sun_data.use_shadow = True
sun = bpy.data.objects.new(sun_data.name,sun_data)
lighting.objects.link(sun)
elevation,azimuth = math.radians(35),math.radians(135)
direction = Vector((math.cos(elevation)*math.cos(azimuth),math.cos(elevation)*math.sin(azimuth),math.sin(elevation)))
sun.rotation_euler = (-direction).to_track_quat("-Z","Y").to_euler()
sun.location = (0,0,3000)
sun["purpose"] = "Presentation daylight; directional sunlight across the full terrain"
sun["sun_elevation_degrees"] = 35.0
world = bpy.data.worlds.new(f"{icao} Daylight Sky")
scene.world = world
world.use_nodes = True
nodes,links = world.node_tree.nodes,world.node_tree.links
nodes.clear()
sky = nodes.new("ShaderNodeTexSky")
types = {item.identifier for item in sky.bl_rna.properties["sky_type"].enum_items}
sky.sky_type = "MULTIPLE_SCATTERING" if "MULTIPLE_SCATTERING" in types else "NISHITA"
sky.sun_elevation = elevation
sky.sun_rotation = azimuth
sky.sun_disc = False  # Direct illumination comes from the separate Sun object.
sky.altitude = 0.18
sky.aerosol_density = 0.8
background = nodes.new("ShaderNodeBackground")
background.inputs["Strength"].default_value = 0.015
links.new(sky.outputs["Color"],background.inputs["Color"])
# A downward-looking overview sees below the sky horizon; keep its backdrop blue.
backdrop = nodes.new("ShaderNodeBackground")
backdrop.inputs["Color"].default_value = (0.22,0.30,0.42,1)
backdrop.inputs["Strength"].default_value = 0.6
light_path = nodes.new("ShaderNodeLightPath")
mix = nodes.new("ShaderNodeMixShader")
output = nodes.new("ShaderNodeOutputWorld")
links.new(light_path.outputs["Is Camera Ray"],mix.inputs[0])
links.new(background.outputs["Background"],mix.inputs[1])
links.new(backdrop.outputs["Background"],mix.inputs[2])
links.new(mix.outputs[0],output.inputs["Surface"])
world["external_textures_required"] = False
lighting["description"] = "Daylight presentation lighting. Sky fill is stored in the scene World."


# ---- Cameras, render and viewport settings
def camera(name, focus, offset, scale):
    data = bpy.data.cameras.new(name)
    obj = bpy.data.objects.new(name,data)
    reference.objects.link(obj)
    obj.location = focus+offset
    obj.rotation_euler = (focus-obj.location).to_track_quat("-Z","Y").to_euler()
    data.type = "ORTHO"
    data.ortho_scale = scale
    data.clip_start = 100
    data.clip_end = 30000
    return obj


cameras = [("overview", camera(f"{icao} main overview",Vector((0,0,30)),Vector((4500,-6500,5000)),9000))]
main_runway = additions["runways"][0]["name"]
detail_ref = next((d for d in additions["designations"] if d["attributes"]["rwy_id"]==main_runway), None)
if detail_ref:
    heading = Vector((*detail_ref["direction"],0))
    focus = Vector((*detail_ref["xy"],25))+heading*420
    cameras.append(("runway_detail", camera(f"{icao} runway material detail",focus,
                    Vector((heading.y,-heading.x,0))*600-heading*420+Vector((0,0,750)),1450)))
if pavement["aprons"]:
    largest = max(pavement["aprons"],key=lambda r:r["area_m2"])
    centre = np.asarray(largest["vertices"])[:,:2].mean(axis=0)
    cameras.append(("pavement_detail", camera(f"{icao} apron pavement detail",Vector((*centre,25)),
                    Vector((1000,-1400,1000)),2400)))
scene.camera = cameras[0][1]
scene.render.engine = "CYCLES"
scene.cycles.samples = 48
scene.cycles.use_denoising = True
scene.render.resolution_x = 1600
scene.render.resolution_y = 1100
scene.render.resolution_percentage = 100
scene.render.image_settings.file_format = "PNG"
scene.view_settings.view_transform = "AgX"
for screen in bpy.data.screens:
    for area in screen.areas:
        if area.type == "VIEW_3D":
            space = area.spaces.active
            space.clip_start = 100
            space.clip_end = 30000
            space.overlay.show_extras = False
            space.shading.type = "MATERIAL"
            space.shading.use_scene_lights = True
            space.shading.use_scene_world = True
            space.region_3d.view_location = (0,0,30)
            space.region_3d.view_distance = 9500
            space.region_3d.view_rotation = scene.camera.rotation_euler.to_quaternion()

stats = additions["stats"]
counts = {"runways":len(runway_collection.objects),"marking_objects":len(marking_collection.objects),
          "aero_buildings":stats.get("aero_buildings",0),"other_airport_buildings":stats.get("airport_buildings",0),
          "surrounding_buildings":stats.get("surrounding_buildings",0),"taxiway_drafts":len(taxi_collection.objects),
          "apron_drafts":len(apron_collection.objects),"centerline_references":len(centreline_collection.objects)}
for key,value in counts.items():
    scene[key] = value
scene["building_attribution"] = additions["source"]+"; "+additions["source_url"]
scene["osm_timestamp"] = additions.get("osm_timestamp") or "no building download"
scene["lighting_setup"] = "Daylight Sun + procedural sky; Material Preview uses scene lights and World"
note = bpy.data.texts.new(f"{icao} main scene - assets and sources")
note.write(
    f"Main {icao} scene, built by gis/Team_Boeing_STL/_build/scene/build_airfield_blender.py.\n"
    "One Blender unit = one metre. X east, Y north, Z up. No height exaggeration.\n"
    f"CRS: {meta['crs']}. Horizontal origin: {meta['origin_easting']}, {meta['origin_northing']}.\n"
    f"Vertical offset: {meta['origin_elevation']} m. Add it to Z to recover NAVD88 elevation.\n"
    f"01_TERRAIN: 10 x 10 km USGS terrain, 20 m triangles. DEM: {meta['source_files'][0]}.\n"
    f"02_RUNWAYS: {counts['runways']} FAA-surveyed runway surfaces draped on the terrain (turf runways are plain grass).\n"
    f"03_TAXIWAYS: {counts['taxiway_drafts']} taxiway and {counts['apron_drafts']} apron OSM drafts; "
    f"{counts['centerline_references']} hidden OSM centerline references.\n"
    f"04_MARKINGS: {len(additions['markings'])} nominal FAA paint polygons, approximate designation lettering, "
    "and nominal yellow taxiway centerline guides.\n"
    f"05_AIRPORT_BUILDINGS: {counts['aero_buildings']} OSM aeroway buildings plus {counts['other_airport_buildings']} "
    "other OSM buildings inside the aerodrome boundary.\n"
    f"06_RESIDENTIAL_BUILDINGS: {counts['surrounding_buildings']} surrounding OSM buildings.\n"
    "07_LIGHTING: presentation daylight sun; the procedural sky lives in the World.\n"
    "All OSM-derived assets are unverified; heights are placeholders unless OSM tagged them. Check against imagery.\n"
    "OpenStreetMap contributors (ODbL): https://www.openstreetmap.org/copyright\n"
    "Viewport: clip 100 m to 30 km for overviews; use 1 m to 2 km for close-ups.\n"
    f"Backup of the previous file: {backup.name}\n"
)
assert all(obj.scale == Vector((1,1,1)) for obj in created)
assert len(runway_collection.objects) == len(additions["runways"])
assert len(created) == len(additions["buildings"])
if path.stat().st_mtime_ns != original_time:
    raise RuntimeError("The .blend changed during the build; refusing to overwrite another edit")
bpy.ops.wm.save_as_mainfile(filepath=str(path))
print("SAVED",path,"BACKUP",backup,flush=True)
print("COUNTS",json.dumps(counts),flush=True)
if args.preview:
    Path(args.preview).mkdir(parents=True,exist_ok=True)
    for label,cam in cameras:
        scene.camera = cam
        scene.render.filepath = str(Path(args.preview) / f"{icao}_{label}.png")
        bpy.ops.render.render(write_still=True)
        print("PREVIEW",scene.render.filepath,flush=True)
