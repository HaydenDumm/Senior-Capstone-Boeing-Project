"""Place prepared GIS fixtures into a COPY of an existing airport Blender scene.

Open blender/<ICAO>/<ICAO>.blend, then open and run this script in Scripting.
CLI: blender --background blender/1H0/1H0.blend --python <script> -- 1H0
Output: blender/<ICAO>/<ICAO>_lighting_preview.blend (original untouched).
Static colour preview only: PAPI optics and flashing are not yet implemented.
"""
import argparse
from collections import Counter
import json
import math
from pathlib import Path
import sys
import uuid

import bpy
from mathutils import Vector

PREFIX = 'AirportLight__'
GENERATED = 'Airport lighting - generated preview'
COLORS = {'WHITE': (0.88, 0.95, 1.0), 'YELLOW': (1.0, 0.58, 0.025),
          'RED': (1.0, 0.012, 0.008), 'GREEN': (0.012, 1.0, 0.08),
          'BLUE': (0.02, 0.12, 1.0), 'OFF': (0.07, 0.07, 0.07)}
FAMILIES = {'RUNWAY_ELEVATED', 'RUNWAY_INSET', 'REIL', 'PAPI',
            'APPROACH_ELEVATED', 'APPROACH_INSET', 'TAXIWAY_EDGE', 'VASI'}


def arguments():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('icao', nargs='?', choices=('1H0', 'KSUS', 'KSTL'))
    parser.add_argument('--force', action='store_true', help='Replace an existing preview file only')
    return parser.parse_args(sys.argv[sys.argv.index('--')+1:] if '--' in sys.argv else [])


def locate_scene(args):
    if not bpy.data.filepath:
        raise RuntimeError('Open the original airport .blend before running this script.')
    original = Path(bpy.data.filepath).resolve()
    icao = args.icao or original.stem
    if icao not in ('1H0', 'KSUS', 'KSTL') or original.name != icao+'.blend':
        raise RuntimeError('Open the original 1H0.blend, KSUS.blend or KSTL.blend, not the asset library or a preview.')
    root = next((p for p in original.parents if (p/'gis/Team_Boeing_STL/_build/airfield.py').is_file()), None)
    if root is None:
        raise RuntimeError('Could not locate repository from the opened airport file.')
    work = root/'gis/Team_Boeing_STL/_working/terrain'/icao
    output = original.with_name(icao+'_lighting_preview.blend')
    if output.exists() and not args.force:
        raise FileExistsError(f'Preview already exists: {output}. Rename it first or use --force.')
    return root, icao, work, output


def beam_colors(f):
    """Map outward beam bearings onto the asset's +Y and -Y lenses."""
    if f['fixture_family'] in ('PAPI', 'VASI'):
        return ('WHITE', 'OFF', 'OFF')  # optics deliberately deferred
    front = rear = omni = 'OFF'
    heading = f['facing_grid_deg']
    for beam in f['beams']:
        color = beam['color']
        if color not in COLORS or color == 'OFF':
            raise ValueError(f"{f['id']}: unsupported beam color {color}")
        bearing = beam['bearing_grid_deg']
        if bearing is None:
            omni = color
        elif heading is None:
            raise ValueError(f"{f['id']}: directional beam without heading")
        else:
            delta = abs((bearing-heading+180)%360-180)
            if delta < 1:
                if front != 'OFF' and front != color:
                    raise ValueError(f"{f['id']}: conflicting front colors")
                front = color
            elif abs(delta-180) < 1:
                if rear != 'OFF' and rear != color:
                    raise ValueError(f"{f['id']}: conflicting rear colors")
                rear = color
            else:
                raise ValueError(f"{f['id']}: beam is not aligned to asset axes")
    return front, rear, omni


