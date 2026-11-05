"""Build an airfield's hero building models (hand-specified, medium or high fidelity) into asset .blend files.

Run: blender --background --factory-startup --python build_hero_assets_blender.py -- <ICAO>
Reads hero_buildings.json (this folder) and _working/terrain/<ICAO>/<ICAO>_hero_footprints.json (run
prepare_hero_footprints.py first): footprints, floor and base heights, the terrain around each building, lidar roof
profiles and roof colours. Each spec becomes blender/assets/<ICAO>/<slug>.blend with one collection per building it
covers, named "<slug> <osm id>". The model is in that building's own frame: origin at the footprint centre on its
floor, Z up; with a spec "ridge" (the 1H0 specs) X runs along the roof ridge with the door on +X, otherwise X points
at the door or entrance. The collection's "placement" property ([x, y, floor z, heading]) is what
place_hero_buildings_blender.py uses to link it into the scene. Everything that meets the ground reaches below the
terrain under it (doors, curbs, bollards, posts): nothing floats where the ground falls away from the floor.
Builders (dimensions from the footprint's minimum rectangle and the lidar):
  box_hangar    metal box hangar with a low gable roof and a sliding door on a gable end.
                medium: door panels, door track, personnel door, eave and rake trim.
                high: also a part-open door showing a simple interior (floor, trusses), gutters with downspouts
                down the wall corners, ridge vents, skylight strips, windows, wall lights, bollards and a sign.
  shade_hangar  open-front aircraft shade: flat roof on a back wall, end walls and front columns, one bay per spec bay.
  terminal      two-storey metal-sided airport office, as photographed at 1H0 (references/K1H0/main_building.png):
                vertical-rib siding, white-trimmed single-hung windows on both floors, raised two-line lettering on
                the entrance gable, a white glazed door with the office sign beside it, gutters, condensers, lights.
  ramp_hangar   large hangar with its doors along the +X face (the side facing the ramp): roof shape (flat, or a
                low gable either way) and size fitted to the lidar, door bays with sliding leaves on two tracks, a
                door header, attached annexes (offices, lean-tos) from the lidar. high: one bay part-open with a lit
                interior, rooftop units, downspouts, wall lights, personnel doors with canopies, bollards.
  arched_hangar barrel-arched hangar, arch fitted to the lidar (spring height, crown, curvature), door in the +X arched
                face. "fabric": white membrane over steel ribs on a concrete curb; "metal": ribbed metal on walls.
  fire_station  airport fire station: apparatus hall with drive-through sectional doors on both sides and a lower
                quarters block (split from the lidar), brick with metal coping, painted roof number, aprons.
  control_tower the KSTL tower (references/KSTL/kstl_close_view.png): faceted precast shaft that narrows then flares,
                a wide level with a window band, a slim neck, the cab with outward-leaning glass, roof antennas.
  vaulted_terminal  KSTL Terminal 1 (references/KSTL): a row of groin-vault shells (standing-seam metal, concrete
                edges) on corner piers with glazed arches, on lower building masses from the lidar levels.
  concourse_terminal  terminal hall with a curved roof falling from the landside (fitted to the lidar), skylight
                strips, a glazed landside front with a canopy, precast walls elsewhere.
  flat_building lidar-levelled flat-roofed building: each roof level extruded, parapets, window bands, rooftop units.
Colours follow the reference photos (references/<ICAO>) where there are any, else the imagery: roof_rgb from NAIP.
Textures are the CC0 sets in blender/textures/ambientcg, referenced relative to the asset file. Re-running rebuilds
the asset files (hand edits to them are lost); pass --keep to leave existing asset files alone.
"""
import json
import math
import sys
from pathlib import Path

import bmesh
import bpy
import numpy as np
from mathutils import Vector
from mathutils.geometry import tessellate_polygon

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from airfield import PROJECT, parse_args  # noqa: E402

def options(parser):
    parser.add_argument("--keep", action="store_true", help="Leave asset files that already exist alone")
    parser.add_argument("--only", nargs="+", help="Build only these spec slugs")


args, field = parse_args(__doc__, options)
SPECS = json.loads((Path(__file__).resolve().parent / "hero_buildings.json").read_text(encoding="utf-8"))[field.icao]
FOOT = json.loads(field.working("hero_footprints.json").read_text(encoding="utf-8"))
LIBRARY = PROJECT / "blender/textures/ambientcg"
OUT = PROJECT / "blender/assets" / field.icao
OUT.mkdir(parents=True, exist_ok=True)
COMPASS = {name:i*22.5 for i, name in enumerate(
    ("N", "NNE", "NE", "ENE", "E", "ESE", "SE", "SSE", "S", "SSW", "SW", "WSW", "W", "WNW", "NW", "NNW"))}
Z = Vector((0, 0, 1))


def bearing(name):
    """Compass direction as a unit vector (x east, y north)."""
    angle = math.radians(COMPASS[name])
    return np.array([math.sin(angle), math.cos(angle)])


# ---- Footprint frame
def model_frame(entry, spec):
    """Building frame from hero_footprints.json: centre, heading of local +X, extent along X (length) and Y (width),
    local +Y in the scene, floor, base, lidar profiles along local X and Y (heights above the floor) and helpers."""
    f = FOOT[entry["osm_id"]]
    c, a = np.asarray(f["centre"]), np.asarray(f["axis"])
    n = np.array([-a[1], a[0]])
    lead = spec.get("door_faces") or spec.get("entrance_faces")
    if "ridge" in spec:   # X along the roof ridge, door on +X
        ridge = a if spec["ridge"] == "long" else n
        if lead and ridge@bearing(lead) < 0:
            ridge = -ridge
    else:                 # X towards the door or entrance
        target = bearing(lead) if lead else a
        ridge = max((a, -a, n, -n), key=lambda v: float(v@target))
    side = np.array([-ridge[1], ridge[0]])
    if spec.get("open_faces") and side@bearing(spec["open_faces"]) < 0:   # shades: the open front is local +Y
        ridge, side = -ridge, -side
    along = abs(ridge@a) > 0.5
    length, width = (f["length"], f["width"]) if along else (f["width"], f["length"])

    def profile(v):
        prof = f["profile_along"] if abs(v@a) > 0.5 else f["profile_across"]
        sign = v@a if abs(v@a) > 0.5 else v@n
        prof = [0.0 if h is None else h for h in prof]
        return prof if sign > 0 else prof[::-1]
    to_local = np.vstack((ridge, side))
    grid = f["ground_grid"]
    gz = np.asarray(grid["z"])

    def ground_at(x, y):
        """Terrain height above the floor at local (x, y)."""
        px, py = c+ridge*x+side*y
        i, j = (py-grid["y0"])/grid["step"], (px-grid["x0"])/grid["step"]
        i0, j0 = int(np.clip(np.floor(i), 0, gz.shape[0]-2)), int(np.clip(np.floor(j), 0, gz.shape[1]-2))
        ti, tj = np.clip(i-i0, 0, 1), np.clip(j-j0, 0, 1)
        z = (gz[i0, j0]*(1-ti)*(1-tj)+gz[i0+1, j0]*ti*(1-tj)+gz[i0, j0+1]*(1-ti)*tj+gz[i0+1, j0+1]*ti*tj)
        return float(z)-f["floor"]

    def local(points):
        return ((np.asarray(points)-c)@to_local.T).tolist()
    return {"centre":c, "heading":math.atan2(ridge[1], ridge[0]), "length":float(length), "width":float(width),
            "side":side, "floor":f["floor"], "base":f["base"], "profile_x":profile(ridge), "profile_y":profile(side),
            "ground_at":ground_at, "local":local, "foot":f}


# ---- Materials
def image(file, colour=True):
    loaded = bpy.data.images.load(str(file), check_existing=True)
    if not colour:
        loaded.colorspace_settings.name = "Non-Color"
    return loaded


MEANS = {}


def texture_mean(img):
    """Average linear colour of an image texture (cached)."""
    if img.name not in MEANS:
        pixels = np.empty(len(img.pixels), dtype=np.float32)
        img.pixels.foreach_get(pixels)
        rgb = pixels.reshape(-1, 4)[::97, :3]
        if img.colorspace_settings.name == "sRGB":   # byte images hold sRGB values; the shader works in linear
            rgb = np.where(rgb <= 0.04045, rgb/12.92, ((rgb+0.055)/1.055)**2.4)
        MEANS[img.name] = tuple(float(v) for v in rgb.mean(axis=0))
    return MEANS[img.name]


def material(name, colour, roughness=0.8, metallic=0.0, texture=None, tile=1.0, emission=0.0, alpha=1.0):
    """Principled material; with `texture`, the ambientCG set tints `colour` and adds its normal map."""
    mat = bpy.data.materials.get(name) or bpy.data.materials.new(name)
    mat.use_nodes = True
    mat["tile_metres"] = tile
    nodes, links = mat.node_tree.nodes, mat.node_tree.links
    shader = nodes.get("Principled BSDF")
    shader.inputs["Base Color"].default_value = (*colour, 1)
    shader.inputs["Roughness"].default_value = roughness
    shader.inputs["Metallic"].default_value = metallic
    shader.inputs["Specular IOR Level"].default_value = 0.3
    if emission:
        shader.inputs["Emission Color"].default_value = (*colour, 1)
        shader.inputs["Emission Strength"].default_value = emission
    if alpha < 1:
        shader.inputs["Alpha"].default_value = alpha
    mat.diffuse_color = (*colour, 1)
    if texture:
        uv = nodes.new("ShaderNodeUVMap")
        uv.uv_map = "Hero metres"
        folder = LIBRARY / texture
        base = nodes.new("ShaderNodeTexImage")
        base.image = image(next(folder.glob("*_Color.jpg")))
        links.new(uv.outputs["UV"], base.inputs["Vector"])
        tint = nodes.new("ShaderNodeMixRGB")
        tint.blend_type = "MULTIPLY"
        tint.inputs["Fac"].default_value = 1.0
        links.new(base.outputs["Color"], tint.inputs["Color1"])
        # Divide by the texture's average so the material's average colour is `colour` (light roofs stay light).
        mean = texture_mean(base.image)
        tint.inputs["Color2"].default_value = (*[min(4.0, c/max(m_, 0.02)) for c, m_ in zip(colour, mean)], 1)
        links.new(tint.outputs["Color"], shader.inputs["Base Color"])
        normal_map = next(folder.glob("*_NormalGL.jpg"), None)
        if normal_map:
            node = nodes.new("ShaderNodeTexImage")
            node.image = image(normal_map, False)
            links.new(uv.outputs["UV"], node.inputs["Vector"])
            normal = nodes.new("ShaderNodeNormalMap")
            normal.uv_map = "Hero metres"
            links.new(node.outputs["Color"], normal.inputs["Color"])
            links.new(normal.outputs["Normal"], shader.inputs["Normal"])
        mat["source"] = f"ambientCG {texture} (CC0 1.0): https://ambientcg.com/view?id={texture}"
    return mat


