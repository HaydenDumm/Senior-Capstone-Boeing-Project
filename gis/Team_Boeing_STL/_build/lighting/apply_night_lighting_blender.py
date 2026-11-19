"""Create a night-only airport lighting preview in Blender 5.x.

Open blender/<ICAO>/<ICAO>_lighting_behavior.blend, then open this script in
Scripting and Run Script. Reopen <ICAO>_lighting_night.blend created beside it.
CLI: blender --background blender/1H0/1H0_lighting_behavior.blend --python \
     gis/Team_Boeing_STL/_build/lighting/apply_night_lighting_blender.py -- 1H0
Optional after --: --force, --exposure -0.25, --emission-scale 1.0,
--moon-strength 0.035, --glare-strength 0.8, --keep-camera.

Does not modify source files on disk. Uses a dark World, disables the builder's
presentation Sun, adds optional moon fill, raises optical lens emission, and
sets up a dedicated Blender 5.x compositor (Fog Glow). Values are aesthetic
rendering approximations, not calibrated airport light intensities.
"""
import argparse
import math
from pathlib import Path
import sys
import uuid

import bpy

AIRPORTS = ('1H0', 'KSUS', 'KSTL')
GENERATED = 'Airport lighting - generated preview'
# Change these defaults if working via Blender's Text Editor.
OVERWRITE_OUTPUT = True
EXPOSURE = 0.5
EMISSION_SCALE = 1.0
MOON_STRENGTH = 0.25
GLARE_STRENGTH = 1.5
USE_PAPI_TEST_CAMERA = True
# Shader emission-strength numbers (arbitrary visual tuning, NOT candela).
NIGHT_LEVELS = {'OFF': 0.0, 'RUNWAY': 250.0, 'THRESHOLD_END': 200.0,
                'PAPI': 35.0, 'REIL': 700.0, 'TAXIWAY': 100.0,
                'APPROACH': 250.0, 'APPROACH_FLASH': 850.0, 'VASI': 30.0}


def arguments():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('icao', nargs='?', choices=AIRPORTS)
    p.add_argument('--force', action='store_true')
    p.add_argument('--exposure', type=float, default=EXPOSURE)
    p.add_argument('--emission-scale', type=float, default=EMISSION_SCALE)
    p.add_argument('--moon-strength', type=float, default=MOON_STRENGTH)
    p.add_argument('--glare-strength', type=float, default=GLARE_STRENGTH)
    p.add_argument('--keep-camera', action='store_true')
    args = p.parse_args(sys.argv[sys.argv.index('--')+1:] if '--' in sys.argv else [])
    if not math.isfinite(args.exposure) or not -8 <= args.exposure <= 4:
        raise ValueError('Exposure must be finite and between -8 and +4 stops.')
    for value, label, maximum in ((args.emission_scale, 'emission scale', 100),
                                  (args.moon_strength, 'moon strength', 2),
                                  (args.glare_strength, 'glare strength', 10)):
        if not math.isfinite(value) or not 0 <= value <= maximum:
            raise ValueError(f'Invalid {label}: {value}')
    return args


def locate(args):
    if not bpy.data.filepath:
        raise RuntimeError('Open the saved airport behavior file first.')
    src = Path(bpy.data.filepath).resolve()
    icao = args.icao or next((a for a in AIRPORTS if src.name == a+'_lighting_behavior.blend'), None)
    if icao not in AIRPORTS or src.name != icao+'_lighting_behavior.blend':
        raise RuntimeError('Open <ICAO>_lighting_behavior.blend, not the original or static preview.')
    if not any((p/'gis/Team_Boeing_STL/_build/airfield.py').is_file() for p in src.parents):
        raise RuntimeError('Could not locate repository from behavior file.')
    output = src.with_name(icao+'_lighting_night.blend')
    force = args.force or OVERWRITE_OUTPUT
    if output.exists() and not force:
        raise FileExistsError(f'{output} already exists. Rename it or use --force.')
    return icao, output, force


def save_copy(output, force):
    temp = output.with_name(output.stem+'.'+uuid.uuid4().hex+'.tmp.blend')
    result = bpy.ops.wm.save_as_mainfile(filepath=str(temp), check_existing=False,
                                        relative_remap=False, compress=True, copy=True)
    if 'FINISHED' not in result or not temp.is_file() or not temp.stat().st_size:
        raise RuntimeError(f'Night preview save failed: {temp}')
    if output.exists() and not force:
        raise FileExistsError(f'Output appeared during save; temporary copy: {temp}')
    temp.replace(output)


