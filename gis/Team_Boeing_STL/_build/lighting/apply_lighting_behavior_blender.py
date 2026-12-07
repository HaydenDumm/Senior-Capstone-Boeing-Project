"""Add view-dependent optical behavior to an existing airport lighting preview.

Run in Blender 5.x: open blender/<ICAO>/<ICAO>_lighting_preview.blend,
then Scripting > Open this file > Run Script. Reopen the saved behavior copy.
CLI (from repository root):
  blender --background blender/1H0/1H0_lighting_preview.blend --python \
    gis/Team_Boeing_STL/_build/lighting/apply_lighting_behavior_blender.py -- 1H0
Optional after --: --force, --test-end 16, --no-test-cameras.

Uses the existing prepared plan and collection instances; does not move fixtures
or edit source GIS, the asset file, or the input .blend on disk. Creates
<ICAO>_lighting_behavior.blend beside the preview. Optical angles and flash
rates are nominal simulation approximations, not certified photometric models.
"""
import argparse
from collections import Counter, defaultdict
import json
import math
from pathlib import Path
import sys
import uuid

import bpy
from mathutils import Vector

AIRPORTS = ('1H0', 'KSUS', 'KSTL')
GENERATED = 'Airport lighting - generated preview'
PREFIX = 'AirportBehavior__'
# Set True only to intentionally replace an existing BEHAVIOR output file.
OVERWRITE_OUTPUT = False
CREATE_TEST_CAMERAS = True
TEST_RUNWAY_END = None  # e.g. '16'; None selects first complete PAPI installation

COLORS = {'WHITE': (0.88, 0.95, 1.0), 'RED': (1.0, 0.012, 0.008),
          'GREEN': (0.012, 1.0, 0.08), 'YELLOW': (1.0, 0.58, 0.025),
          'BLUE': (0.02, 0.12, 1.0), 'OFF': (0.0, 0.0, 0.0)}
# Preview angular coverage: NOT equipment-specific beam distributions.
HALF_ANGLES = {'EDGE': 88.0, 'CENTERLINE': 80.0, 'THRESHOLD_END': 80.0,
               'THRESHOLD': 80.0, 'END': 80.0, 'TDZ': 75.0,
               'REIL': 30.0, 'APPROACH': 35.0, 'PAPI': 20.0, 'VASI': 10.0}
REIL_RATE_HZ = 2.0  # nominal 120 flashes/min; both fixtures use the same clock
REIL_DUTY = 0.16   # visually extended pulse, NOT measured strobe duration
SEQUENCE_RATE_HZ = 2.0
SEQUENCE_SWEEP = 0.75  # fraction of period in which the sequence travels inward


def arguments():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('icao', nargs='?', choices=AIRPORTS)
    p.add_argument('--force', action='store_true')
    p.add_argument('--test-end', default=TEST_RUNWAY_END)
    p.add_argument('--no-test-cameras', action='store_true')
    return p.parse_args(sys.argv[sys.argv.index('--')+1:] if '--' in sys.argv else [])


def locate(args):
    if not bpy.data.filepath:
        raise RuntimeError('Open the saved airport lighting preview before running this script.')
    src = Path(bpy.data.filepath).resolve()
    icao = args.icao or next((a for a in AIRPORTS if src.name == a+'_lighting_preview.blend'), None)
    if icao not in AIRPORTS or src.name != icao+'_lighting_preview.blend':
        raise RuntimeError('Open <ICAO>_lighting_preview.blend, not the original airport or asset library.')
    root = next((p for p in src.parents if (p/'gis/Team_Boeing_STL/_build/airfield.py').is_file()), None)
    if root is None:
        raise RuntimeError('Could not locate repository from the open preview.')
    output = src.with_name(icao+'_lighting_behavior.blend')
    force = args.force or OVERWRITE_OUTPUT
    if output.exists() and not force:
        raise FileExistsError(f'{output} already exists. Rename it first or use --force.')
    return root, icao, output, force