def linear(srgb):
    return tuple(c/12.92 if c <= 0.04045 else ((c+0.055)/1.055)**2.4 for c in srgb)


def palette(roof):
    """Materials for one building; the roof takes the colour sampled from the imagery (darkened to an albedo)."""
    roof_colour = tuple(0.72*c for c in linear(roof))
    membrane = tuple(min(0.82, 0.8*c) for c in linear(roof))
    return {
        "membrane":material(f"Hero - roof membrane {membrane[0]:.2f}", membrane, 0.75, 0.0, "Concrete034", 4.0),
        "roof_black":material("Hero - black roof membrane", (0.035, 0.035, 0.035), 0.85),
        "panel":material("Hero - insulated metal wall panel (CC0 CorrugatedSteel005)", (0.62, 0.63, 0.62), 0.55, 0.15,
                         "CorrugatedSteel005", 1.0),
        "panel_office":material("Hero - office wall panel", (0.55, 0.56, 0.55), 0.6, 0.1, "Concrete034", 1.5),
        "header":material("Hero - door header", (0.07, 0.075, 0.08), 0.5, 0.3),
        "fabric":material("Hero - fabric membrane", (0.8, 0.8, 0.78), 0.6),
        "rib":material("Hero - fabric rib cover", (0.72, 0.72, 0.7), 0.5),
        "seam":material("Hero - standing-seam metal roof (CC0 CorrugatedSteel005)", (0.2, 0.22, 0.24), 0.45, 0.45,
                        "CorrugatedSteel005", 0.6),
        "soffit":material("Hero - painted concrete soffit", (0.72, 0.71, 0.68), 0.75),
        "precast":material("Hero - precast concrete (CC0 Concrete034)", (0.62, 0.6, 0.55), 0.8, 0.0, "Concrete034", 2.0),
        "brick":material("Hero - brick (CC0 Bricks085)", (0.6, 0.42, 0.34), 0.85, 0.0, "Bricks085", 2.4),
        "paint":material("Hero - roof paint", (0.8, 0.8, 0.78), 0.6),
        "sectional":material("Hero - sectional door", (0.82, 0.82, 0.8), 0.45, 0.2, "CorrugatedSteel005", 0.5),
        "red":material("Hero - fire red", (0.45, 0.02, 0.02), 0.45),
        "antenna":material("Hero - antenna steel", (0.6, 0.6, 0.6), 0.4, 0.8),
        "wall":material("Hero - ribbed metal wall (CC0 CorrugatedSteel005)", (0.70, 0.71, 0.70), 0.55, 0.2, "CorrugatedSteel005", 1.5),
        "roof":material(f"Hero - ribbed metal roof {roof_colour[0]:.2f}", roof_colour, 0.55, 0.3, "CorrugatedSteel005", 3.0),
        "door":material("Hero - hangar door", (0.84, 0.84, 0.82), 0.5, 0.2, "CorrugatedSteel005", 1.5),
        "door_white":material("Hero - white door", (0.85, 0.85, 0.83), 0.45),
        "letters":material("Hero - brushed metal letters", (0.32, 0.31, 0.3), 0.35, 0.8),
        "office_sign":material("Hero - green office sign", (0.01, 0.18, 0.07), 0.45),
        "trim":material("Hero - white trim", (0.78, 0.78, 0.75), 0.5),
        "steel":material("Hero - dark steel", (0.12, 0.12, 0.13), 0.45, 0.6),
        "pdoor":material("Hero - personnel door", (0.25, 0.27, 0.3), 0.45, 0.2),
        "glass":material("Hero - glass", (0.05, 0.07, 0.09), 0.04, 0.3),
        "frame":material("Hero - aluminium frame", (0.55, 0.56, 0.57), 0.35, 0.8),
        "light":material("Hero - wall light", (1.0, 0.9, 0.75), 0.4, emission=2.0),
        "yellow":material("Hero - safety yellow", (0.75, 0.55, 0.03), 0.5),
        "interior":material("Hero - interior", (0.16, 0.16, 0.16), 0.9),
        "floor":material("Hero - concrete floor (CC0 Concrete034)", (0.45, 0.45, 0.43), 0.8, 0.0, "Concrete034", 1.1),
        "sign":material("Hero - sign lettering", (0.05, 0.12, 0.3), 0.4),
        "skylight":material("Hero - skylight panel", (0.85, 0.87, 0.85), 0.3),
        "concrete":material("Hero - concrete (CC0 Concrete034)", (0.5, 0.5, 0.48), 0.85, 0.0, "Concrete034", 1.1),
        "roof_grey":material("Hero - airport flat roof", (0.15, 0.155, 0.16), 0.85, 0.0, "Concrete034", 4.0),
        "cap":material("Hero - metal coping", (0.42, 0.43, 0.44), 0.5, 0.4),
    }


