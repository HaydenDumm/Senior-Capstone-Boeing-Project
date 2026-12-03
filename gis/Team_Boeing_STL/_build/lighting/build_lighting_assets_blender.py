"""Build a shared, low-poly airport lighting asset library in Blender.

Install in gis/Team_Boeing_STL/_build/lighting/. Run from Blender's
Scripting workspace (Open, then Run Script) or from the repository root:
  blender --background --factory-startup --python gis/Team_Boeing_STL/_build/lighting/build_lighting_assets_blender.py
Optional CLI arguments after --: --force, --output PATH, --repo-root PATH.

Writes blender/assets/lighting/airport_lighting.blend. No airport scene is
modified on disk. All fixture origins are at their mounting surfaces, in metres;
front is +Y, up is +Z. Approximate preview dimensions, NOT certified equipment.
Lens roles are explicit for the future importer; no operational light behavior
is implemented here. The library includes a scene of spaced collection instances.
Run ONLY in a fresh, unsaved General file; this script replaces its default
objects and saves a separate library using the normal Blender Save As API.
"""
import argparse
import math
import os
import uuid
import sys
from pathlib import Path
import bpy

FAMILIES = ('RUNWAY_ELEVATED', 'RUNWAY_INSET', 'REIL', 'PAPI',
            'APPROACH_ELEVATED', 'APPROACH_INSET', 'TAXIWAY_EDGE', 'VASI')
PREFIX = 'AirportLight__'
# Optional local override; leave None for a portable repository script.
REPO_ROOT_OVERRIDE = None


def arguments():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--force', action='store_true', help='Replace existing asset library')
    p.add_argument('--output', type=Path)
    p.add_argument('--repo-root', type=Path)
    return p.parse_args(sys.argv[sys.argv.index('--')+1:] if '--' in sys.argv else [])


def locate_repo(explicit):
    if explicit:
        candidates = [explicit.resolve()]
    else:
        candidates = []
        text = getattr(bpy.context.space_data, 'text', None)
        if text is not None and text.filepath:
            candidates.append(Path(bpy.path.abspath(text.filepath)).resolve().parent)
        if os.environ.get('BOEING_REPO_ROOT'):
            candidates.append(Path(os.environ['BOEING_REPO_ROOT']).expanduser().resolve())
        if globals().get('__file__'):
            candidates.append(Path(__file__).resolve().parent)
        # Blender Text Editor may provide a different __file__ value.
        for text in bpy.data.texts:
            if text.filepath and Path(text.filepath).name == 'build_lighting_assets_blender.py':
                candidates.append(Path(bpy.path.abspath(text.filepath)).resolve().parent)
        if bpy.data.filepath:
            candidates.append(Path(bpy.data.filepath).resolve().parent)
        candidates.append(Path.cwd())
    for start in candidates:
        for parent in (start, *start.parents):
            if (parent/'gis/Team_Boeing_STL/_build/airfield.py').is_file():
                return parent
    raise RuntimeError('Repository not found. Open the script from its saved repository location, or use --repo-root.')


def material(name, color, metallic=0.0, roughness=0.45, glow=0.0):
    m = bpy.data.materials.new(PREFIX+name)
    m.diffuse_color = (*color, 1)
    m.use_nodes = True
    bsdf = m.node_tree.nodes.get('Principled BSDF')
    bsdf.inputs['Base Color'].default_value = (*color, 1)
    bsdf.inputs['Metallic'].default_value = metallic
    bsdf.inputs['Roughness'].default_value = roughness
    if glow:
        # Blender 4.x and 3.x use different emission socket names.
        e = bsdf.inputs.get('Emission Color') or bsdf.inputs.get('Emission')
        if e is not None:
            e.default_value = (*color, 1)
        strength = bsdf.inputs.get('Emission Strength')
        if strength is not None:
            strength.default_value = glow
    return m


def mesh_part(col, name, verts, faces, mat, role='housing'):
    mesh = bpy.data.meshes.new(PREFIX+name)
    mesh.from_pydata(verts, [], faces)
    mesh.update()
    obj = bpy.data.objects.new(PREFIX+name, mesh)
    col.objects.link(obj)
    mesh.materials.append(mat)
    obj['light_part_role'] = role
    return obj


def box(col, name, center, size, mat, role='housing'):
    x,y,z = center
    a,b,c = (v/2 for v in size)
    verts = [(x+i*a,y+j*b,z+k*c) for i,j,k in
             [(-1,-1,-1),(1,-1,-1),(1,1,-1),(-1,1,-1),
              (-1,-1,1),(1,-1,1),(1,1,1),(-1,1,1)]]
    faces = [(3,2,1,0),(4,5,6,7),(0,1,5,4),(1,2,6,5),(2,3,7,6),(3,0,4,7)]
    return mesh_part(col,name,verts,faces,mat,role)