def save_copy(output, force):
    """Normal Save As, not libraries.write (which previously crashed Blender)."""
    temp = output.with_name(output.stem+'.'+uuid.uuid4().hex+'.tmp.blend')
    result = bpy.ops.wm.save_as_mainfile(filepath=str(temp), check_existing=False,
                                        relative_remap=False, compress=True, copy=True)
    if 'FINISHED' not in result or not temp.is_file() or not temp.stat().st_size:
        raise RuntimeError(f'Could not save behavior copy: {temp}')
    if output.exists() and not force:
        raise FileExistsError(f'Output appeared during the save. Temporary copy: {temp}')
    temp.replace(output)


def angle_delta(a, b):
    return abs((a-b+180.0) % 360.0-180.0)


def heading_vector(bearing):
    """Unit XY vector for clockwise bearing from grid north, in world space."""
    t = math.radians(bearing)
    return (math.sin(t), math.cos(t), 0.0)


def papi_switch_angle(glide_angle, unit):
    """The source numbers units from inboard (highest aim) to outboard."""
    offsets = {1: 0.5, 2: 1.0/6.0, 3: -1.0/6.0, 4: -0.5}
    if unit not in offsets or not math.isfinite(glide_angle) or not 0 < glide_angle < 10:
        raise ValueError('Unsupported four-unit PAPI number or glide angle')
    return glide_angle + offsets[unit]


def installation_key(f):
    a = f['attributes']
    return (str(a.get('ref')), str(a.get('end_id')))


def sequence_timings(fixtures):
    """Nominal approach sweeps: greatest station (outermost) flashes first.

    The present preparation pipeline imports only supported individual lamps;
    missing bars remain deferred. This is a visualization timing model.
    """
    groups = defaultdict(list)
    for f in fixtures:
        if f['light_group'] == 'APPROACH' and f['light_type'] == 'SEQ_FLASHER':
            station = float(f['attributes']['station_ft'])
            if not math.isfinite(station) or station < 0:
                raise ValueError(f"Invalid flasher station: {f['id']}")
            groups[installation_key(f)].append((station, f['id']))
    result = {}
    for rows in groups.values():
        stations = sorted({s for s, _ in rows}, reverse=True)
        # Allow co-stationed lamps to flash together; do not invent duplicate stations.
        step = SEQUENCE_SWEEP / len(stations)
        phases = {s: i*step for i, s in enumerate(stations)}
        duty = min(0.16, max(0.10, step*1.15))
        for station, ident in rows:
            result[ident] = (SEQUENCE_RATE_HZ, round(phases[station], 8), duty)
    return result