def preflight(scene):
    if scene.get('airport_lighting_behavior_version') != 1:
        raise RuntimeError('Missing behavior shaders; run apply_lighting_behavior_blender.py first.')
    if scene.get('airport_lighting_night_version'):
        raise RuntimeError('Night settings already applied in memory. Reopen the behavior copy.')
    generated = bpy.data.collections.get(GENERATED)
    lighting = bpy.data.collections.get('07_LIGHTING')
    if generated is None or lighting is None or not any(c == generated for c in scene.collection.children_recursive):
        raise RuntimeError('Missing generated airport lighting collection')
    # Read only the currently instanced optical collections, not stale static
    # material datablocks retained by Blender's fake-user mechanism.
    materials = set()
    fixtures = [ob for ob in generated.all_objects if ob.get('source_id') is not None]
    if not fixtures or len(fixtures) != int(generated.get('fixture_count', -1)):
        raise ValueError('Generated fixture count does not match preview metadata')
    variants = {ob.instance_collection for ob in fixtures}
    for col in variants:
        if col is None:
            raise ValueError('Fixture lost its collection instance')
        for ob in col.objects:
            for slot in ob.material_slots:
                if slot.material is not None and slot.material.get('airport_behavior_lens'):
                    materials.add(slot.material)
    if not materials:
        raise RuntimeError('No active optical lens materials found')
    for mat in materials:
        category = mat.get('airport_lighting_category')
        node = mat.node_tree.nodes.get('Airport emission level') if mat.node_tree else None
        if category not in NIGHT_LEVELS or node is None or node.type != 'VALUE':
            raise ValueError(f'Invalid optical material: {mat.name}')
    return lighting, fixtures, materials


def dark_world(scene, icao):
    # New World datablock, so original shared sky materials are untouched.
    world = bpy.data.worlds.new(f'{icao} Airport night sky')
    world.use_nodes = True
    tree = world.node_tree
    tree.nodes.clear()
    bg = tree.nodes.new('ShaderNodeBackground')
    bg.inputs['Color'].default_value = (0.035, 0.055, 0.10, 1.0)
    bg.inputs['Strength'].default_value = 0.35
    bg.location = (-220, 0)
    out = tree.nodes.new('ShaderNodeOutputWorld')
    tree.links.new(bg.outputs['Background'], out.inputs['Surface'])
    scene.world = world
    return world


def night_environment(scene, lighting, icao, args):
    # The team's build_airfield_blender.py creates <ICAO> Daylight Sun under
    # 07_LIGHTING. Also catch other SUN objects in this scene: they should not
    # simulate daytime illumination in our night copy. Keep point/spot lights.
    suns = [ob for ob in scene.objects if ob.type == 'LIGHT' and ob.data.type == 'SUN']
    for ob in suns:
        if ob.library is not None and ob.override_library is None:
            raise RuntimeError(f'Cannot safely disable linked Sun {ob.name}; make a local override first.')
    for ob in suns:
        ob.hide_render = True
        ob.hide_viewport = True
    dark_world(scene, icao)
    if args.moon_strength > 0:
        # A weak cool fill gives terrain enough definition for visual inspection.
        # It is not an astronomical moon simulation.
        moon_data = bpy.data.lights.new(f'{icao} Night moon fill', 'SUN')
        moon_data.energy = args.moon_strength
        moon_data.color = (0.62, 0.74, 1.0)
        moon_data.angle = math.radians(4.0)
        moon = bpy.data.objects.new(moon_data.name, moon_data)
        lighting.objects.link(moon)
        moon.rotation_euler = tuple(math.radians(d) for d in (25.0, -35.0, 125.0))
        moon['purpose'] = 'Approximate night preview fill, not a measured light source'
    scene.view_settings.exposure = args.exposure
    scene.view_settings.gamma = 1.0
    scene.render.film_transparent = False
    return len(suns)