def read_plan(work, icao, scene):
    data = json.loads((work/f'{icao}_lighting_preview.json').read_text(encoding='utf-8'))
    if data.get('schema_version') != 1 or data.get('airport') != icao or data.get('crs') != 'EPSG:32615':
        raise ValueError('Wrong lighting JSON version, airport or CRS')
    if data['summary'].get('plan_only'):
        raise ValueError('Run prepare_lighting.py without --plan-only')
    for key in ('origin_easting', 'origin_northing', 'origin_elevation'):
        actual = scene.get('terrain_'+key)
        if actual is None or not math.isclose(float(actual), float(data[key]), abs_tol=0.001, rel_tol=0):
            raise ValueError(f'Scene and lighting origin mismatch: {key}: {actual} vs {data[key]}')
    if scene.get('terrain_crs') != data['crs'] or scene.get('terrain_vertical_exaggeration', 1.0) != 1.0:
        raise ValueError('Scene CRS or vertical exaggeration does not match the prepared data')
    seen = set()
    for f in data['fixtures']:
        if f['id'] in seen or f['fixture_family'] not in FAMILIES:
            raise ValueError(f"Duplicate ID or unsupported fixture: {f['id']}")
        seen.add(f['id'])
        if len(f['position_local_m']) != 3 or not all(isinstance(v,(int,float)) and math.isfinite(v) for v in f['position_local_m']):
            raise ValueError(f"{f['id']}: invalid 3D position")
        angle = f['rotation_z_deg']
        if angle is not None and not math.isfinite(angle):
            raise ValueError(f"{f['id']}: invalid orientation")
        beam_colors(f)
    if not seen or len(seen) != data['summary']['fixture_placements']:
        raise ValueError('Fixture count mismatch or empty placement plan')
    return data


class SurfaceSampler:
    """Cast only onto visible airport terrain/pavement mesh objects, not buildings or guides."""
    def __init__(self, scene):
        depsgraph = bpy.context.evaluated_depsgraph_get()
        self.surfaces = []
        for name in ('01_TERRAIN', '02_RUNWAYS', '03_TAXIWAYS'):
            col = bpy.data.collections.get(name)
            if col is None:
                raise RuntimeError(f'Missing scene collection {name}')
            for ob in col.all_objects:
                if ob.type != 'MESH' or ob.hide_render or not ob.visible_get():
                    continue
                if any(word in ob.name.lower() for word in ('guide','reference','centerline','centreline')):
                    continue
                ev = ob.evaluated_get(depsgraph)
                matrix = ev.matrix_world.copy()
                corners = [matrix @ Vector(corner) for corner in ev.bound_box]
                bounds = (min(p.x for p in corners), max(p.x for p in corners),
                          min(p.y for p in corners), max(p.y for p in corners))
                self.surfaces.append((ev, matrix, matrix.inverted(), bounds, name))
        if not any(s[-1] == '01_TERRAIN' for s in self.surfaces):
            raise RuntimeError('No visible terrain mesh found. Make airport terrain and pavement visible.')

    def sample(self, x, y, z):
        hits = []
        start = Vector((x,y,z+10))
        for ob, matrix, inverse, bounds, group in self.surfaces:
            x0,x1,y0,y1 = bounds
            if not (x0-0.001 <= x <= x1+0.001 and y0-0.001 <= y <= y1+0.001):
                continue
            direction = (inverse.to_3x3() @ Vector((0,0,-1))).normalized()
            hit, local, _, _ = ob.ray_cast(inverse @ start, direction)
            if hit:
                world = matrix @ local
                if abs(world.z-z) <= 2.0:
                    hits.append((world.z, ob.name, group))
        if not hits:
            raise ValueError(f'No matching surface near local position ({x:.2f}, {y:.2f}, {z:.2f})')
        return max(hits, key=lambda h:h[0])


def make_material(color):
    mat = bpy.data.materials.new(PREFIX+'Preview_'+color)
    rgba = (*COLORS[color],1)
    mat.diffuse_color = rgba
    mat.use_nodes = True
    bsdf = mat.node_tree.nodes.get('Principled BSDF')
    bsdf.inputs['Base Color'].default_value = rgba
    bsdf.inputs['Roughness'].default_value = 0.25
    bsdf.inputs['Emission Color'].default_value = rgba
    bsdf.inputs['Emission Strength'].default_value = 0 if color=='OFF' else 8
    return mat


def build_variant(base, colors, materials):
    front,rear,omni = colors
    variant = bpy.data.collections.new(base.name+'__'+'_'.join(colors))
    variant.use_fake_user = True
    roles = {'lens_front':front, 'lens_rear':rear, 'lens_omni':omni, 'lens_papi':front, 'lens_vasi': front}
    for part in base.objects:
        clone = part.copy()
        variant.objects.link(clone)
        role = part.get('light_part_role')
        if role in roles:
            # Use object-linked material slots so variants share mesh geometry.
            slot = clone.material_slots[0]
            slot.link = 'OBJECT'
            slot.material = materials[roles[role]]
    return variant