def optical_specs(f, sequences):
    """Return role -> (color, world bearing, half-angle, PAPI aim, flash timing).

    The +Y and -Y roles are the real roles on our generated mesh parts.
    World bearings are read from the actual preparation plan. No guessed runway
    heading or material name is used to decide which color faces the approach.
    """
    off = ('OFF', None, None, None, None)
    specs = dict.fromkeys(('lens_front', 'lens_rear', 'lens_omni', 'lens_papi', 'lens_vasi'), off)
    face = f['facing_grid_deg']
    kind = f['light_type']
    if f['fixture_family'] == 'PAPI':
        a = f['attributes']
        if str(a.get('vgsi', '')).upper() not in ('P4L', 'P4R') or face is None:
            raise ValueError(f"Unsupported PAPI fixture {f['id']}")
        aim = papi_switch_angle(float(a['angle_deg']), int(kind))
        specs['lens_papi'] = ('PAPI', round(float(face)%360, 7), HALF_ANGLES['PAPI'], round(aim, 7), None)
        return specs
    # Dynamic optical behavior for two-box VASI installations.
    if f['fixture_family'] == 'VASI':
        attrs = f['attributes']
        vgsi = str(attrs.get('vgsi', '')).upper()
        if vgsi not in ('V2L', 'V2R') or face is None:
            raise ValueError(f"Unsupported VASI fixture {f['id']}")
        aim = float(attrs['vasi_aim_deg'])
        if not math.isfinite(aim) or not 0 < aim < 10:
            raise ValueError(f"Invalid VASI aiming angle: {aim}")
        specs['lens_vasi'] = ('PAPI', round(float(face) % 360, 7), HALF_ANGLES['VASI'], round(aim, 7), None)
        return specs
    half = HALF_ANGLES['APPROACH'] if f['light_group'] == 'APPROACH' else HALF_ANGLES.get(kind, 80.0)
    for b in f['beams']:
        color = b['color']
        bearing = b['bearing_grid_deg']
        if color not in COLORS or color == 'OFF':
            raise ValueError(f"Unsupported color {color}: {f['id']}")
        if bearing is None:
            role = 'lens_omni'
            width = None
        else:
            if face is None:
                raise ValueError(f"Directional beam without a facing bearing: {f['id']}")
            d = angle_delta(bearing, face)
            if d < 1.0:
                role = 'lens_front'
            elif abs(d-180.0) < 1.0:
                role = 'lens_rear'
            else:
                raise ValueError(f"Beam doesn't match asset axes: {f['id']}")
            bearing = round(float(bearing)%360, 7)
            width = half
        if specs[role] != off:
            raise ValueError(f"Multiple incompatible beams for {role}: {f['id']}")
        timing = None
        if b.get('flashing'):
            if kind == 'REIL':
                timing = (REIL_RATE_HZ, 0.0, REIL_DUTY)
            elif kind == 'SEQ_FLASHER' and f['id'] in sequences:
                timing = sequences[f['id']]
            else:
                raise ValueError(f"Unrecognized flashing component: {f['id']}")
        specs[role] = (color, bearing, width, None, timing)
    return specs


def preflight(root, icao, scene):
    generated = bpy.data.collections.get(GENERATED)
    if generated is None or not any(c == generated for c in scene.collection.children_recursive):
        raise RuntimeError('Missing generated lighting. Run the placement script first.')
    if scene.get('airport_lighting_behavior_version') or any(c.name.startswith(PREFIX) for c in bpy.data.collections):
        raise RuntimeError('Behavior already added in memory. Reopen the original lighting preview from disk.')
    path = root/'gis/Team_Boeing_STL/_working/terrain'/icao/f'{icao}_lighting_preview.json'
    data = json.loads(path.read_text(encoding='utf-8'))
    if data.get('schema_version') != 1 or data.get('airport') != icao or data.get('crs') != 'EPSG:32615':
        raise ValueError('Wrong prepared lighting file')
    for key in ('origin_easting', 'origin_northing', 'origin_elevation'):
        if not math.isclose(float(scene.get('terrain_'+key, math.inf)), float(data[key]), rel_tol=0, abs_tol=0.001):
            raise ValueError(f'Preview and plan origin differ: {key}')
    fixtures = data['fixtures']
    expected = {'Fixture '+f['id']: f for f in fixtures}
    actual = {ob.name: ob for ob in generated.all_objects if ob.get('source_id') is not None}
    if not expected or len(expected) != len(fixtures) or set(expected) != set(actual):
        raise ValueError('Preview fixture IDs do not match prepared JSON. Regenerate the lighting preview.')
    sequences = sequence_timings(fixtures)
    jobs = []
    papi_sets = defaultdict(list)
    for name, f in expected.items():
        ob = actual[name]
        base = ob.instance_collection
        if (ob.instance_type != 'COLLECTION' or base is None or ob.get('source_id') != f['source_id']
                or ob.get('fixture_family') != f['fixture_family']
                or ob.get('light_type') != f['light_type']
                or json.loads(ob.get('beams_json', '[]')) != f['beams']):
            raise ValueError(f'Wrong fixture instance: {name}')
        # Fixed GIS-derived world bearings are only valid for unmodified placements.
        if (math.hypot(ob.matrix_world.translation.x-f['position_local_m'][0],
                       ob.matrix_world.translation.y-f['position_local_m'][1]) > 0.02
                or angle_delta(math.degrees(ob.matrix_world.to_euler().z), f['rotation_z_deg'] or 0) > 0.05):
            raise ValueError(f'Fixture was moved/rotated after import: {name}')
        specs = optical_specs(f, sequences)
        roles = {part.get('light_part_role') for part in base.objects}
        for role, spec in specs.items():
            if spec[0] != 'OFF' and role not in roles:
                raise ValueError(f'{name}: asset missing active lens {role}')
        for part in base.objects:
            if part.get('light_part_role') in specs and not part.material_slots:
                raise ValueError(f'{part.name}: lens has no material slot')
        if f['fixture_family'] == 'PAPI':
            papi_sets[installation_key(f)].append((ob, f))
        jobs.append((ob, f, base, specs))
    for key, items in papi_sets.items():
        if sorted(int(f['light_type']) for _, f in items) != [1, 2, 3, 4]:
            raise ValueError(f'Incomplete PAPI installation {key}; review GIS first')
    return generated, fixtures, jobs, papi_sets