def setup_glare(scene, args):
    """Blender 5.x compositor: Render Layers -> Fog Glow -> Group Output.

    Existing daytime haze is intentionally not used in the night copy. In
    Blender 5.x the compositor is a separate node group, so we retain the old
    group as a datablock and assign a newly built one only to this scene.
    """
    if bpy.app.version < (5, 0, 0) or not hasattr(scene, 'compositing_node_group'):
        raise RuntimeError('This script targets the Blender 5.x compositor API.')
    prior = scene.compositing_node_group
    if prior is not None and prior.library is None:
        prior.use_fake_user = True
        scene['airport_previous_compositor'] = prior.name
    tree = bpy.data.node_groups.new('Airport night - Fog Glow', 'CompositorNodeTree')
    tree.interface.new_socket(name='Image', in_out='OUTPUT', socket_type='NodeSocketColor')
    render = tree.nodes.new('CompositorNodeRLayers')
    render.scene = scene
    render.layer = bpy.context.view_layer.name
    render.location = (-330, 0)
    glare = tree.nodes.new('CompositorNodeGlare')
    glare.location = (0, 0)
    # 5.x menu sockets replace legacy glare_type, quality and size properties.
    def set_menu(socket, *names):
        if socket is None:
            raise RuntimeError('Expected Blender 5.x Glare menu socket is missing.')
        last_error = None
        for name in names:
            try:
                socket.default_value = name
                return
            except (TypeError, ValueError) as exc:
                last_error = exc
        raise RuntimeError(f'Cannot set Glare menu {socket.name} to {names}') from last_error

    set_menu(glare.inputs.get('Type'), 'Fog Glow', 'FOG_GLOW')
    if glare.inputs.get('Quality') is not None:
        set_menu(glare.inputs['Quality'], 'High', 'HIGH')
    for name, value in (('Threshold', 0.8), ('Strength', args.glare_strength), ('Size', 0.25)):
        socket = glare.inputs.get(name)
        if socket is not None:
            socket.default_value = value
    out = tree.nodes.new('NodeGroupOutput')
    out.location = (320, 0)
    tree.links.new(render.outputs['Image'], glare.inputs['Image'])
    tree.links.new(glare.outputs['Image'], out.inputs['Image'])
    scene.compositing_node_group = tree
    scene.render.use_compositing = True
    return tree


def select_view(scene, args):
    # Use the test camera (if available), but leave every original camera intact.
    camera_name = scene.get('airport_lighting_test_camera')
    camera = scene.objects.get(camera_name) if camera_name else None
    if USE_PAPI_TEST_CAMERA and not args.keep_camera and camera and camera.type == 'CAMERA':
        if scene.camera is not None:
            scene['airport_previous_camera'] = scene.camera.name
        scene.camera = camera
    # The original scene uses a 100 m viewport near clip. Reduce that in the
    # night copy to allow close-up fixture inspection. Don't change the render
    # engine or force Rendered mode on the large linked terrain/vegetation.
    for screen in bpy.data.screens:
        for area in screen.areas:
            if area.type == 'VIEW_3D':
                space = area.spaces.active
                space.clip_start = 100.0
                space.clip_end = 30000.0
                space.shading.use_scene_world = True
                space.shading.use_scene_lights = True
                space.shading.use_scene_world_render = True
                space.shading.use_scene_lights_render = True
                if hasattr(space.shading, 'use_compositor'):
                    space.shading.use_compositor = 'CAMERA'
    if scene.camera is None:
        print('WARNING: no active camera; choose a camera before rendering.')
    else:
        print(f'Active render camera: {scene.camera.name}')


def main():
    args = arguments()
    icao, output, force = locate(args)
    scene = bpy.context.scene
    if bpy.app.version < (5, 0, 0):
        raise RuntimeError('Blender 5.x is required. This project uses Blender 5.2.')
    lighting, fixtures, materials = preflight(scene)
    # Build the compositor first to catch any API incompatibility before editing
    # lighting. The source file on disk is never saved during these mutations.
    setup_glare(scene, args)
    disabled = night_environment(scene, lighting, icao, args)
    for mat in materials:
        level = NIGHT_LEVELS[mat['airport_lighting_category']]*args.emission_scale
        mat.node_tree.nodes['Airport emission level'].outputs[0].default_value = level
        mat['airport_night_emission'] = level
    scene['airport_lighting_night_version'] = 1
    scene['lighting_setup'] = 'Night preview: directional and PAPI shaders, flashing, dark sky, Fog Glow'
    scene['airport_night_emission_scale'] = args.emission_scale
    scene['airport_night_moon_strength'] = args.moon_strength
    # Using the source render engine/resolution keeps the project pipeline intact.
    # Set a flash-on starting frame for the REIL preview, without changing FPS.
    scene.frame_set(1)
    select_view(scene, args)
    bpy.context.view_layer.update()
    save_copy(output, force)
    print(f'{icao}: {len(fixtures)} fixtures | {len(materials)} optical materials tuned | {disabled} daylight Suns disabled')
    print('Dark World and Fog Glow compositor installed; original render engine retained.')
    print(f'SAVED night copy: {output}\nReopen that file. Do not Ctrl+S the changed behavior source.', flush=True)


if __name__ == '__main__':
    main()