def main():
    args = arguments()
    root, icao, work, output = locate_scene(args)
    scene = bpy.context.scene
    lighting = bpy.data.collections.get('07_LIGHTING')
    if lighting is None or not any(c == lighting for c in scene.collection.children_recursive):
        raise RuntimeError('Missing airport 07_LIGHTING collection')
    if bpy.data.collections.get(GENERATED) or any(c.name.startswith(PREFIX) for c in bpy.data.collections):
        raise RuntimeError('Generated lighting or asset collections already exist. Reopen the original airport file.')
    data = read_plan(work, icao, scene)
    library = root/'blender/assets/lighting/airport_lighting.blend'
    if not library.is_file():
        raise FileNotFoundError(library)
    # Preflight and sample surfaces before appending anything to the current scene.
    sampler = SurfaceSampler(scene)
    placements = []
    for f in data['fixtures']:
        x,y,z = f['position_local_m']
        surface_z, surface_name, group = sampler.sample(x,y,z)
        placements.append((f,x,y,surface_z,surface_name,group))
    print(f'{icao}: sampled {len(placements)} fixture positions', flush=True)
    needed = {PREFIX+f['fixture_family'] for f in data['fixtures']}
    with bpy.data.libraries.load(str(library), link=False) as (source,dest):
        if not needed.issubset(source.collections):
            raise RuntimeError(f'Missing asset families: {needed-set(source.collections)}')
        dest.collections = sorted(needed)
    bases = {c.name:c for c in dest.collections if c is not None}
    if set(bases) != needed:
        raise RuntimeError('Asset append did not return all requested collections')
    materials = {c:make_material(c) for c in COLORS}
    generated = bpy.data.collections.new(GENERATED)
    lighting.children.link(generated)
    generated['preview_only'] = True
    generated['source_json'] = str((work/f'{icao}_lighting_blender.json').relative_to(root))
    groups, variants, stats = {}, {}, Counter()
    for f,x,y,z,surface_name,group in placements:
        family = f['fixture_family']
        colors = beam_colors(f)
        key = (family,colors)
        if key not in variants:
            variants[key] = build_variant(bases[PREFIX+family],colors,materials)
        name = f['light_group']
        if name not in groups:
            groups[name] = bpy.data.collections.new('Generated '+name)
            generated.children.link(groups[name])
        ob = bpy.data.objects.new('Fixture '+f['id'],None)
        ob.instance_type = 'COLLECTION'
        ob.instance_collection = variants[key]
        ob.empty_display_size = 0.08
        ob.location = (x,y,z+0.002)
        ob.rotation_euler.z = math.radians(f['rotation_z_deg'] or 0)
        groups[name].objects.link(ob)
        ob['source_id'] = f['source_id']
        ob['fixture_family'] = family
        ob['light_type'] = f['light_type']
        ob['verified'] = int(f.get('verified') or 0)
        ob['surface_object'] = surface_name
        ob['surface_offset_m'] = z-f['position_local_m'][2]
        ob['beams_json'] = json.dumps(f['beams'])
        ob['flashing_pending'] = any(b.get('flashing') for b in f['beams'])
        ob['papi_optics_pending'] = family=='PAPI'
        ob['vasi_optics_pending'] = family == 'VASI'
        stats[name] += 1
    generated['fixture_count'] = len(placements)
    generated['deferred_records'] = len(data['deferred'])
    bpy.context.view_layer.update()
    # Normal Save As (copy), not the partial library writer that previously crashed.
    # Save beside original so any relative external texture/library paths remain valid.
    temp = output.with_name(output.stem+'.'+uuid.uuid4().hex+'.tmp.blend')
    result = bpy.ops.wm.save_as_mainfile(filepath=str(temp), check_existing=False,
                                        relative_remap=False, compress=True, copy=True)
    if 'FINISHED' not in result or not temp.is_file() or temp.stat().st_size == 0:
        raise RuntimeError('Preview save failed')
    if output.exists() and not args.force:
        raise FileExistsError(f'Preview appeared during save; temporary copy remains: {temp}')
    temp.replace(output)
    print(f'{icao}: {len(placements)} fixtures, {len(variants)} shared variants, {len(data["deferred"])} deferred')
    print(dict(stats))
    print(f'Saved preview (original file unchanged): {output}', flush=True)


if __name__ == '__main__':
    main()