# ---- Geometry
class Model:
    """A bmesh with a part name per face; planar UVs in metres (per the material's tile) when finished."""
    def __init__(self):
        self.bm = bmesh.new()
        self.parts = {}

    def solid(self, bottom, top, part, sides=None, cap=None, base=None):
        """Closed solid between two rings of points (top may repeat points); `sides` may be a list per side."""
        shared = []

        def vert(p):
            p = Vector(p)
            for v in shared:
                if (v.co-p).length < 1e-6:
                    return v
            shared.append(self.bm.verts.new(p))
            return shared[-1]
        lower, upper = [vert(p) for p in bottom], [vert(p) for p in top]
        faces = []

        def add(loop, name):
            loop = list(dict.fromkeys(loop))
            if len(loop) >= 3:
                face = self.bm.faces.new(loop)
                self.parts[face] = name
                faces.append(face)
        for i in range(len(lower)):
            j = (i+1) % len(lower)
            add([lower[i], lower[j], upper[j], upper[i]], sides[i] if sides else part)
        add(lower, base or part)
        add(upper, cap or part)
        return faces

    def box(self, lo, hi, part, faces=None):
        """Axis-aligned box; `faces` maps "+x", "-x", "+y", "-y", "+z", "-z" to other parts."""
        faces = faces or {}
        (x0, y0, z0), (x1, y1, z1) = lo, hi
        ring = [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]
        names = [faces.get("-y", part), faces.get("+x", part), faces.get("+y", part), faces.get("-x", part)]
        return self.solid([(x, y, z0) for x, y in ring], [(x, y, z1) for x, y in ring], part, names,
                          faces.get("+z", part), faces.get("-z", part))

    def cylinder(self, x, y, z0, z1, radius, part, sides=8):
        ring = [(x+radius*math.cos(a), y+radius*math.sin(a)) for a in np.linspace(0, 2*math.pi, sides, endpoint=False)]
        return self.solid([(px, py, z0) for px, py in ring], [(px, py, z1) for px, py in ring], part)

    def text(self, body, size, centre, facing, part):
        """Flat lettering `size` m tall, centred at `centre`, reading on the wall that faces `facing` (+x, -x, +y, -y)."""
        curve = bpy.data.curves.new("lettering", "FONT")
        curve.body = body
        curve.align_x, curve.align_y = "CENTER", "CENTER"
        curve.extrude = 0.03
        holder = bpy.data.objects.new("lettering", curve)
        bpy.context.scene.collection.objects.link(holder)
        bpy.context.view_layer.update()
        mesh = bpy.data.meshes.new_from_object(holder.evaluated_get(bpy.context.evaluated_depsgraph_get()))
        scale = size/max(1e-6, max(v.co.y for v in mesh.vertices)-min(v.co.y for v in mesh.vertices))
        turn = {"+x":math.pi/2, "-x":-math.pi/2, "+y":math.pi, "-y":0.0}[facing]
        temp = bmesh.new()
        temp.from_mesh(mesh)
        for v in temp.verts:
            x, y, z = v.co.x*scale, v.co.y*scale, v.co.z
            # Letters stand up: their y becomes height, their extrusion points out of the wall.
            px, py = x*math.cos(turn), x*math.sin(turn)
            nx, ny = -math.sin(turn)*z, math.cos(turn)*z
            v.co = Vector((centre[0]+px-nx, centre[1]+py-ny, centre[2]+y))
        lookup = {}
        for v in temp.verts:
            lookup[v] = self.bm.verts.new(v.co)
        for f in temp.faces:
            face = self.bm.faces.new([lookup[v] for v in f.verts])
            self.parts[face] = part
        temp.free()
        bpy.data.objects.remove(holder)
        bpy.data.curves.remove(curve)
        bpy.data.meshes.remove(mesh)

    def extrude(self, ring, z0, z1, part, cap=None, base=None):
        """Closed prism over a 2D polygon ring (local xy), its caps triangulated (concave rings are fine)."""
        ring = [tuple(p) for p in ring]
        if sum(x0*y1-x1*y0 for (x0, y0), (x1, y1) in zip(ring, ring[1:]+ring[:1])) < 0:
            ring = ring[::-1]
        lower = [self.bm.verts.new((x, y, z0)) for x, y in ring]
        upper = [self.bm.verts.new((x, y, z1)) for x, y in ring]
        for i in range(len(ring)):
            j = (i+1) % len(ring)
            self.parts[self.bm.faces.new((lower[i], lower[j], upper[j], upper[i]))] = part
        for tri in tessellate_polygon([[Vector((x, y, 0)) for x, y in ring]]):
            self.parts[self.bm.faces.new([upper[k] for k in tri])] = cap or part
            self.parts[self.bm.faces.new([lower[k] for k in reversed(tri)])] = base or part

    def sweep(self, profile, x0, x1, part, caps=None):
        """Closed prism of a 2D profile [(y, z), ...] swept along X from x0 to x1; `caps` parts the end faces."""
        caps = caps or (part, part)
        near = [self.bm.verts.new((x0, y, z)) for y, z in profile]
        far = [self.bm.verts.new((x1, y, z)) for y, z in profile]
        for i in range(len(profile)):
            j = (i+1) % len(profile)
            self.parts[self.bm.faces.new((near[i], near[j], far[j], far[i]))] = part
        for verts, cap in ((near, caps[0]), (far, caps[1])):
            for tri in tessellate_polygon([[Vector((0, y, z)) for y, z in profile]]):
                self.parts[self.bm.faces.new([verts[k] for k in tri])] = cap

    def heightfield(self, fn, x0, x1, y0, y1, nx, ny, thick, top, edge, bottom, crease=False):
        """Closed slab whose top is z = fn(x, y) and bottom fn - thick, on an (nx x ny) grid. With `crease`, each
        quad is split along the diagonal that follows the creases of a groin vault (x = +-y)."""
        xs, ys = np.linspace(x0, x1, nx+1), np.linspace(y0, y1, ny+1)
        up = [[self.bm.verts.new((x, y, fn(x, y))) for y in ys] for x in xs]
        dn = [[self.bm.verts.new((x, y, fn(x, y)-thick)) for y in ys] for x in xs]
        for i in range(nx):
            for j in range(ny):
                a, b, c, d = (i, j), (i+1, j), (i+1, j+1), (i, j+1)
                cx, cy = (xs[i]+xs[i+1])/2, (ys[j]+ys[j+1])/2
                split = (cx*cy > 0) if crease else True
                tris = [(a, b, c), (a, c, d)] if split else [(a, b, d), (b, c, d)]
                for t in tris:
                    self.parts[self.bm.faces.new([up[k][l] for k, l in t])] = top
                    self.parts[self.bm.faces.new([dn[k][l] for k, l in reversed(t)])] = bottom
        ring = [(i, 0) for i in range(nx)]+[(nx, j) for j in range(ny)]+[(i, ny) for i in range(nx, 0, -1)]+[(0, j) for j in range(ny, 0, -1)]
        for (i0, j0), (i1, j1) in zip(ring, ring[1:]+ring[:1]):
            self.parts[self.bm.faces.new((up[i0][j0], up[i1][j1], dn[i1][j1], dn[i0][j0]))] = edge

    def roof_text(self, body, size, centre, angle, part):
        """Lettering painted flat on a roof, `size` m tall, reading upright when its local +Y points along `angle`."""
        curve = bpy.data.curves.new("lettering", "FONT")
        curve.body = body
        curve.align_x, curve.align_y = "CENTER", "CENTER"
        curve.extrude = 0.01
        holder = bpy.data.objects.new("lettering", curve)
        bpy.context.scene.collection.objects.link(holder)
        bpy.context.view_layer.update()
        mesh = bpy.data.meshes.new_from_object(holder.evaluated_get(bpy.context.evaluated_depsgraph_get()))
        scale = size/max(1e-6, max(v.co.y for v in mesh.vertices)-min(v.co.y for v in mesh.vertices))
        ca, sa = math.cos(angle), math.sin(angle)
        lookup = {}
        for v in mesh.vertices:
            x, y = v.co.x*scale, v.co.y*scale
            lookup[v.index] = self.bm.verts.new((centre[0]+x*ca-y*sa, centre[1]+x*sa+y*ca, centre[2]+v.co.z+0.01))
        for poly in mesh.polygons:
            self.parts[self.bm.faces.new([lookup[k] for k in poly.vertices])] = part
        bpy.data.objects.remove(holder)
        bpy.data.curves.remove(curve)
        bpy.data.meshes.remove(mesh)

    def finish(self, name, materials, collection):
        bm = self.bm
        bmesh.ops.recalc_face_normals(bm, faces=[f for f in bm.faces if self.parts.get(f) not in ("sign", "letters", "paint")])
        bm.normal_update()
        slots = list(dict.fromkeys(materials[p] for p in self.parts.values()))
        layer = bm.loops.layers.uv.new("Hero metres")
        for face in bm.faces:
            mat = materials[self.parts[face]]
            face.material_index = slots.index(mat)
            n = face.normal
            t1 = Z.cross(n)
            t1 = Vector((1, 0, 0)) if t1.length < 1e-6 else t1.normalized()
            t2 = n.cross(t1)
            if t2.z < -1e-6:
                t1, t2 = -t1, -t2
            tile = float(mat.get("tile_metres", 1.0))
            for loop in face.loops:
                loop[layer].uv = (loop.vert.co.dot(t1)/tile, loop.vert.co.dot(t2)/tile)
        mesh = bpy.data.meshes.new(name)
        bm.to_mesh(mesh)
        bm.free()
        for mat in slots:
            mesh.materials.append(mat)
        obj = bpy.data.objects.new(name, mesh)
        collection.objects.link(obj)
        triangles = sum(len(p.vertices)-2 for p in mesh.polygons)
        return obj, triangles


def gable_roof(m, hx, hy, eave, rise, over_eave, over_rake, thick=0.15):
    """Two roof slabs over a ridge along X (overhanging) and the gable wall triangles; returns the ridge height."""
    ridge = eave+rise
    drop = over_eave*rise/hy
    for side in (-1, 1):
        top = [(-hx-over_rake, side*(hy+over_eave), eave-drop), (hx+over_rake, side*(hy+over_eave), eave-drop),
               (hx+over_rake, 0, ridge), (-hx-over_rake, 0, ridge)]
        m.solid([(x, y, z-thick) for x, y, z in top], top, "trim", cap="roof")
    return ridge


def gable_triangles(m, hx, hy, eave, ridge, part, depth=0.2):
    for su in (-1, 1):
        tri = [(su*hx, -hy, eave), (su*hx, hy, eave), (su*hx, 0, ridge-0.05)]
        m.solid([(x-su*depth, y, z) for x, y, z in tri], tri, part)


def window(m, at, facing, width, height, sill, frame="frame", hung=False):
    """A framed window proud of a wall: frame, dark glass and a centre mullion (or a single-hung meeting rail)."""
    x, y = at
    out = {"+x":(1, 0), "-x":(-1, 0), "+y":(0, 1), "-y":(0, -1)}[facing]
    ax = (0, 1) if facing in ("+x", "-x") else (1, 0)
    def slab(u0, u1, z0, z1, d0, d1, part):
        lo = [x+ax[0]*u0+out[0]*d0, y+ax[1]*u0+out[1]*d0, z0]
        hi = [x+ax[0]*u1+out[0]*d1, y+ax[1]*u1+out[1]*d1, z1]
        m.box([min(lo[0], hi[0]), min(lo[1], hi[1]), z0], [max(lo[0], hi[0]), max(lo[1], hi[1]), z1], part)
    w = width/2
    slab(-w, w, sill, sill+height, 0.0, 0.03, "glass")
    for u0, u1 in ((-w-0.06, -w), (w, w+0.06)) if hung else ((-w-0.06, -w), (w, w+0.06), (-0.03, 0.03)):
        slab(u0, u1, sill, sill+height, 0.0, 0.08, frame)
    if hung:
        slab(-w, w, sill+height/2-0.03, sill+height/2+0.03, 0.0, 0.07, frame)
    slab(-w-0.06, w+0.06, sill-0.06, sill, 0.0, 0.12, frame)
    slab(-w-0.06, w+0.06, sill+height, sill+height+0.06, 0.0, 0.08, frame)


def gutters(m, hx, hy, eave, rise, over, base=0.1):
    """Gutters under both eaves and downspouts that run down the wall corners, joined by short elbows."""
    drop = over*rise/hy
    top = eave-drop
    for side in (-1, 1):
        out = side*(hy+over)
        m.box((-hx-0.2, min(out, out-side*0.16), top-0.3), (hx+0.2, max(out, out-side*0.16), top-0.14), "trim")
        for x in (-hx+0.25, hx-0.25):
            wall = side*hy
            m.box((x-0.06, min(wall, wall+side*0.12), base), (x+0.06, max(wall, wall+side*0.12), top-0.32), "trim")
            m.box((x-0.06, min(wall, out), top-0.38), (x+0.06, max(wall, out), top-0.26), "trim")