def cylinder(col, name, center, radius, depth, mat, role='housing', axis='Z', sides=12, top_radius=None):
    x,y,z = center
    top_radius = radius if top_radius is None else top_radius
    verts=[]
    for level,r in ((-depth/2,radius),(depth/2,top_radius)):
        for i in range(sides):
            t=2*math.pi*i/sides
            u,v=r*math.cos(t),r*math.sin(t)
            # Rotate about X by -90 degrees to make the cylinder axis +Y.
            verts.append((x+u,y+level,z-v) if axis=='Y' else (x+u,y+v,z+level))
    faces=[tuple(reversed(range(sides))),tuple(range(sides,2*sides))]
    faces += [(i,(i+1)%sides,(i+1)%sides+sides,i+sides) for i in range(sides)]
    return mesh_part(col,name,verts,faces,mat,role)


def new_asset(family):
    col=bpy.data.collections.new(PREFIX+family)
    col['fixture_family']=family
    col['units']='metres'
    col['front_axis']='+Y'
    col['mount_origin']='Z=0 at mounting surface'
    col['geometry_status']='SCHEMATIC_PREVIEW_NOT_CERTIFIED'
    return col


def elevated(col, mats, taxi=False):
    metal,yellow,dark,white,blue=mats
    cylinder(col,'base',(0,0,.025),.12,.05,metal)
    cylinder(col,'stem',(0,0,.16),.035,.24,yellow)
    cylinder(col,'head',(0,0,.30),.095,.055,yellow)
    if taxi:
        cylinder(col,'blue_lens',(0,0,.365),.075,.075,blue,'lens_omni')
    else:
        cylinder(col,'body',(0,0,.365),.083,.13,dark,axis='Y')
        for s,role in ((1,'lens_front'),(-1,'lens_rear')):
            cylinder(col,role,(0,s*.073,.365),.066,.018,white,role,axis='Y')
    cylinder(col,'cap',(0,0,.42),.085,.024,yellow)


def inset(col,mats):
    metal,yellow,dark,white,blue=mats
    cylinder(col,'flush_base',(0,0,.018),.15,.036,metal,sides=16)
    cylinder(col,'beveled_top',(0,0,.039),.145,.012,dark,sides=16,top_radius=.12)
    for s,role in ((1,'lens_front'),(-1,'lens_rear')):
        box(col,role,(0,s*.082,.047),(.105,.035,.012),white,role)
    # Fixing screws are visual details only.
    for x in (-.112,.112):
        cylinder(col,'bolt',(x,0,.046),.012,.01,metal,sides=8)


def projector(col,mats,papi=False,approach=False):
    metal,yellow,dark,white,blue=mats
    w,d,h=(.65,.55,.26) if papi else ((.28,.3,.24) if approach else (.34,.32,.30))
    top=.46 if papi else .65 if approach else .40
    bottom=top-h/2
    # All mounting legs start at Z=0 and meet the housing.
    for x in (-w*.32,w*.32):
        cylinder(col,'foot',(x,0,.02),.075,.04,metal)
        cylinder(col,'support',(x,0,bottom/2),.025,bottom,metal)
    box(col,'housing',(0,0,top),(w,d,h),yellow if not papi else metal)
    box(col,'front_plate',(0,d/2+.006,top),(w*.94,.025,h*.90),dark)
    if papi:
        # Optical behavior remains a separate importer/shader task.
        for i in (-1,1):
            cylinder(col,'optical_lens',(i*w*.23,d/2+.026,top),h*.32,.025,white,'lens_papi',axis='Y')
        box(col,'hood',(0,d/2+.07,top+h*.46),(w,.15,.025),dark)
    else:
        cylinder(col,'front_lens',(0,d/2+.028,top),min(w,h)*.39,.032,white,'lens_front',axis='Y')

def vasi(col, mats):
    """Create a nominal two-bar VASI light box asset."""

    metal, yellow, dark, white, blue = mats

    # Physical housing dimensions in metres.
    width = 0.80
    depth = 0.60
    height = 0.32

    optical_center = 0.50
    bottom = optical_center - height / 2

    # Mounting supports and feet.
    for x in (-0.27, 0.27):
        cylinder(col, 'vasi_foot', (x, 0, 0.02), 0.08, 0.04, metal)
        cylinder(col, 'vasi_support', (x, 0, bottom / 2), 0.035, bottom, metal)
    # Main rectangular housing.
    box(col, 'vasi_housing', (0, 0, optical_center), (width, depth, height), metal)
    # Dark front optical panel.
    box(col, 'vasi_front_panel', (0, depth / 2 + 0.008, optical_center), (0.74, 0.025, 0.25), dark)
    # Optical slot facing the approach direction (+Y).
    box(col, 'vasi_optical_lens', (0, depth / 2 + 0.035, optical_center), (0.60, 0.025, 0.10), white,'lens_vasi')
    # Protective hood above the optical lens.
    box(col, 'vasi_hood', (0, depth / 2 + 0.10, optical_center + 0.15), (width, 0.22, 0.035), metal)