def assign(tree, socket, value):
    if isinstance(value, bpy.types.NodeSocket):
        tree.links.new(value, socket)
    else:
        socket.default_value = value


def math_node(tree, op, a, b=None, label=''):
    node = tree.nodes.new('ShaderNodeMath')
    node.operation = op
    node.label = label
    assign(tree, node.inputs[0], a)
    if b is not None:
        assign(tree, node.inputs[1], b)
    return node.outputs[0]


def viewing_direction(tree):
    # Geometry.Incoming points from the shaded surface towards the viewer,
    # in world coordinates. Normalize so Z is sin(view elevation angle).
    geom = tree.nodes.new('ShaderNodeNewGeometry')
    geom.location = (-900, 180)
    norm = tree.nodes.new('ShaderNodeVectorMath')
    norm.operation = 'NORMALIZE'
    norm.location = (-710, 180)
    tree.links.new(geom.outputs['Incoming'], norm.inputs[0])
    return norm.outputs['Vector']


def direction_gate(tree, direction, bearing, half_angle):
    # Horizontal angular gate: dot(v, heading) > cos(half angle)*|v_xy|.
    # Opposite-facing runway lenses cannot both emit towards one observer.
    dot = tree.nodes.new('ShaderNodeVectorMath')
    dot.operation = 'DOT_PRODUCT'
    tree.links.new(direction, dot.inputs[0])
    dot.inputs[1].default_value = heading_vector(bearing)
    flat = tree.nodes.new('ShaderNodeVectorMath')
    flat.operation = 'MULTIPLY'
    tree.links.new(direction, flat.inputs[0])
    flat.inputs[1].default_value = (1.0, 1.0, 0.0)
    length = tree.nodes.new('ShaderNodeVectorMath')
    length.operation = 'LENGTH'
    tree.links.new(flat.outputs['Vector'], length.inputs[0])
    limit = math_node(tree, 'MULTIPLY', length.outputs['Value'], math.cos(math.radians(half_angle)))
    return math_node(tree, 'GREATER_THAN', dot.outputs['Value'], limit, 'Horizontal beam cut-off')


def flash_gate(tree, scene, timing):
    rate, phase, duty = timing
    n = tree.nodes.new('ShaderNodeValue')
    n.name = 'Airport flash gate'
    n.label = f'{rate:.2f} Hz | phase {phase:.3f} | visual pulse'
    n.outputs[0].default_value = 1.0
    fc = n.outputs[0].driver_add('default_value')
    driver = fc.driver
    driver.type = 'SCRIPTED'
    # Simple expression and ordinary scene FPS variables: no frame handlers,
    # external Python, custom driver namespace or saved-script auto-run required.
    for name, path in (('fps', 'render.fps'), ('fps_base', 'render.fps_base')):
        variable = driver.variables.new()
        variable.name = name
        variable.type = 'SINGLE_PROP'
        variable.targets[0].id_type = 'SCENE'
        variable.targets[0].id = scene
        variable.targets[0].data_path = path
    driver.expression = f'1.0 if (((frame-1)*fps_base/fps*{rate:.9g}+1.0-{phase:.9g})%1.0)<{duty:.9g} else 0.0'
    return n.outputs[0]


