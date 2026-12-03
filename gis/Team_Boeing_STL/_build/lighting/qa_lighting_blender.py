"""Read-only airport lighting QA. Run inside the saved *_lighting_night.blend.
Checks metadata, placement, active lens configuration and intensity, not rendered optics.
"""
import json
import math
from pathlib import Path
from collections import Counter
import bpy

LEVELS = {'OFF': 0., 'RUNWAY': 250., 'THRESHOLD_END': 200.,
          'PAPI': 35., 'REIL': 700., 'TAXIWAY': 100., 'APPROACH': 250.,
          'APPROACH_FLASH': 850., 'VASI': 30.}
KSUS_COUNTS = {'RUNWAY': 331, 'APPROACH': 100, 'PAPI_VASI': 10, 'TAXIWAY': 1175}

def delta(a,b):
    return abs((a-b+180)%360-180)

def main():
    p = Path(bpy.data.filepath)
    icao = p.name.split('_')[0]
    if p.name != f'{icao}_lighting_night.blend':
        raise RuntimeError('Open the saved airport nighttime file first.')
    root = next((q for q in p.parents if (q/'gis/Team_Boeing_STL').is_dir()), None)
    if root is None:
        raise RuntimeError('Cannot locate repository.')
    path = root/'gis/Team_Boeing_STL/_working/terrain'/icao/f'{icao}_lighting_blender.json'
    data = json.loads(path.read_text(encoding='utf-8'))
    scene = bpy.context.scene
    col = bpy.data.collections.get('Airport lighting - generated preview')
    if col is None or col not in scene.collection.children_recursive:
        raise RuntimeError('Generated collection is missing from scene.')
    errors, warnings = [], []
    def check(condition, message):
        if not condition: errors.append(message)
    fs = data['fixtures']
    expected = {'Fixture '+f['id']: f for f in fs}
    actual = {o.name:o for o in col.all_objects if o.get('source_id') is not None}
    check(data.get('airport') == icao and data.get('schema_version') == 1 and data.get('crs') == 'EPSG:32615', 'JSON airport/schema/CRS mismatch')
    check(len(expected)==len(fs), 'Duplicate JSON fixture IDs')
    check(set(expected)==set(actual), f'Fixture ID mismatch: missing {sorted(set(expected)-set(actual))[:10]}, extra {sorted(set(actual)-set(expected))[:10]}')
    check(col.get('fixture_count')==len(actual)==len(fs), 'Fixture total mismatch')
    check(col.get('deferred_records')==len(data['deferred']), 'Deferred count mismatch')
    if data['deferred']: warnings.append(f'{len(data["deferred"])} deferred records')
    for key in ('origin_easting','origin_northing','origin_elevation'):
        check(math.isclose(float(scene.get('terrain_'+key, math.inf)),float(data[key]),rel_tol=0,abs_tol=.001), 'Scene origin mismatch: '+key)
    check(scene.get('airport_lighting_behavior_version')==1, 'Behavior metadata missing')
    check(scene.get('airport_lighting_night_version')==1, 'Night metadata missing')
    groups=Counter(f['light_group'] for f in fs)
    if icao=='KSUS':
        check(groups==KSUS_COUNTS and len(data['records'])==1541 and not data['deferred'], 'KSUS baseline inventory differs from expected phase 7 totals')
    families=Counter(o.get('fixture_family') for o in actual.values())
    max_xy=0.; offsets=[]; mats=set(); flashers=Counter(); optics=Counter()
    scale=float(scene.get('airport_night_emission_scale',1.))
    for name in sorted(set(expected)&set(actual)):
        f,o=expected[name],actual[name]
        for k in ('source_id','fixture_family','light_type'):
            check(o.get(k)==f[k], f'{name}: {k} mismatch')
        pos=o.matrix_world.translation
        x,y,z=f['position_local_m']
        xy=math.hypot(pos.x-x,pos.y-y); max_xy=max(max_xy,xy)
        check(xy<=.02, f'{name}: XY mismatch {xy:.3f} m')
        check(delta(math.degrees(o.matrix_world.to_euler().z), f['rotation_z_deg'] or 0)<=.05, f'{name}: rotation mismatch')
        check(all(math.isfinite(v) for v in pos), f'{name}: invalid position')
        if z is not None:
            offsets.append((abs(pos.z-z),name))
        check(not any(o.get(k,False) for k in ('papi_optics_pending','vasi_optics_pending','flashing_pending')), f'{name}: pending optics')
        base=o.instance_collection
        if o.instance_type!='COLLECTION' or base is None:
            errors.append(f'{name}: missing instance'); continue
        active=[]
        for part in base.objects:
            role=part.get('light_part_role')
            if not isinstance(role,str) or not role.startswith('lens_'): continue
            mat=part.material_slots[0].material if part.material_slots else None
            if mat is None or not mat.get('airport_behavior_lens'):
                errors.append(f'{name}: {role} missing behavior material'); continue
            mats.add(mat)
            color=mat.get('airport_light_color')
            if color!='OFF': active.append((role,mat))
        family=f['fixture_family']
        if family in ('PAPI','VASI'):
            role='lens_'+family.lower()
            optical=[m for r,m in active if r==role]
            check(bool(optical),f'{name}: missing active dynamic lens')
            for m in optical:
                aim=o.get('papi_switch_angle_deg') if family=='PAPI' else f['attributes'].get('vasi_aim_deg')
                actual_aim=m.get('airport_papi_aim_deg')
                check(m.get('airport_light_color')=='PAPI' and aim is not None and actual_aim is not None and abs(float(aim)-float(actual_aim))<.0001,f'{name}: optical aim/color metadata mismatch')
            optics[(family,f['attributes'].get('end_id'))]+=1
        else:
            for beam in f['beams']:
                bearing=beam['bearing_grid_deg']
                role='lens_omni' if bearing is None else ('lens_front' if delta(bearing,f['facing_grid_deg'])<1 else 'lens_rear')
                ok=any(r==role and m.get('airport_light_color')==beam['color'] and bool(m.get('airport_flashing'))==bool(beam.get('flashing')) and (bearing is None and m.get('airport_beam_grid_deg') is None or bearing is not None and m.get('airport_beam_grid_deg') is not None and delta(bearing,m['airport_beam_grid_deg'])<.001) for r,m in active)
                check(ok,f'{name}: missing/mismatched {role} beam {beam}')
                if beam.get('flashing'): flashers[(f['light_type'],f['attributes'].get('end_id'))]+=1
    for m in mats:
        category=m.get('airport_lighting_category')
        node=m.node_tree.nodes.get('Airport emission level') if m.node_tree else None
        check(category in LEVELS and node is not None and node.type=='VALUE',f'{m.name}: invalid emission control')
        if category in LEVELS and node is not None and node.type=='VALUE':
            check(math.isclose(node.outputs[0].default_value,LEVELS[category]*scale,abs_tol=.001),f'{m.name}: unexpected emission level')
        if m.get('airport_flashing'):
            gate=m.node_tree.nodes.get('Airport flash gate') if m.node_tree else None
            drivers=m.node_tree.animation_data.drivers if m.node_tree and m.node_tree.animation_data else []
            check(gate is not None and any(c.data_path==gate.outputs[0].path_from_id('default_value') for c in drivers),f'{m.name}: missing flash driver')
    print('\n=== AIRPORT LIGHTING QA: '+icao+' ===')
    print('Source records:',len(data['records']),'| JSON fixtures:',len(fs),'| Blender fixtures:',len(actual),'| Deferred:',len(data['deferred']))
    print('Groups:',dict(groups)); print('Families:',dict(families)); print('Optical installations:',dict(optics)); print('Flashing beams:',dict(flashers))
    print('Active instance lens materials:',len(mats),'| Max XY difference (m):',round(max_xy,6))
    print('Largest Z differences from bare terrain (review, not automatic failures):')
    for value,name in sorted(offsets,reverse=True)[:10]: print(f'  {name}: {value:.3f} m')
    print('Errors:',len(errors),'| Warnings:',len(warnings))
    for e in errors[:50]: print('FAIL:',e)
    for w in warnings: print('REVIEW:',w)
    print('RESULT:', 'FAIL' if errors else 'PASS (structural checks only)')
    print('No scene or source files modified. Rendered optics and surveyed accuracy require separate checks.',flush=True)

if __name__=='__main__': main()