def fresh_scene():
    """Refuse to modify a saved project or a scene containing user assets."""
    if bpy.data.filepath or len(bpy.data.scenes) != 1:
        raise RuntimeError('Start a new, unsaved General Blender file before running this script.')
    scene = bpy.context.scene
    defaults = {'Cube': 'MESH', 'Camera': 'CAMERA', 'Light': 'LIGHT'}
    if any(defaults.get(obj.name) != obj.type for obj in bpy.data.objects):
        raise RuntimeError('The scene contains non-default objects. Open a fresh General file.')
    if bpy.data.libraries:
        raise RuntimeError('Linked libraries found. Open a fresh General file.')
    return scene


def build(root, output, force):
    if output.exists() and not force:
        raise FileExistsError(f'{output} already exists. Rename it or use --force to replace it intentionally.')
    preview = fresh_scene()
    output.parent.mkdir(parents=True, exist_ok=True)
    # Work in the active startup scene, not a partially copied new Scene ID.
    for obj in list(preview.objects):
        bpy.data.objects.remove(obj, do_unlink=True)
    preview.name = PREFIX + 'Library Preview'
    mats = (material('Metal',(.36,.39,.42),.65),material('Safety yellow',(.85,.5,.025),.2),
            material('Dark trim',(.045,.05,.055),.25),material('Neutral preview lens',(.85,.92,1),.05,.18,2),
            material('Blue preview lens',(.025,.16,1),.05,.18,2))
    for i, family in enumerate(FAMILIES):
        col = new_asset(family)
        col.use_fake_user = True
        if family in ('RUNWAY_INSET','APPROACH_INSET'):
            inset(col,mats)
        elif family in ('RUNWAY_ELEVATED','TAXIWAY_EDGE'):
            elevated(col,mats,taxi=family=='TAXIWAY_EDGE')
        elif family == 'VASI':
            vasi(col, mats)
        else:
            projector(col,mats,papi=family=='PAPI',approach=family=='APPROACH_ELEVATED')
        inst = bpy.data.objects.new('Preview — '+family,None)
        inst.instance_type = 'COLLECTION'
        inst.instance_collection = col
        inst.location = ((i%4)*1.5,(i//4)*1.5,0)
        preview.collection.objects.link(inst)
        col['part_count'] = len(col.objects)
        print(f'{family}: {len(col.objects)} parts')
    preview['asset_library_schema'] = 1
    preview['fixture_families'] = ', '.join(FAMILIES)
    bpy.context.view_layer.update()
    # A unique sibling avoids stale temp files from an interrupted older build.
    # Save the complete standalone preview rather than using PartialWriteContext.
    temp = output.with_name(output.stem + '.' + uuid.uuid4().hex + '.tmp.blend')
    print(f'Saving asset library: {output}', flush=True)
    result = bpy.ops.wm.save_as_mainfile(filepath=str(temp), check_existing=False,
                                         compress=True, relative_remap=False, copy=True)
    if 'FINISHED' not in result or not temp.is_file() or temp.stat().st_size == 0:
        raise RuntimeError(f'Blender did not successfully save the library: {result}')
    if force:
        temp.replace(output)
    else:
        # Do not overwrite a library created between the initial check and save.
        if output.exists():
            raise FileExistsError(f'Output appeared during save; temporary copy retained: {temp}')
        temp.rename(output)
    print(f'Created {len(FAMILIES)} fixture families: {output}', flush=True)


def main():
    args=arguments()
    root=locate_repo(args.repo_root or (Path(REPO_ROOT_OVERRIDE) if REPO_ROOT_OVERRIDE else None))
    output=args.output.resolve() if args.output else root/'blender/assets/lighting/airport_lighting.blend'
    if bpy.data.filepath and output.resolve()==Path(bpy.data.filepath).resolve():
        raise RuntimeError('Refusing to overwrite the currently open Blender file.')
    # Avoid Blender's automatic .001 collection names on repeated runs in one session.
    collisions=[PREFIX+f for f in FAMILIES if bpy.data.collections.get(PREFIX+f)]
    if collisions:
        raise RuntimeError('Asset collections already exist in this session. Start a new Blender file before rebuilding.')
    build(root,output,args.force)


if __name__=='__main__':
    main()