def make_material(scene, spec, category, cache):
    """Shared optical material with a named intensity control for night script."""
    key = (spec, category)
    if key in cache:
        return cache[key]
    color, bearing, half, aim, timing = spec
    mat = bpy.data.materials.new(f'{PREFIX}{category}_{color}_{len(cache):03d}')
    mat.use_nodes = True
    mat.diffuse_color = (*(COLORS['WHITE'] if color == 'PAPI' else COLORS[color]), 1)
    mat['airport_behavior_lens'] = True
    mat['airport_lighting_category'] = category
    mat['airport_light_color'] = color
    mat['airport_flashing'] = timing is not None
    if aim is not None:
        mat['airport_papi_aim_deg'] = aim
    if bearing is not None:
        mat['airport_beam_grid_deg'] = bearing
        mat['airport_preview_half_angle_deg'] = half
    tree = mat.node_tree
    tree.nodes.clear()
    bsdf = tree.nodes.new('ShaderNodeBsdfPrincipled')
    bsdf.location = (500, 80)
    bsdf.inputs['Base Color'].default_value = (0.055, 0.06, 0.065, 1)
    bsdf.inputs['Roughness'].default_value = 0.28
    output = tree.nodes.new('ShaderNodeOutputMaterial')
    output.location = (820, 80)
    tree.links.new(bsdf.outputs[0], output.inputs['Surface'])
    level = tree.nodes.new('ShaderNodeValue')
    level.name = 'Airport emission level'
    level.label = 'Airport preview emission (not candela)'
    level.location = (-100, -300)
    level.outputs[0].default_value = 0.0 if color == 'OFF' else (40.0 if timing else 8.0)
    strength = level.outputs[0]
    if color == 'PAPI' or bearing is not None:
        direction = viewing_direction(tree)
    if bearing is not None:
        gate = direction_gate(tree, direction, bearing, half)
        strength = math_node(tree, 'MULTIPLY', strength, gate, 'Directional emission')
    if color == 'PAPI':
        xyz = tree.nodes.new('ShaderNodeSeparateXYZ')
        tree.links.new(direction, xyz.inputs[0])
        above = math_node(tree, 'GREATER_THAN', xyz.outputs['Z'], math.sin(math.radians(aim)), 'Above this unit aim?')
        mix = tree.nodes.new('ShaderNodeMixRGB')
        mix.blend_type = 'MIX'
        tree.links.new(above, mix.inputs[0])
        mix.inputs[1].default_value = (*COLORS['RED'], 1)
        mix.inputs[2].default_value = (*COLORS['WHITE'], 1)
        tree.links.new(mix.outputs['Color'], bsdf.inputs['Emission Color'])
    else:
        bsdf.inputs['Emission Color'].default_value = (*COLORS[color], 1)
    if timing is not None:
        strength = math_node(tree, 'MULTIPLY', strength, flash_gate(tree, scene, timing), 'Flash timing')
    tree.links.new(strength, bsdf.inputs['Emission Strength'])
    cache[key] = mat
    return mat


def category_for(f, spec):
    color = spec[0]
    if color == 'OFF':
        return 'OFF'
    if f['fixture_family'] == 'PAPI':
        return 'PAPI'
    if f['fixture_family'] == 'VASI':
        return 'VASI'
    if f['light_type'] == 'REIL':
        return 'REIL'
    if f['light_group'] == 'APPROACH':
        return 'APPROACH_FLASH' if spec[-1] else 'APPROACH'
    if f['light_group'] == 'TAXIWAY':
        return 'TAXIWAY'
    if f['light_type'] in ('THRESHOLD', 'THRESHOLD_END', 'END'):
        return 'THRESHOLD_END'
    return 'RUNWAY'