# ---- Builders
def box_hangar(spec, frame, bottom, high):
    m = Model()
    hx, hy = frame["length"]/2, frame["width"]/2
    eave, rise = spec["eave"], spec["rise"]
    t = 0.2
    door_w = min(frame["width"]-3.0, 24.0)
    door_h = min(eave-0.9, 6.0)
    dw = door_w/2
    # Walls: the back and the two long sides whole; the door end as jambs and a header round the opening.
    walls = [((-hx, -hy), (hx, -hy+t)), ((-hx, hy-t), (hx, hy)), ((-hx, -hy+t), (-hx+t, hy-t)),
             ((hx-t, -hy+t), (hx, -dw)), ((hx-t, dw), (hx, hy-t))]
    for (x0, y0), (x1, y1) in walls:
        m.box((x0, y0, bottom), (x1, y1, eave), "wall", {"-z":"interior"})
    m.box((hx-t, -dw, door_h), (hx, dw, eave), "wall")
    ridge = gable_roof(m, hx, hy, eave, rise, 0.3, 0.25)
    gable_triangles(m, hx, hy, eave, ridge, "wall")
    m.box((-hx-0.25, -0.25, ridge-0.02), (hx+0.25, 0.25, ridge+0.1), "trim")   # ridge cap
    # Sliding door: panels on tracks proud of the door end. Opened panels slide onto outer tracks, each over the
    # closed panel `opened` places before it, which leaves the last bays of the opening clear.
    panels = 5 if high else 4
    pw = door_w/panels
    opened = min(int(round(panels*spec.get("open", 0.0))), panels//2) if high else 0
    for k in range(panels):
        track = k-(panels-opened)+1 if k >= panels-opened else 0
        y0 = -dw+(k-opened if track else k)*pw
        x = hx+0.12+0.14*track
        m.box((x, y0+0.01, min(0.0, frame["ground_at"](x, y0+pw/2))-0.2), (x+0.12, y0+pw-0.01, door_h), "door")
    m.box((hx, -dw-0.15, door_h), (hx+0.26+0.14*opened, dw+0.15, door_h+0.22), "trim")   # slim header over the tracks
    # Personnel door on the +Y side near the door end, with a frame.
    px = hx-4.0
    m.box((px-0.5, hy, min(0.0, frame["ground_at"](px, hy))-0.2), (px+0.5, hy+0.05, 2.1), "trim", {"+y":"pdoor"})
    if high:
        m.box((px-0.8, hy, 2.3), (px+0.8, hy+0.9, 2.4), "trim")   # canopy
        for (x, y, facing) in ((px, hy, "+y"), (hx, -dw-1.0, "+x"), (hx, dw+1.0, "+x")):
            lo = (x-0.12, y, 2.6) if facing == "+y" else (x, y-0.12, door_h+0.6)
            hi = (x+0.12, y+0.15, 2.9) if facing == "+y" else (x+0.15, y+0.12, door_h+0.9)
            m.box(lo, hi, "steel", {"+z":"light", "-z":"light"})
        gutters(m, hx, hy, eave, rise, 0.3, bottom)
        # Ridge vents and two rows of skylight strips on each slope.
        for x in np.arange(-hx+3.0, hx-2.0, 6.0):
            m.box((x-0.35, -0.35, ridge+0.05), (x+0.35, 0.35, ridge+0.45), "steel")
        for side in (-1, 1):
            for frac in (0.35, 0.7):
                y = side*hy*frac
                z = ridge-rise*abs(y)/hy+0.03
                for x in np.arange(-hx+2.0, hx-3.0, 4.0):
                    m.box((x, y-0.4, z-0.02), (x+2.4, y+0.4, z+0.02), "skylight")
        # Windows on both long sides, bollards at the door corners, the interior seen through the open door.
        for side, facing in ((-1, "-y"), (1, "+y")):
            for x in (-hx*0.5, 0.0, hx*0.4):
                window(m, (x, side*hy), facing, 1.4, 1.0, 1.4)
        for y in (-dw-0.6, dw+0.6):
            m.cylinder(hx+0.8, y, min(0.0, frame["ground_at"](hx+0.8, y))-0.6, 1.1, 0.1, "yellow")
        m.box((-hx+t, -hy+t, bottom), (hx-t, hy-t, 0.0), "floor")
        for x in np.arange(-hx+4.0, hx-1.0, 6.0):
            m.box((x-0.12, -hy+t, eave-0.6), (x+0.12, hy-t, eave-0.1), "steel")   # roof trusses
        if spec.get("sign"):
            m.text(spec["sign"], 0.8, (hx+0.05, 0.0, eave+0.15), "+x", "letters")   # in the gable, clear of the header
    else:
        # Medium: eave trim strips stand in for gutters.
        drop = 0.3*rise/hy
        for side in (-1, 1):
            y_out = side*(hy+0.3)
            m.box((-hx-0.25, min(y_out, y_out+side*0.1), eave-drop-0.25), (hx+0.25, max(y_out, y_out+side*0.1), eave-drop-0.15), "trim")
    return m


def shade_hangar(spec, frame, bottom, high):
    m = Model()
    hx, hy = frame["length"]/2, frame["width"]/2
    height = spec["height"]
    t = 0.15
    m.box((-hx-0.4, -hy-0.2, height-0.35), (hx+0.4, hy+0.6, height), "trim", {"+z":"roof"})   # roof with a deep fascia
    m.box((-hx, -hy, bottom), (hx, -hy+t, height-0.35), "wall")                                # back wall
    for x in (-hx, hx-t):
        m.box((x, -hy+t, bottom), (x+t, hy-0.3, height-0.35), "wall")                          # end walls
    bays = max(1, int(round(frame["length"]/spec["bay"])))
    for k in range(bays+1):
        x = -hx+0.15+(frame["length"]-0.3)*k/bays
        m.box((x-0.13, hy-0.45, bottom), (x+0.13, hy-0.19, height-0.35), "steel")              # front columns
    m.box((-hx, hy-0.5, height-0.85), (hx, hy-0.15, height-0.35), "steel")                     # front beam
    return m


def terminal(spec, frame, bottom, high):
    """The 1H0 office as photographed: two storeys of light grey vertical-rib metal, white-trimmed single-hung
    windows, raised lettering high on the entrance gable (+X), a white glazed door with the green office sign."""
    m = Model()
    hx, hy = frame["length"]/2, frame["width"]/2
    eave, rise = spec["eave"], spec["rise"]
    air = "+y" if frame["side"]@bearing(spec["airside_faces"]) > 0 else "-y"
    sy = 1 if air == "+y" else -1
    ring = [(-hx, -hy), (hx, -hy), (hx, hy), (-hx, hy)]
    m.solid([(x, y, bottom) for x, y in ring], [(x, y, 0.15) for x, y in ring], "concrete")      # slab edge
    m.solid([(x, y, 0.15) for x, y in ring], [(x, y, eave) for x, y in ring], "wall")
    ridge = gable_roof(m, hx, hy, eave, rise, 0.25, 0.15, 0.12)
    gable_triangles(m, hx, hy, eave, ridge, "wall", 0.3)
    gutters(m, hx, hy, eave, rise, 0.25, bottom)
    sash = dict(frame="trim", hung=True)

    def door(x, y, facing):
        """White door with a glass light in its upper half, in a white frame, standing in the ground."""
        out = {"+x":(1, 0), "-x":(-1, 0), "+y":(0, 1), "-y":(0, -1)}[facing]
        sill = min(0.15, frame["ground_at"](x+out[0]*0.5, y+out[1]*0.5)-0.2)
        if facing in ("+x", "-x"):
            lo, hi = (x, y-0.5, sill), (x+out[0]*0.06, y+0.5, 2.3)
            m.box((min(lo[0], hi[0]), lo[1], lo[2]), (max(lo[0], hi[0]), hi[1], hi[2]), "door_white")
            m.box((min(x, x+out[0]*0.08), y-0.25, 1.25), (max(x, x+out[0]*0.08), y+0.25, 2.0), "glass")
            for y0, y1 in ((y-0.6, y-0.5), (y+0.5, y+0.6)):
                m.box((min(x, x+out[0]*0.09), y0, sill), (max(x, x+out[0]*0.09), y1, 2.4), "trim")
            m.box((min(x, x+out[0]*0.09), y-0.6, 2.3), (max(x, x+out[0]*0.09), y+0.6, 2.4), "trim")
        else:
            lo, hi = (x-0.5, y, sill), (x+0.5, y+out[1]*0.06, 2.3)
            m.box((lo[0], min(lo[1], hi[1]), lo[2]), (hi[0], max(lo[1], hi[1]), hi[2]), "door_white")
            m.box((x-0.25, min(y, y+out[1]*0.08), 1.25), (x+0.25, max(y, y+out[1]*0.08), 2.0), "glass")
            for x0, x1 in ((x-0.6, x-0.5), (x+0.5, x+0.6)):
                m.box((x0, min(y, y+out[1]*0.09), sill), (x1, max(y, y+out[1]*0.09), 2.4), "trim")
            m.box((x-0.6, min(y, y+out[1]*0.09), 2.3), (x+0.6, max(y, y+out[1]*0.09), 2.4), "trim")

    def light(x, y, z, facing):
        out = {"+x":(1, 0), "-x":(-1, 0), "+y":(0, 1), "-y":(0, -1)}[facing]
        if facing in ("+x", "-x"):
            m.box((min(x, x+out[0]*0.18), y-0.1, z), (max(x, x+out[0]*0.18), y+0.1, z+0.18), "steel", {"-z":"light"})
        else:
            m.box((x-0.1, min(y, y+out[1]*0.18), z), (x+0.1, max(y, y+out[1]*0.18), z+0.18), "steel", {"-z":"light"})

    # Entrance gable (+X): windows on both floors at the left, the door, the green office sign, two lights, lettering.
    for y in (-hy+2.6, hy-2.6):
        window(m, (hx, y), "+x", 1.0, 1.3, 0.9, **sash)
        window(m, (hx, y), "+x", 1.0, 1.2, 3.6, **sash)
    door(hx, 2.0, "+x")
    m.box((hx, 3.3, 1.2), (hx+0.05, 4.4, 1.95), "trim")
    m.box((hx, 3.36, 1.26), (hx+0.07, 4.34, 1.89), "office_sign")
    for y in (0.2, 0.55):
        light(hx, y, 2.55, "+x")
    lines = spec.get("sign") or []
    for k, line in enumerate(lines):
        m.text(line, 0.42, (hx+0.02, 0.6+0.4*k, eave-0.9-0.62*k), "+x", "letters")
    # Airside: windows along both floors and a door in the middle; landside: windows on both floors.
    land = "-y" if air == "+y" else "+y"
    for x in np.arange(-hx+2.0, hx-1.9, 3.6):
        if abs(x) > 1.0:
            window(m, (x, sy*hy), air, 1.0, 1.3, 0.9, **sash)
        window(m, (x, sy*hy), air, 1.0, 1.2, 3.6, **sash)
        window(m, (x, -sy*hy), land, 1.0, 1.3, 0.9, **sash)
        window(m, (x, -sy*hy), land, 1.0, 1.2, 3.6, **sash)
    door(0.0, sy*hy, air)
    light(0.0, sy*hy, 2.6, air)
    # Back gable (-X): a service door, an upper window, condensers on pads, a light.
    door(-hx, 3.5, "-x")
    window(m, (-hx, -2.0), "-x", 1.0, 1.2, 3.6, **sash)
    light(-hx, 3.5, 2.6, "-x")
    for y in (-3.0, -1.6):
        m.box((-hx-1.6, y-0.5, min(0.0, frame["ground_at"](-hx-1.1, y))-0.3), (-hx-0.6, y+0.5, 0.15), "concrete")
        m.box((-hx-1.5, y-0.45, 0.15), (-hx-0.7, y+0.45, 1.0), "frame", {"+z":"steel"})
    return m


def fit_arch(profile, span):
    """Spring height, crown and exponent p of z(y) = s + (c - s) * (1 - (2y/span)^2)^p fitted to a 12-bin profile."""
    ys = (np.arange(12)+0.5)/12*2-1
    h = np.asarray(profile, float)
    crown = float(h.max())+0.15
    best = (1e9, 0.0, 0.5)
    for spring in np.arange(0.0, 0.8*crown, 0.1):
        for power in np.arange(0.3, 1.21, 0.02):
            err = float(np.sum((spring+(crown-spring)*(1-ys**2)**power-h)**2))
            if err < best[0]:
                best = (err, float(spring), float(power))
    return best[1], crown, best[2]


def trim(profile, extent, keep=0.6):
    """Centre offset and extent of the bins at least `keep` x the profile maximum (drops low annex bins at the ends)."""
    h = np.asarray(profile, float)
    on = np.flatnonzero(h >= keep*h.max())
    lo, hi = on.min(), on.max()+1
    bin_size = extent/len(h)
    return (lo+hi)/2*bin_size-extent/2, (hi-lo)*bin_size


def ccw(ring):
    """A 2D ring in counter-clockwise order, so (dy, -dx) along each edge points outwards."""
    ring = [tuple(p) for p in ring]
    area = sum(x0*y1-x1*y0 for (x0, y0), (x1, y1) in zip(ring, ring[1:]+ring[:1]))
    return ring if area > 0 else ring[::-1]


def band(m, a, b, out, z0, z1, part, gap=0.02, depth=0.05):
    """A strip (window band) on the outside of the wall from a to b, `gap` off it so it never z-fights the wall."""
    ends = [(a[0]+(b[0]-a[0])*0.04, a[1]+(b[1]-a[1])*0.04), (b[0]-(b[0]-a[0])*0.04, b[1]-(b[1]-a[1])*0.04)]
    inner = [(x+out[0]*gap, y+out[1]*gap) for x, y in ends]
    outer = [(x+out[0]*(gap+depth), y+out[1]*(gap+depth)) for x, y in ends[::-1]]
    m.solid([(x, y, z0) for x, y in inner+outer], [(x, y, z1) for x, y in inner+outer], part)


def post(m, x, y, z_top, half, part, ground):
    """A post or bollard from below the ground at (x, y) up to z_top."""
    m.box((x-half, y-half, min(0.0, ground(x, y))-0.6), (x+half, y+half, z_top), part)


def wall_light(m, x, y, z, out):
    """Wall pack fixed to the wall surface at (x, y), facing `out` (unit 2D vector), lit underneath."""
    ox, oy = out
    ax, ay = -oy, ox
    lo = (min(x-ax*0.15, x+ax*0.15+ox*0.2), min(y-ay*0.15, y+ay*0.15+oy*0.2), z)
    hi = (max(x-ax*0.15, x+ax*0.15+ox*0.2), max(y-ay*0.15, y+ay*0.15+oy*0.2), z+0.25)
    m.box(lo, hi, "steel", {"-z":"light"})


def inside(ring, x, y):
    """Point in polygon (ray casting)."""
    hit = False
    for (ax, ay), (bx, by) in zip(ring, ring[1:]+ring[:1]):
        if (ay > y) != (by > y) and x < ax+(y-ay)*(bx-ax)/(by-ay):
            hit = not hit
    return hit


def rooftop_units(m, x0, x1, y0, y1, z, count, rng, ring=None):
    """HVAC units on a flat roof between x0..x1, y0..y1 (and inside `ring`, 3 m in), standing on it."""
    placed = 0
    for _ in range(count*20):
        if placed == count:
            break
        w, d, h = rng.uniform(1.2, 2.6), rng.uniform(1.0, 2.0), rng.uniform(0.9, 1.6)
        x, y = rng.uniform(x0+w, x1-w), rng.uniform(y0+d, y1-d)
        if ring and not all(inside(ring, x+dx, y+dy) for dx in (-w/2-3, w/2+3) for dy in (-d/2-3, d/2+3)):
            continue
        placed += 1
        m.box((x-w/2, y-d/2, z), (x+w/2, y+d/2, z+h), "frame", {"+z":"steel"})


def ramp_hangar(spec, frame, bottom, high):
    """Big hangar, doors along the +X face. Size and roof from the lidar; annexes from hero_footprints.json."""
    import random
    rng = random.Random(spec["osm_id"])
    m = Model()
    ground = frame["ground_at"]
    # Main volume from the lidar: trim low end bins (lean-tos), fit the roof (flat or a low gable either way).
    if spec.get("full"):   # built (or extended) after the lidar: the whole footprint, roof heights from the spec
        dx, depth, dy, span = 0.0, frame["length"], 0.0, frame["width"]
    else:
        dx, depth = trim(frame["profile_x"], frame["length"])
        dy, span = trim(frame["profile_y"], frame["width"])
    px, py = np.asarray(frame["profile_x"]), np.asarray(frame["profile_y"])
    hx, hy = depth/2, span/2
    x0, x1, y0, y1 = dx-hx, dx+hx, dy-hy, dy+hy
    rise_x = float(px.max()-min(px[px > 0.6*px.max()][[0, -1]]))
    rise_y = float(py.max()-min(py[py > 0.6*py.max()][[0, -1]]))
    top = float(max(px.max(), py.max()))
    gable = max(rise_x, rise_y) > 0.4
    ridge_along_y = rise_x >= rise_y            # height varies along X: the ridge runs parallel to the door face
    eave = top-max(rise_x, rise_y) if gable else top
    if "eave_m" in spec:
        eave, top, gable, ridge_along_y = spec["eave_m"], spec["ridge_m"], True, spec.get("ridge_parallel", True)
    t = 0.25
    door_h = min(eave-2.2, 0.8*eave)
    bays = max(1, int(round(span/62)))
    pocket = 3.0
    bay_w = (span-2.5-pocket*(bays-1))/bays
    # Walls: back and ends whole, the door face as pockets between bays and a header above the doors.
    for lo, hi in (((x0, y0, bottom), (x1, y0+t, eave)), ((x0, y1-t, bottom), (x1, y1, eave)),
                   ((x0, y0+t, bottom), (x0+t, y1-t, eave))):
        m.box(lo, hi, "panel", {"-z":"interior"})
    edges = [y0+t]
    for k in range(bays):
        start = y0+1.25+k*(bay_w+pocket)
        edges += [start, start+bay_w]
    edges.append(y1-t)
    for a, b in zip(edges[0::2], edges[1::2]):
        if b-a > 0.05:
            m.box((x1-t, a, bottom), (x1, b, eave), "panel")
    m.box((x1-t, y0+t, door_h), (x1, y1-t, eave), "panel")
    m.box((x1, y0+0.6, door_h), (x1+1.4, y1-0.6, door_h+1.6), "header")          # door header (the dark band)
    # Roof: flat with a parapet, or a low gable with fascia.
    if gable:
        if ridge_along_y:
            fn = lambda x, y: eave+(top-eave)*(1-abs((x-dx)/hx))
        else:
            fn = lambda x, y: eave+(top-eave)*(1-abs((y-dy)/hy))
        m.heightfield(fn, x0-0.3, x1+0.3, y0-0.3, y1+0.3, 4, 4, 0.4, "membrane", "trim", "interior")
        if ridge_along_y:
            for yy, sgn in ((y0, 1), (y1, -1)):
                tri = [(x0, yy, eave), (x1, yy, eave), (dx, yy, top-0.05)]
                m.solid(tri, [(x, yy+sgn*t, z) for x, _, z in tri], "panel")
        else:
            for xx, sgn in ((x0, 1), (x1, -1)):
                tri = [(xx, y0, eave), (xx, y1, eave), (xx, dy, top-0.05)]
                m.solid(tri, [(xx+sgn*t, y, z) for _, y, z in tri], "panel")
    else:
        m.box((x0, y0, eave-0.4), (x1, y1, eave), "interior", {"+z":"membrane"})
        for lo, hi in (((x0, y0, eave), (x1, y0+0.3, eave+0.8)), ((x0, y1-0.3, eave), (x1, y1, eave+0.8)),
                       ((x0, y0, eave), (x0+0.3, y1, eave+0.8)), ((x1-0.3, y0, eave), (x1, y1, eave+0.8))):
            m.box(lo, hi, "trim")
    # Doors: leaves on two tracks; in a high model the first bay is part-open with a lit interior.
    for k in range(bays):
        start = y0+1.25+k*(bay_w+pocket)
        leaves = max(4, int(round(bay_w/9)))
        lw = bay_w/leaves
        opened = int(round(leaves*spec.get("open", 0.35))) if (high and k == 0) else 0
        for i in range(leaves):
            track = i % 2
            ya = start+i*lw
            if i < opened:   # slid behind the closed leaves next to them
                ya = start+(opened+i)*lw
                track = 2
            x = x1+0.1+0.18*track
            m.box((x, ya+0.02, min(0.0, ground(x, ya))-0.2), (x+0.15, ya+lw-0.02, door_h), "door")
        if opened:
            gap0, gap1 = start, start+opened*lw
            m.box((x0+t, y0+t, bottom), (x1-t, y1-t, 0.0), "floor")
            for xx in np.arange(x0+5, x1-2, 8.0):
                m.box((xx-0.15, y0+t, eave-1.6), (xx+0.15, y1-t, eave-0.6), "steel")
                for yy in np.arange(gap0+3, gap1-1, 7.0):
                    m.box((xx-1.0, yy-0.3, eave-1.85), (xx+1.0, yy+0.3, eave-1.6), "steel", {"-z":"light"})
    # Bollards at the pockets and jambs, lights over the doors.
    for k in range(bays+1):
        yy = y0+1.25+k*(bay_w+pocket)-pocket/2 if 0 < k < bays else (y0+1.0 if k == 0 else y1-1.0)
        post(m, x1+0.9, yy, 1.1, 0.12, "yellow", ground)
        wall_light(m, x1+1.4, yy, door_h+0.6, (1, 0))
    # Annexes (offices, lean-tos) from the lidar: extruded with window bands on their open sides.
    for annex in ([] if spec.get("full") else frame["foot"].get("annex", [])):
        ring = ccw(frame["local"](annex["footprint"]))
        height = max(2.6, min(annex["height"], eave-0.5))
        m.extrude(ring, bottom, height, "panel_office", cap="membrane")
        if height > 3.5:
            for (ax, ay), (bx, by) in zip(ring, ring[1:]+ring[:1]):
                length = math.hypot(bx-ax, by-ay)
                mx, my = (ax+bx)/2, (ay+by)/2
                inside = x0-0.5 < mx < x1+0.5 and y0-0.5 < my < y1+0.5
                if length > 8 and not inside:
                    out = np.array([by-ay, ax-bx])/length
                    for level in np.arange(1.0, height-1.5, 3.6):
                        band(m, (ax, ay), (bx, by), out, level, level+1.3, "glass")
    if high:
        # Back wall: personnel doors with canopies, downspouts; roof units.
        for yy in np.linspace(y0+8, y1-8, max(2, int(span//45))):
            m.box((x0-0.05, yy-0.5, min(0.0, ground(x0, yy))-0.2), (x0, yy+0.5, 2.2), "trim", {"-x":"pdoor"})
            m.box((x0-1.0, yy-0.9, 2.5), (x0, yy+0.9, 2.6), "trim")
            wall_light(m, x0, yy, 2.9, (-1, 0))
        for yy in np.arange(y0+6, y1-3, 18.0):
            m.box((x0-0.18, yy-0.07, min(0.0, ground(x0, yy))-0.2), (x0-0.04, yy+0.07, eave-0.1), "trim")
        if not gable:
            rooftop_units(m, x0+4, x1-4, y0+4, y1-4, eave, max(3, int(depth*span//2500)), rng)
    return m


def arched_hangar(spec, frame, bottom, high):
    """Barrel-arched hangar; the arch spans local Y and is fitted to the lidar; door in the +X arched face."""
    m = Model()
    ground = frame["ground_at"]
    hx, hy = frame["length"]/2, frame["width"]/2
    spring, crown, power = fit_arch(frame["profile_y"], frame["width"])
    fabric = spec.get("material", "fabric") == "fabric"
    skin = "fabric" if fabric else "seam"

    def arch(y):
        return spring+(crown-spring)*max(0.0, 1-(y/hy)**2)**power
    ys = np.linspace(-hy, hy, 33)
    shell = 0.3
    outer = [(-hy, bottom)]+[(y, arch(y)) for y in ys]+[(hy, bottom)]
    inner = [(hy-shell, bottom)]+[(y*(hy-shell)/hy, arch(y)-shell) for y in ys[::-1]]+[(-hy+shell, bottom)]
    m.sweep(outer+inner, -hx, hx, skin)                                 # the hollow arched shell
    end = "fabric" if fabric else "panel"
    m.sweep(outer, -hx, -hx+0.25, end)                                   # back end wall
    door_w = (0.72 if fabric else 0.8)*2*hy
    door_h = min(arch(door_w/2)-0.6, crown-1.5)
    front = [(-hy, bottom)]+[(y, arch(y)) for y in ys]+[(hy, bottom), (door_w/2, bottom), (door_w/2, door_h),
                                                       (-door_w/2, door_h), (-door_w/2, bottom)]
    m.sweep(front, hx-0.25, hx, end)                                     # front end wall round the door
    m.box((-hx+0.25, -hy+shell, bottom), (hx-0.25, hy-shell, 0.0), "floor")
    if fabric:
        # Concrete curb along the sides, from below ground; ribs every ~5 m as raised bands over the membrane.
        for yy in (-hy, hy):
            m.box((-hx-0.2, yy-0.25, bottom-0.3), (hx+0.2, yy+0.25, 0.45), "concrete")
        if True:   # the ribs show from the air too (stripes in the imagery), so every fabric hangar has them
            for xr in np.linspace(-hx+0.2, hx-0.2, max(3, int(round(2*hx/5)))+1):
                rib = [(y, arch(y)+0.08) for y in ys]+[(hy+0.08, 0.45)]+[(y, arch(y)-0.02) for y in ys[::-1]]+[(-hy-0.08, 0.45)]
                m.sweep(rib, xr-0.12, xr+0.12, "rib")
    else:
        for yy in (-hy, hy):
            m.box((-hx, yy-0.15, bottom), (hx, yy+0.15, 1.2), "precast")
    # Door in the +X face: as wide as the arch allows, sliding leaves on two tracks.
    leaves = max(4, int(round(door_w/7)))
    lw = door_w/leaves
    opened = int(round(leaves*spec.get("open", 0.0))) if high else 0
    for i in range(leaves):
        track = i % 2
        ya = -door_w/2+i*lw
        if i < opened:
            ya, track = -door_w/2+(opened+i)*lw, 2
        x = hx+0.08+0.16*track
        m.box((x, ya+0.02, min(0.0, ground(x, ya))-0.2), (x+0.14, ya+lw-0.02, door_h), "door")
    m.box((hx, -door_w/2-0.4, door_h), (hx+0.6+0.16*(2 if opened else 1), door_w/2+0.4, door_h+0.6), "trim")
    for yy in (-door_w/2-0.3, door_w/2+0.3):
        m.box((hx, yy-0.2, bottom), (hx+0.4, yy+0.2, door_h+0.6), "trim")             # door posts
        post(m, hx+1.0, yy, 1.1, 0.12, "yellow", ground)
    # Personnel door in the back face, lights over the big door.
    m.box((-hx-0.06, -0.5, min(0.0, ground(-hx, 0))-0.2), (-hx, 0.5, 2.2), "trim", {"-x":"pdoor"})
    wall_light(m, -hx, 0.0, 2.5, (-1, 0))
    for yy in (-door_w/4, door_w/4):
        wall_light(m, hx, yy, door_h+0.9, (1, 0))
    if opened:
        for xr in np.linspace(-hx+2, hx-2, 4):
            m.box((xr-0.8, -0.3, crown-1.6), (xr+0.8, 0.3, crown-1.4), "steel", {"-z":"light"})
            m.box((xr-0.03, -0.03, crown-1.4), (xr+0.03, 0.03, crown-shell+0.02), "steel")   # hanger rod to the arch
    return m


def fire_station(spec, frame, bottom, high):
    """Apparatus hall (drive-through doors both sides) and a lower quarters block at the +X (entrance) end."""
    m = Model()
    ground = frame["ground_at"]
    hx, hy = frame["length"]/2, frame["width"]/2
    prof = np.asarray(frame["profile_x"])
    tall, low = float(np.percentile(prof, 90)), float(np.percentile(prof, 10))
    split = -hx+frame["length"]*(np.flatnonzero(prof > (tall+low)/2).max()+1)/len(prof)
    hall, quarters = tall, max(3.2, low)
    # Brick walls with a metal coping; black roofs with parapets.
    for (xa, xb), h in (((-hx, split), hall), ((split, hx), quarters)):
        m.box((xa, -hy, bottom), (xb, hy, h), "brick", {"+z":"roof_black"})
        for lo, hi in (((xa, -hy, h), (xb, -hy+0.3, h+0.6)), ((xa, hy-0.3, h), (xb, hy, h+0.6)),
                       ((xa, -hy, h), (xa+0.3, hy, h+0.6)), ((xb-0.3, -hy, h), (xb, hy, h+0.6))):
            m.box(lo, hi, "brick", {"+z":"cap"})     # parapet with a metal coping

    # Apparatus doors on both long sides, drive-through: sectional doors with a window row, aprons to the ground.
    bays = max(2, int(round((split+hx)/10.5)))
    pitch = (split+hx)/bays
    door_w, door_h = min(4.6, pitch-2.0), min(4.4, hall-1.4)
    for side in (-1, 1):
        for k in range(bays):
            xc = -hx+pitch*(k+0.5)
            yy = side*hy
            m.box((xc-door_w/2, min(yy, yy+side*0.08), 0.0), (xc+door_w/2, max(yy, yy+side*0.08), door_h), "sectional")
            m.box((xc-door_w/2+0.2, min(yy, yy+side*0.1), door_h*0.62), (xc+door_w/2-0.2, max(yy, yy+side*0.1), door_h*0.72), "glass")
            for x_edge in (xc-door_w/2-0.15, xc+door_w/2+0.15):
                m.box((x_edge-0.15, min(yy, yy+side*0.12), 0.0), (x_edge+0.15, max(yy, yy+side*0.12), door_h+0.15), "red")
                post(m, x_edge, yy+side*0.6, 1.2, 0.13, "yellow", ground)
            m.box((xc-door_w/2-0.3, min(yy, yy+side*0.12), door_h), (xc+door_w/2+0.3, max(yy, yy+side*0.12), door_h+0.3), "red")
            # Apron: slab from the door sill down to the ground 6 m out (closed solid, no gap underneath).
            drop = max(0.0, -ground(xc, yy+side*6.0))
            reach = min(18.0, max(6.0, drop/0.06))     # at most a 6 % grade down to the ground
            g_out = ground(xc, yy+side*reach)
            near, far = yy, yy+side*reach
            top_ring = [(xc-door_w/2-0.5, near, 0.0), (xc+door_w/2+0.5, near, 0.0),
                        (xc+door_w/2+0.5, far, min(0.0, g_out)+0.02), (xc-door_w/2-0.5, far, min(0.0, g_out)+0.02)]
            m.solid([(x, y, min(z, ground(x, y))-0.4) for x, y, z in top_ring], top_ring, "concrete")   # to the ground
            wall_light(m, xc, yy, door_h+0.6, (0, side))
    for yw in np.arange(-hy+3.0, hy-2.9, 4.0):   # clerestory windows high in the apparatus hall's back wall
        window(m, (-hx, yw), "-x", 2.4, 0.9, hall-2.0)
    # Quarters: windows on the sides and the entrance end, glass entrance with a canopy, flagpole.
    for side in (-1, 1):
        for xw in np.arange(split+2.0, hx-1.5, 3.2):
            window(m, (xw, side*hy), "+y" if side > 0 else "-y", 1.2, 1.2, 1.0)
    for yw in np.arange(-hy+2.5, hy-2.4, 3.0):
        if abs(yw) > 2.2:
            window(m, (hx, yw), "+x", 1.2, 1.2, 1.0)
    m.box((hx, -1.1, 0.0), (hx+0.06, 1.1, 2.4), "frame", {"+x":"glass"})
    m.box((hx, -2.0, 2.7), (hx+2.4, 2.0, 2.95), "cap")
    for yy in (-1.8, 1.8):
        post(m, hx+2.2, yy, 2.7, 0.1, "steel", ground)
    ring = [(hx, -2.0, 0.0), (hx+2.6, -2.0, 0.0), (hx+2.6, 2.0, 0.0), (hx, 2.0, 0.0)]   # entrance stoop
    m.solid([(x, y, min(0.0, ground(x, y))-0.4) for x, y, _ in ring], ring, "concrete")
    if high:
        post(m, hx+6.0, hy-3.0, 9.0, 0.06, "antenna", ground)          # flagpole
        rooftop_units(m, -hx+3, split-3, -hy+3, hy-3, hall, 3, __import__("random").Random(1))
        m.roof_text(spec.get("roof_number", ""), 6.0, (split-8.0, 0.0, hall), 0.0, "paint")
    return m


def control_tower(spec, frame, bottom, high):
    """Faceted precast shaft (narrows, then flares), wide level with a window band, neck, glazed cab, antennas."""
    m = Model()
    t = spec["tower"]
    sides = 8

    def ring(r, z, twist=math.pi/8):
        return [(r*math.cos(twist+2*math.pi*k/sides), r*math.sin(twist+2*math.pi*k/sides), z) for k in range(sides)]
    # Shaft: radius by height (bottom, waist, flare top), stacked frusta.
    zs = np.concatenate((np.linspace(bottom, t["waist_z"], 6), np.linspace(t["waist_z"], t["shaft_top"], 8)[1:]))
    def radius(z):
        if z <= t["waist_z"]:
            return t["base_r"]+(t["waist_r"]-t["base_r"])*(z-bottom)/(t["waist_z"]-bottom)
        f = (z-t["waist_z"])/(t["shaft_top"]-t["waist_z"])
        return t["waist_r"]+(t["level_r"]-0.3-t["waist_r"])*f**2.4
    for za, zb in zip(zs[:-1], zs[1:]):
        m.solid(ring(radius(za), za), ring(radius(zb), zb), "precast")
        if high:   # pilasters running up each corner of the shaft (the vertical lines in the photo)
            for k in range(sides):
                a0 = math.pi/8+2*math.pi*k/sides
                d0, d1 = radius(za)+0.25, radius(zb)+0.25
                w = 0.35
                tang = (-math.sin(a0)*w, math.cos(a0)*w)
                base0, base1 = (radius(za)-0.05, za), (radius(zb)-0.05, zb)
                m.solid([(base0[0]*math.cos(a0)-tang[0], base0[0]*math.sin(a0)-tang[1], za),
                         (base0[0]*math.cos(a0)+tang[0], base0[0]*math.sin(a0)+tang[1], za),
                         (d0*math.cos(a0)+tang[0], d0*math.sin(a0)+tang[1], za),
                         (d0*math.cos(a0)-tang[0], d0*math.sin(a0)-tang[1], za)],
                        [(base1[0]*math.cos(a0)-tang[0], base1[0]*math.sin(a0)-tang[1], zb),
                         (base1[0]*math.cos(a0)+tang[0], base1[0]*math.sin(a0)+tang[1], zb),
                         (d1*math.cos(a0)+tang[0], d1*math.sin(a0)+tang[1], zb),
                         (d1*math.cos(a0)-tang[0], d1*math.sin(a0)-tang[1], zb)], "precast")
    # Wide level: solid band, window band, roof slab with an overhang.
    lz = t["shaft_top"]
    m.solid(ring(t["level_r"], lz), ring(t["level_r"], lz+0.9), "precast")
    m.solid(ring(t["level_r"]-0.15, lz+0.9), ring(t["level_r"]-0.15, t["level_top"]-0.9), "glass")
    band = ring(t["level_r"]-0.15, 0.0)
    for k in range(sides):   # mullions on the faces of the glass band: at its corners and mid-faces
        (ax, ay, _), (bx, by, _) = band[k], band[(k+1) % sides]
        for f in (0.0, 0.5):
            x, y = ax+(bx-ax)*f, ay+(by-ay)*f
            m.box((x-0.09, y-0.09, lz+0.9), (x+0.09, y+0.09, t["level_top"]-0.9), "frame")
    m.solid(ring(t["level_r"]+0.4, t["level_top"]-0.9), ring(t["level_r"]+0.4, t["level_top"]), "precast")
    # Neck and cab: glass leaning outwards, mullions, a deep roof, a catwalk rail.
    m.solid(ring(t["neck_r"], t["level_top"]), ring(t["neck_r"], t["cab_z"]), "precast")
    m.solid(ring(t["cab_r"]+0.3, t["cab_z"]), ring(t["cab_r"]+0.3, t["cab_z"]+0.6), "precast")
    m.solid(ring(t["cab_r"], t["cab_z"]+0.6), ring(t["cab_r"]+0.9, t["cab_top"]-0.5), "glass")
    for k in range(sides):
        a0 = math.pi/8+2*math.pi*k/sides
        for r0, r1 in ((t["cab_r"], t["cab_r"]+0.9),):
            p0 = (r0*math.cos(a0), r0*math.sin(a0), t["cab_z"]+0.6)
            p1 = (r1*math.cos(a0), r1*math.sin(a0), t["cab_top"]-0.5)
            d = np.array([-math.sin(a0), math.cos(a0)])*0.09
            m.solid([(p0[0]-d[0], p0[1]-d[1], p0[2]), (p0[0]+d[0], p0[1]+d[1], p0[2]),
                     (p0[0]+d[0]+math.cos(a0)*0.12, p0[1]+d[1]+math.sin(a0)*0.12, p0[2]),
                     (p0[0]-d[0]+math.cos(a0)*0.12, p0[1]-d[1]+math.sin(a0)*0.12, p0[2])],
                    [(p1[0]-d[0], p1[1]-d[1], p1[2]), (p1[0]+d[0], p1[1]+d[1], p1[2]),
                     (p1[0]+d[0]+math.cos(a0)*0.12, p1[1]+d[1]+math.sin(a0)*0.12, p1[2]),
                     (p1[0]-d[0]+math.cos(a0)*0.12, p1[1]-d[1]+math.sin(a0)*0.12, p1[2])], "frame")
    m.solid(ring(t["cab_r"]+1.5, t["cab_top"]-0.5), ring(t["cab_r"]+1.5, t["cab_top"]), "precast", cap="roof_black")
    # Roof equipment: a raised plinth, antenna masts and a radar bar.
    m.solid(ring(2.2, t["cab_top"]), ring(2.2, t["cab_top"]+0.8), "frame")
    for k, (r, a, h) in enumerate(((3.4, 0.3, 4.0), (3.6, 2.0, 3.2), (3.2, 3.6, 3.6), (3.5, 5.0, 2.8), (0.0, 0.0, 2.6))):
        x, y = r*math.cos(a), r*math.sin(a)
        m.box((x-0.06, y-0.06, t["cab_top"]-0.05), (x+0.06, y+0.06, t["cab_top"]+h), "antenna")
    m.box((-1.6, -0.12, t["cab_top"]+2.6), (1.6, 0.12, t["cab_top"]+2.85), "antenna")
    return m


def vaulted_terminal(spec, frame, bottom, high):
    """Row of groin-vault shells (from the lidar crown band) on lower masses from the lidar levels."""
    m = Model()
    f = frame["foot"]
    # Lower masses: every lidar level under the vault crowns, extruded flat with a parapet.
    vault_level = max(level["height"] for level in f["levels"])
    for level in f["levels"]:
        ring = ccw(frame["local"](level["footprint"]))
        if level["height"] >= vault_level-0.5 or abs(sum(x0*y1-x1*y0 for (x0, y0), (x1, y1) in zip(ring, ring[1:]+ring[:1])))/2 < 150:
            continue
        m.extrude(ring, bottom, level["height"], "precast", cap="roof_grey")
    # Vaults: the crown band is the longest peak; it holds `vaults` shells side by side.
    band = max(f["peaks"], key=lambda p: p["length"])
    centre = np.asarray(frame["local"]([band["centre"]])[0])
    axis = np.asarray(frame["local"]([np.asarray(f["centre"])+np.asarray(band["axis"])])[0])
    axis = axis/np.linalg.norm(axis)
    count = spec["vaults"]
    pitch = band["length"]/count
    a = pitch/2-spec.get("gap", 3.0)/2
    crown, spring = band["top"], spec.get("spring", 2.5)
    power = spec.get("power", 0.5)
    g = lambda t_: max(0.0, 1-(t_/a)**2)**power
    angle = math.atan2(axis[1], axis[0])
    for k in range(count-1):   # glazed valley between neighbouring vaults, pier to pier, up to the shells
        gx, gy = centre+axis*(k+1-count/2)*pitch
        valley = Model()
        valley.box((-pitch/2+a, -a+0.9, bottom), (pitch/2-a, a-0.9, spring+0.2), "glass")
        ca, sa = math.cos(angle), math.sin(angle)
        for v in valley.bm.verts:
            x, y, z = v.co
            v.co = Vector((gx+x*ca-y*sa, gy+x*sa+y*ca, z))
        lookup = {v: m.bm.verts.new(v.co) for v in valley.bm.verts}
        for face in valley.bm.faces:
            m.parts[m.bm.faces.new([lookup[v] for v in face.verts])] = valley.parts[face]
        valley.bm.free()
    for k in range(count):
        cx, cy = centre+axis*(k-(count-1)/2)*pitch
        shell = Model()
        fn = lambda x, y: spring+(crown-spring)*max(g(x), g(y))
        shell.heightfield(fn, -a-0.6, a+0.6, -a-0.6, a+0.6, 24, 24, 0.45, "seam", "soffit", "soffit", crease=True)
        for su in (-1, 1):   # glazed arches under each face, mullions every 2.4 m
            for axis_x in (True, False):
                pts = [(-a+0.8+i*(2*a-1.6)/40) for i in range(41)]
                prof = [(u, 0.0) for u in (pts[0],)]+[(u, fn(su*(a-0.9), u) - 0.5 if axis_x else fn(u, su*(a-0.9))-0.5) for u in pts]+[(pts[-1], 0.0)]
                ring = [(u, z) for u, z in prof]
                verts = []
                for u, z in ring:
                    verts.append((su*(a-0.9), u, z) if axis_x else (u, su*(a-0.9), z))
                inner = [(x-su*0.1, y, z) if axis_x else (x, y-su*0.1, z) for x, y, z in verts]
                shell.solid(verts, inner, "glass")
                for u in np.arange(-a+2.0, a-1.9, 2.4):
                    zt = (fn(su*(a-0.9), u) if axis_x else fn(u, su*(a-0.9)))-0.5
                    if axis_x:
                        shell.box((su*(a-0.9)-0.08, u-0.06, 0.0), (su*(a-0.9)+0.08, u+0.06, zt), "frame")
                    else:
                        shell.box((u-0.06, su*(a-0.9)-0.08, 0.0), (u+0.06, su*(a-0.9)+0.08, zt), "frame")
        for sx in (-1, 1):
            for sy in (-1, 1):
                shell.box((sx*a-0.9, sy*a-0.9, bottom), (sx*a+0.9, sy*a+0.9, spring+0.6), "soffit")
        shell.box((-a+0.7, -a+0.7, bottom), (a-0.7, a-0.7, 0.0), "precast", {"+z":"floor"})   # lower level under the hall
        # Place the shell: rotate about Z by the band angle and move it to its spot.
        ca, sa = math.cos(angle), math.sin(angle)
        for v in shell.bm.verts:
            x, y, z = v.co
            v.co = Vector((cx+x*ca-y*sa, cy+x*sa+y*ca, z))
        lookup = {v: m.bm.verts.new(v.co) for v in shell.bm.verts}
        for face in shell.bm.faces:
            m.parts[m.bm.faces.new([lookup[v] for v in face.verts])] = shell.parts[face]
        shell.bm.free()
    return m


def concourse_terminal(spec, frame, bottom, high):
    """Terminal hall: curved roof falling away from the landside (+X), fitted to the lidar; glazed front, canopy."""
    m = Model()
    hx, hy = frame["length"]/2, frame["width"]/2
    prof = np.asarray(frame["profile_x"])
    xs = (np.arange(12)+0.5)/12*2*hx-hx
    coef = np.polyfit(xs, prof, 2)
    roof = lambda x, y: float(np.polyval(coef, x))
    eave_lo = roof(-hx, 0)-0.6
    # Walls up to the roof line: precast on the ends and airside, glass on the landside.
    m.box((-hx, -hy, bottom), (-hx+0.4, hy, eave_lo), "precast")
    for yy in (-hy, hy-0.4):
        ring = [(-hx, bottom), (hx, bottom), (hx, roof(hx, 0)-0.6)]+[(x, roof(x, 0)-0.6) for x in np.linspace(hx, -hx, 9)[1:]]
        m.solid([(x, yy, z) for x, z in ring], [(x, yy+0.4, z) for x, z in ring], "precast")
    m.box((hx-0.1, -hy+0.4, bottom), (hx, hy-0.4, roof(hx, 0)-0.6), "glass")
    for yy in np.arange(-hy+1.5, hy-1.4, 1.5):
        m.box((hx, yy-0.05, bottom), (hx+0.12, yy+0.05, roof(hx, 0)-0.6), "frame")
    for zz in np.arange(3.0, roof(hx, 0)-0.8, 3.0):
        m.box((hx, -hy+0.4, zz-0.05), (hx+0.1, hy-0.4, zz+0.05), "frame")
    m.heightfield(roof, -hx-1.0, hx+3.0, -hy-1.0, hy+1.0, 12, 4, 0.6, "membrane", "trim", "soffit")
    for k in range(8):   # skylight strips across the roof
        yy = -hy+hy*0.5+k*(hy/7)
        m.heightfield(lambda x, y: roof(x, y)+0.12, -hx*0.6, hx*0.4, yy-0.8, yy+0.8, 6, 1, 0.12, "skylight", "frame", "frame")
    # Entrance plaza out to the canopy posts, entrance doors and the canopy on the landside.
    m.box((hx, -hy*0.78, bottom), (hx+6.2, hy*0.78, 0.0), "concrete")
    for yy in np.linspace(-hy*0.6, hy*0.6, 5):
        m.box((hx, yy-1.0, 0.0), (hx+0.15, yy+1.0, 2.6), "frame", {"+x":"glass"})
    m.box((hx, -hy*0.75, 5.0), (hx+6.0, hy*0.75, 5.4), "trim")
    for yy in np.linspace(-hy*0.7, hy*0.7, 6):
        post(m, hx+5.6, yy, 5.0, 0.2, "frame", frame["ground_at"])
    return m


def flat_building(spec, frame, bottom, high):
    """Lidar roof levels extruded flat, with parapets, window bands on long open walls and rooftop units."""
    import random
    rng = random.Random(spec["osm_id"])
    m = Model()
    f = frame["foot"]
    tallest = max(level["height"] for level in f["levels"])
    for level in f["levels"]:
        ring = ccw(frame["local"](level["footprint"]))
        area = abs(sum(x0*y1-x1*y0 for (x0, y0), (x1, y1) in zip(ring, ring[1:]+ring[:1])))/2
        if area < 150:
            continue
        h = level["height"]
        roof_part = "roof_grey"   # flat airport roofs: dark grey, darker than the walls (kstl_birds_eye.png)
        m.extrude(ring, bottom, h, "panel_office", cap=roof_part)
        for (ax, ay), (bx, by) in zip(ring, ring[1:]+ring[:1]):
            length = math.hypot(bx-ax, by-ay)
            if length < 1.0:
                continue
            out = np.array([by-ay, ax-bx])/length
            # Parapet: a low strip along every edge.
            lo = [(ax, ay), (bx, by)]
            m.solid([(x, y, h) for x, y in lo]+[(x-out[0]*0.3, y-out[1]*0.3, h) for x, y in lo[::-1]],
                    [(x, y, h+0.9) for x, y in lo]+[(x-out[0]*0.3, y-out[1]*0.3, h+0.9) for x, y in lo[::-1]], "cap")
            if length > 12 and h > 6:
                for level_z in np.arange(1.2, h-2.0, 4.2):
                    band(m, (ax, ay), (bx, by), out, level_z, level_z+1.6, "glass")
        xs, ys = [p[0] for p in ring], [p[1] for p in ring]
        if max(xs)-min(xs) > 20 and max(ys)-min(ys) > 20:
            rooftop_units(m, min(xs)+3, max(xs)-3, min(ys)+3, max(ys)-3, h, int(area//900), rng, ring)
    # Entrance canopy on the +X side, mid-way.
    hx = frame["length"]/2
    m.box((hx, -4.0, 3.6), (hx+3.5, 4.0, 3.9), "cap")
    for yy in (-3.6, 3.6):
        post(m, hx+3.2, yy, 3.6, 0.12, "frame", frame["ground_at"])
    return m


BUILDERS = {"box_hangar":box_hangar, "shade_hangar":shade_hangar, "terminal":terminal, "ramp_hangar":ramp_hangar,
            "arched_hangar":arched_hangar, "fire_station":fire_station, "control_tower":control_tower,
            "vaulted_terminal":vaulted_terminal, "concourse_terminal":concourse_terminal, "flat_building":flat_building}
summary = {}
for spec in SPECS:
    if args.only and spec["slug"] not in args.only:
        continue
    path = OUT / f"{spec['slug']}.blend"
    if spec["builder"] == "hand":   # modelled by hand in its asset file; never rebuilt
        print("HAND", path.name, "(modelled by hand)" if path.exists() else "MISSING: model it by hand", flush=True)
        continue
    if args.keep and path.exists():
        print("KEEP", path.name, flush=True)
        continue
    bpy.ops.wm.read_factory_settings(use_empty=True)
    triangles = 0
    for entry in spec["buildings"]:
        merged = {**spec, **entry}
        f = model_frame(entry, merged)
        bottom = f["base"]
        collection = bpy.data.collections.new(f"{spec['slug']} {entry['osm_id']}")
        bpy.context.scene.collection.children.link(collection)
        model = BUILDERS[spec["builder"]](merged, f, bottom, spec["tier"] == "high")
        _, count = model.finish(f"{spec['name']} [{entry['osm_id']}] [{spec['tier']}]", palette(entry.get("roof") or f["foot"]["roof_rgb"]), collection)
        collection["placement"] = [float(f["centre"][0]), float(f["centre"][1]), float(f["floor"]), f["heading"]]
        collection["osm_id"] = entry["osm_id"]
        collection["tier"] = spec["tier"]
        triangles += count
    bpy.ops.wm.save_as_mainfile(filepath=str(path), relative_remap=True, compress=True)
    summary[spec["slug"]] = (spec["tier"], len(spec["buildings"]), triangles)
    print("SAVED", path.name, spec["tier"], f"{len(spec['buildings'])} buildings, {triangles} triangles", flush=True)
print("SUMMARY", json.dumps(summary), flush=True)