def variant_for(base, specs, f, scene, variants, materials):
    # Reuse collections whenever the lens specifications match; keep original
    # mesh geometry linked rather than duplicating thousands of fixtures.
    key = (base.name, tuple(sorted((role, spec, category_for(f, spec)) for role, spec in specs.items())))
    if key in variants:
        return variants[key]
    variant = bpy.data.collections.new(f'{PREFIX}{f["fixture_family"]}_{len(variants):03d}')
    variant.instance_offset = base.instance_offset.copy()
    variant['fixture_family'] = f['fixture_family']
    variant['optical_behavior'] = 'nominal simulation shader'
    for part in base.objects:
        role = part.get('light_part_role')
        if role not in specs:
            variant.objects.link(part)  # shared non-lens housing geometry/object
            continue
        clone = part.copy()
        variant.objects.link(clone)
        slot = clone.material_slots[0]
        slot.link = 'OBJECT'
        spec = specs[role]
        slot.material = make_material(scene, spec, category_for(f, spec), materials)
    variants[key] = variant
    return variant


def make_test_cameras(scene, icao, jobs, papi_sets, requested_end):
    """Five perspective cameras to demonstrate each red/white indication.

    Camera altitudes are calculated from each actual placed unit's optical
    center and modeled switch angle. These are optical demonstration cameras,
    not published aircraft approach guidance or navigational flight paths.
    """
    keys = sorted(papi_sets)
    if requested_end:
        keys = [k for k in keys if k[1] == requested_end.upper()]
        if not keys:
            raise ValueError(f'No complete PAPI installation for {requested_end}')
    if not keys:
        print('No four-unit PAPI installation for optical test cameras.')
        return 0
    key = keys[0]
    units = sorted(papi_sets[key], key=lambda item: int(item[1]['light_type']))
    ref, end = key
    out = Vector(heading_vector(units[0][1]['facing_grid_deg']))
    centers = [ob.matrix_world @ Vector((0.0, 0.301, 0.46)) for ob, _ in units]
    center = sum(centers, Vector((0, 0, 0)))/4.0
    # Centerline estimated from the threshold fixture row in the same plan.
    threshold = [ob.matrix_world.translation.copy() for ob, f, _, _ in jobs
                 if f['light_type'] in ('THRESHOLD_END', 'THRESHOLD')
                 and f['attributes'].get('ref') == ref and f['attributes'].get('dir_a') == end
                 and any(b['color'] == 'GREEN' for b in f['beams'])]
    if not threshold:
        print(f'No threshold row for {key}; skipping demonstration cameras.')
        return 0
    threshold_center = sum(threshold, Vector((0, 0, 0)))/len(threshold)
    offset = (center-threshold_center).dot(out)
    distance = max(600.0, 150.0-offset)
    # Try greater distance if terrain makes the four absolute switch heights
    # cross over; never mark an invalid on-course pattern as a successful test.
    for _ in range(4):
        xy = threshold_center + out*(offset+distance)
        switches = [p.z + math.hypot(xy.x-p.x, xy.y-p.y)*math.tan(math.radians(
                    papi_switch_angle(float(f['attributes']['angle_deg']), int(f['light_type']))))
                    for p, (_, f) in zip(centers, units)]
        if all(a > b for a, b in zip(switches, switches[1:])):
            break
        distance *= 1.5
    else:
        print(f'PAPI switch heights are out of order for {key}; inspect elevations. Cameras skipped.')
        return 0
    # High-to-low order: 4W, 3W/1R, 2W/2R, 1W/3R, 4R.
    margin = max(2.0, (switches[0]-switches[-1])/3.0)
    heights = [switches[0]+margin, (switches[0]+switches[1])/2,
               (switches[1]+switches[2])/2, (switches[2]+switches[3])/2,
               switches[3]-margin]
    labels = ('01 Above - 4W', '02 High - 3W 1R', '03 On slope - 2W 2R',
              '04 Low - 1W 3R', '05 Below - 4R')
    lighting = bpy.data.collections.get('07_LIGHTING')
    col = bpy.data.collections.new('Airport lighting - optics test cameras')
    lighting.children.link(col)
    # Aim between the threshold and PAPI bar; use a perspective (not ortho) camera.
    target = center.lerp(threshold_center, 0.35)
    for index, (label, z) in enumerate(zip(labels, heights)):
        name = f'{icao} PAPI {end} {label}'
        cam_data = bpy.data.cameras.new(name)
        cam_data.type = 'PERSP'
        cam_data.lens = 65.0
        cam_data.clip_start, cam_data.clip_end = 0.1, 40000.0
        cam = bpy.data.objects.new(name, cam_data)
        col.objects.link(cam)
        cam.location = (xy.x, xy.y, z)
        cam.rotation_euler = (target-cam.location).to_track_quat('-Z', 'Y').to_euler()
        cam['test_only'] = True
        cam['expected_papi_indication'] = label
        cam['papi_end'] = end
        if index == 2:
            scene['airport_lighting_test_camera'] = cam.name
    print(f'{icao}: 5 optical demonstration cameras for runway {end}.')
    return 5


def main():
    args = arguments()
    root, icao, output, force = locate(args)
    scene = bpy.context.scene
    generated, fixtures, jobs, papi_sets = preflight(root, icao, scene)
    if args.test_end and not any(k[1] == args.test_end.upper() for k in papi_sets):
        raise ValueError('Requested PAPI test runway end is not available')
    variants, materials, counts = {}, {}, Counter()
    for ob, f, base, specs in jobs:
        ob.instance_collection = variant_for(base, specs, f, scene, variants, materials)
        ob['papi_optics_pending'] = False
        ob['vasi_optics_pending'] = False
        ob['flashing_pending'] = False
        ob['optical_behavior'] = 'nominal view-dependent simulation'
        if f['fixture_family'] == 'PAPI':
            ob['papi_switch_angle_deg'] = specs['lens_papi'][3]
        if f['fixture_family'] == 'VASI':
            ob['vasi_aim_deg'] = specs['lens_vasi'][3]
            ob['vasi_bar'] = f['attributes']['vasi_bar']
        counts['fixtures'] += 1
        counts['PAPI units'] += f['fixture_family'] == 'PAPI'
        counts['VASI units'] += f['fixture_family'] == 'VASI'
        counts['REIL flashers'] += f['light_type'] == 'REIL'
        counts['approach flashers'] += f['light_type'] == 'SEQ_FLASHER'
        counts['bidirectional fixtures'] += specs['lens_front'][0] != 'OFF' and specs['lens_rear'][0] != 'OFF'
    scene['airport_lighting_behavior_version'] = 1
    generated['optical_behavior'] = 'nominal directional, four-unit PAPI, flashing shaders'
    generated['optical_variant_count'] = len(variants)
    bpy.context.view_layer.update()
    if CREATE_TEST_CAMERAS and not args.no_test_cameras:
        counts['test cameras'] = make_test_cameras(scene, icao, jobs, papi_sets, args.test_end)
    scene.frame_set(scene.frame_current)
    bpy.context.view_layer.update()
    save_copy(output, force)
    print(f'{icao}: {dict(counts)} | {len(materials)} optical materials | {len(variants)} shared variants')
    print(f'{generated.get("deferred_records", 0)} deferred source records remain unchanged.')
    print(f'SAVED behavior copy: {output}\nReopen that file. Do not Ctrl+S the changed source preview.', flush=True)


if __name__ == '__main__':
    main()
