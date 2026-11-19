"""Prepare airport lighting for Blender without editing any GIS or .blend files.

Install in gis/Team_Boeing_STL/_build/lighting/.
Run from the repository root with Python: prepare_lighting.py 1H0 (or KSUS/KSTL/ALL).
Dependencies: geopandas, pyogrio, numpy, pyproj. QGIS Python is also supported.
The default uses the existing mesh; --plan-only omits elevations for debugging.
Multi-lamp bars remain deferred unless --preview-bar-spacing-ft is supplied.
All positions remain nominal/unverified wherever source data says so.
"""
import argparse
from collections import Counter
import json
import math
from pathlib import Path
import sys

import geopandas as gpd
import numpy as np
import pandas as pd
from pyproj import Transformer

# Import the team's shared airport paths and ADIP data access.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from airfield import ROOT, Airfield, ADIP_KEYS

FT = 0.3048
VASI_BAR_SPACING_FT = 700.0
TO_UTM = Transformer.from_crs(4326, 32615, always_xy=True)
TO_WGS = Transformer.from_crs(32615, 4326, always_xy=True)
RUNWAY_TYPES = {'EDGE', 'CENTERLINE', 'THRESHOLD', 'THRESHOLD_END', 'END', 'TDZ', 'REIL'}
BAR_TYPES = {'CENTERLINE_BAR', 'CROSSBAR_500', 'CROSSBAR_1000', 'SIDE_ROW_BAR'}
REQUIRED = {'light_group', 'light_type', 'ref', 'end_id', 'color', 'color_b', 'fixture',
            'dir_a', 'dir_b', 'rotation_deg', 'verified', 'src_layer', 'geometry'}


def clean(v):
    """Make NumPy scalars and missing GIS values safe for strict JSON."""
    if isinstance(v, np.generic):
        v = v.item()
    if v is None or pd.isna(v):
        return None
    return v


def label(attrs, key):
    v = attrs.get(key)
    return '' if v is None else str(v).strip().upper()


def heading(a, b):
    """Clockwise from UTM grid north, rather than true or magnetic north."""
    dx, dy = b[0] - a[0], b[1] - a[1]
    if math.hypot(dx, dy) < 0.001:
        raise ValueError('Coincident runway endpoints')
    return math.degrees(math.atan2(dx, dy)) % 360


def runway_headings(airport):
    """Return actual projected runway axes for each landing direction."""
    result = {}
    for runway in airport['runways']:
        a, b = runway['ends']
        pa, pb = [TO_UTM.transform(e['longitude'], e['latitude']) for e in (a, b)]
        rid = runway['runwayIdentifier']
        result[(rid, a['runwayEndId'])] = heading(pa, pb)
        result[(rid, b['runwayEndId'])] = heading(pb, pa)
    return result


class GridSampler:
    """Fallback for ordinary Python without osgeo: same triangles as TerrainMesh.elevation.

    Reads the actual prepared local mesh, not the DEM or an assumed flat runway.
    The repository uses a square 20 m grid, with a TL-to-BR diagonal in each cell.
    """
    def __init__(self, field, meta):
        with np.load(field.working('mesh_triangles.npz'), allow_pickle=False) as data:
            vertices = data['vertices'].astype(float)
            faces = data['triangles']
        n = math.isqrt(len(vertices))
        if n < 2 or vertices.shape != (n*n, 3) or not np.isfinite(vertices).all():
            raise ValueError('Invalid square terrain vertex grid')
        self.grid = vertices.reshape(n, n, 3)
        self.n = n
        self.spacing = float(meta['mesh_spacing_metres'])
        if self.spacing != 20:
            raise ValueError('Expected the repository 20 m terrain grid')
        grid = self.grid
        if not (np.allclose(grid[:,:,0], grid[0,0,0] + np.arange(n)[None,:]*20, rtol=0, atol=1e-4)
                and np.allclose(grid[:,:,1], grid[0,0,1] - np.arange(n)[:,None]*20, rtol=0, atol=1e-4)):
            raise ValueError('Unexpected terrain grid orientation or spacing')
        i = np.arange(n*n).reshape(n,n)
        tl, bl, br, tr = i[:-1,:-1], i[1:,:-1], i[1:,1:], i[:-1,1:]
        expected = np.stack((np.stack((tl,bl,br),-1),np.stack((tl,br,tr),-1)),axis=2).reshape(-1,3)
        if not np.array_equal(faces, expected):
            raise ValueError('Unexpected terrain triangle topology')

    def elevation(self, x, y):
        grid, n = self.grid, self.n
        col = (x-grid[0,0,0])/self.spacing
        row = (grid[0,0,1]-y)/self.spacing
        if not (0 <= col <= n-1 and 0 <= row <= n-1):
            raise ValueError('Coordinate outside Blender terrain')
        c, r = min(int(col), n-2), min(int(row), n-2)
        u, v = col-c, row-r
        tl, bl, br, tr = grid[r,c,2], grid[r+1,c,2], grid[r+1,c+1,2], grid[r,c+1,2]
        return float(tl+(br-bl)*u+(bl-tl)*v if v >= u else tl+(tr-tl)*u+(br-tr)*v)


def terrain_sampler(field, meta, plan_only):
    if plan_only:
        return None, 'plan_only_no_elevation'
    mesh = field.working('mesh_triangles.npz')
    if not mesh.exists():
        raise FileNotFoundError(f'Missing {mesh}; retrieve Git LFS assets or run terrain preparation.')
    with mesh.open('rb') as f:
        if f.read(42).startswith(b'version https://git-lfs.github.com/spec/v1'):
            raise ValueError(f'{mesh} is a Git LFS pointer; run git lfs pull.')
    # Reuse the team's helper when its QGIS/GDAL dependencies are available.
    # Validate the grid/topology even in this case so bad mesh data cannot silently pass.
    fallback = GridSampler(field, meta)
    try:
        from terrain_mesh import TerrainMesh
    except ModuleNotFoundError as exc:
        if exc.name != 'osgeo':
            raise
        return fallback, 'GridSampler_equivalent_terrain_mesh_triangles'
    return TerrainMesh(field), 'TerrainMesh.elevation'


def classify(attrs, headings, spacing, preview_vasi=False):
    """Return fixture family, outward-facing bearing, beams, count and deferral reason.

    A beam bearing points FROM the fixture TOWARD the observer. Source dir_a/dir_b
    name landing directions, not beam bearings. Threshold/end lights are special:
    green faces the approach, red faces the runway interior (even if dir_b is blank).
    """
    group, kind, ref = [label(attrs,k) for k in ('light_group','light_type','ref')]
    a, b, end = [label(attrs,k) for k in ('dir_a','dir_b','end_id')]
    ca, cb = label(attrs,'color'), label(attrs,'color_b')
    fixture = label(attrs,'fixture')
    beams = []
    def axis(e):
        if (ref,e) not in headings:
            raise ValueError(f'Unknown runway/end association {ref}/{e}')
        return headings[ref,e]
    def beam(color, bearing):
        if color:
            beams.append({'color': color.replace('_FLASH',''), 'bearing_grid_deg': bearing,
                          'flashing': color.endswith('_FLASH')})
    if group == 'RUNWAY' and kind in RUNWAY_TYPES:
        if fixture not in {'INSET','ELEVATED'}:
            raise ValueError(f'Unknown runway fixture {fixture!r}')
        if kind == 'END':
            face = axis(b)
            beam(cb, face)
        else:
            face = (axis(a)+180)%360
            beam(ca, face)
            if kind == 'THRESHOLD_END':
                beam(cb, (face+180)%360)
            elif b:
                beam(cb, (axis(b)+180)%360)
        family = 'REIL' if kind == 'REIL' else f'RUNWAY_{fixture}'
        return family, face, beams, 1, None
    if group == 'PAPI_VASI':
        face = (axis(end) + 180) % 360
        vgsi = label(attrs, 'vgsi')

        # Four-unit PAPI installations.
        if vgsi.startswith('P') and kind.isdigit() and int(kind) > 0:
            return 'PAPI', face, [], 1, None

        # Nominal two-box VASI installations.
        if vgsi in ('V2L', 'V2R') and preview_vasi:
            return 'VASI', face, [], 2, None

        # Unsupported or unverified configurations remain deferred.
        return ('VASI', face, [], 0,'VASI reference placeholder; digitize actual units before placement')
    if group == 'APPROACH':
        face = (axis(end)+180)%360
        n = attrs.get('n_lights')
        if kind not in BAR_TYPES | {'SEQ_FLASHER'} or n is None or not float(n).is_integer() or n<1:
            return 'APPROACH', face, [], 0, 'Unsupported or incomplete approach component'
        n = int(n)
        beam(ca, face)
        if beams:
            beams[0]['flashing'] = bool(attrs.get('flashing'))
        reason = 'Multi-lamp bar spacing not verified; retained as source record' if n>1 and spacing is None else None
        if fixture not in {'INSET','ELEVATED'}:
            reason = 'Unknown approach fixture mounting type'
        return f'APPROACH_{fixture}', face, beams, n, reason
    if group == 'TAXIWAY' and kind == 'EDGE' and fixture == 'ELEVATED' and ca == 'BLUE':
        beam(ca, None)  # omnidirectional
        return 'TAXIWAY_EDGE', None, beams, 1, None
    return group or 'UNKNOWN', None, [], 0, 'No supported fixture preparation rule; review required'


def prepare(field, args):
    icao = field.icao
    path = ROOT/'St_Louis/Data/Culture/Airfields_Boeing'/icao/'Vectors'/f'{icao}_Lights.gpkg'
    meta = json.loads(field.working('terrain_metadata.json').read_text(encoding='utf-8'))
    if meta['airport'] != icao or meta['crs'] != 'EPSG:32615':
        raise ValueError('Terrain metadata airport or CRS mismatch')
    origin = [float(meta[k]) for k in ('origin_easting','origin_northing','origin_elevation')]
    if not all(map(math.isfinite, origin)):
        raise ValueError('Invalid scene origin')
    sampler, backend = terrain_sampler(field, meta, args.plan_only)
    data = gpd.read_file(path, engine='pyogrio', fid_as_index=True)
    if data.crs is None or data.crs.to_epsg() != 4326:
        raise ValueError(f'Expected EPSG:4326 source, got {data.crs}')
    if data.empty or REQUIRED-set(data.columns):
        raise ValueError(f'Empty lighting dataset or missing fields: {sorted(REQUIRED-set(data.columns))}')
    hdg = runway_headings(field.adip())
    records, fixtures, issues = [], [], []
    counts, deferred = Counter(), Counter()

    def ground(x,y):
        if sampler is None:
            return None
        z = float(sampler.elevation(x,y))
        if not math.isfinite(z):
            raise ValueError('Nonfinite terrain elevation')
        return z

    for fid, row in data.iterrows():
        sid = f'{icao}:{int(fid)}'
        attrs = {k:clean(v) for k,v in row.items() if k != 'geometry'}
        geom = row.geometry
        if geom is None or geom.is_empty or geom.geom_type != 'Point' or not geom.is_valid:
            raise ValueError(f'{sid}: expected valid point geometry')
        lon, lat = float(geom.x), float(geom.y)
        east, north = TO_UTM.transform(lon,lat)
        x,y = east-origin[0],north-origin[1]
        if not all(map(math.isfinite,(x,y))):
            raise ValueError(f'{sid}: invalid transformed coordinate')
        group,kind = label(attrs,'light_group'),label(attrs,'light_type')
        try:
            z = ground(x,y)
            family,face,beams,n,reason = classify(attrs, hdg, args.preview_bar_spacing_ft, args.preview_vasi)
        except ValueError as exc:
            raise ValueError(f'{sid}: {exc}') from exc
        counts[group]+=1
        record = {'source_id':sid,'source_fid':int(fid),'longitude':lon,'latitude':lat,
                  'anchor_local_m':[x,y,z],'attributes':attrs,'fixture_family':family,
                  'nominal_lamp_count':n,'facing_grid_deg':face,'placement_status':'DEFERRED' if reason else 'PREPARED'}
        records.append(record)
        if reason:
            record['reason']=reason
            deferred[group]+=1
            issues.append({'source_id':sid,'reason':reason})
            continue
        for i in range(n):

            # Preserve the original GIS record attributes.
            fixture_attrs = attrs.copy()
            fixture_kind = kind
            theta = math.radians(face or 0)

            if family == 'VASI':

                # Treat the original GIS reference point as the
                # nominal midpoint between the two VASI boxes.
                half_spacing = VASI_BAR_SPACING_FT / 2

                # Positive displacement moves toward the approach.
                longitudinal_ft = half_spacing if i == 0 else -half_spacing
                offset = longitudinal_ft * FT

                # Position VASI boxes parallel to the runway.
                px = x + offset * math.sin(theta)
                py = y + offset * math.cos(theta)

                glide_angle = float(attrs['angle_deg'])

                # Assign each box its nominal optical aiming angle.
                if i == 0:
                    fixture_kind = 'NEAR'
                    aim_angle = glide_angle - 0.5
                else:
                    fixture_kind = 'FAR'
                    aim_angle = glide_angle

                # Store individual VASI fixture attributes.
                fixture_attrs['station_ft'] = (
                    float(attrs['station_ft']) - longitudinal_ft
                )

                fixture_attrs['vasi_bar'] = fixture_kind
                fixture_attrs['vasi_unit'] = i + 1
                fixture_attrs['vasi_aim_deg'] = aim_angle
                fixture_attrs['vasi_spacing_ft'] = VASI_BAR_SPACING_FT
                fixture_attrs['verified'] = 0

                layout_method = 'PREVIEW_VASI_LAYOUT'

            else:

                # Preserve the existing MALSR and runway logic.
                offset = (
                    (i - (n - 1) / 2)
                    * args.preview_bar_spacing_ft * FT
                    if n > 1 else 0.0
                )

                # Position multi-lamp approach bars perpendicular
                # to the runway centerline.
                px = x + offset * math.cos(theta)
                py = y - offset * math.sin(theta)

                layout_method = (
                    'PREVIEW_BAR_SPACING' if n > 1
                    else 'SOURCE_POINT'
                )

            # Sample terrain independently for each fixture.
            pz = ground(px, py)

            # Convert local coordinates to longitude and latitude.
            plon, plat = TO_WGS.transform(
                px + origin[0],
                py + origin[1]
            )

            # Store the completed individual fixture.
            fixtures.append({
                'id': f'{sid}:{i+1}',
                'source_id': sid,
                'light_group': group,
                'light_type': fixture_kind,
                'fixture_family': family,
                'position_local_m': [px, py, pz],
                'longitude': plon,
                'latitude': plat,
                'facing_grid_deg': face,
                'rotation_z_deg': (
                    None if face is None else (-face) % 360
                ),
                'beams': beams,
                'snap_to_surface_in_blender': True,
                'layout_method': layout_method,
                'verified': 0 if n > 1 else attrs.get('verified'),
                'attributes': fixture_attrs
            })

    # Preserve co-located records (e.g. ALSF-2 bar + flasher) for later physical layout work.
    summary = {'airport':icao,'source_records':len(records),'prepared_records':len(records)-len(issues),
               'deferred_records':len(issues),'fixture_placements':len(fixtures),
               'records_by_group':dict(counts),'deferred_by_group':dict(deferred),
               'placements_by_group':dict(Counter(f['light_group'] for f in fixtures)),
               'source_verified_records':sum(r['attributes'].get('verified')==1 for r in records),
               'terrain_backend':backend,'plan_only':args.plan_only,
               'preview_bar_spacing_ft':args.preview_bar_spacing_ft}
    payload = {'schema_version':1,'airport':icao,'source_file':str(path.relative_to(ROOT)),
               'crs':'EPSG:32615','units':'metres','origin_easting':origin[0],'origin_northing':origin[1],
               'origin_elevation':origin[2],'vertical_datum':meta.get('vertical_datum'),
               'coordinate_convention':'X east, Y north, Z relative to origin elevation; all Z values are bare terrain (null in plan-only mode).',
               'orientation_convention':'Asset front is local +Y; rotation_z_deg is Blender CCW about +Z. Beam bearings are clockwise from grid north, outward toward observer.',
               'notes':['Not an as-built or FAA compliance certification.',
                        'Blender importer must snap to actual visible pavement/terrain and apply model-specific mounting height.',
                        'PAPI optical red/white behavior and flash timing must be implemented in Blender.',
                        'Do not use plan-only output to place 3D fixtures.',
                        'Optional multi-lamp expansion is a schematic spacing assumption; co-located bars/flashers require physical layout review.'],
               'summary':summary,'records':records,'fixtures':fixtures,'deferred':issues}
    return payload


def write_json(path, payload):
    """Atomic replacement: a failed serialization never truncates the previous report."""
    path.parent.mkdir(parents=True,exist_ok=True)
    tmp = path.with_suffix(path.suffix+'.tmp')
    try:
        tmp.write_text(json.dumps(payload,indent=2,allow_nan=False)+'\n',encoding='utf-8')
        tmp.replace(path)
    finally:
        if tmp.exists():
            tmp.unlink()


def main():
    parser = argparse.ArgumentParser(description=__doc__,formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('icao',type=str.upper,choices=[*ADIP_KEYS,'ALL'])
    parser.add_argument('--plan-only',action='store_true',help='Skip mesh sampling; Z is null and output is not ready for Blender')
    parser.add_argument('--preview-bar-spacing-ft',type=float,help='Optional unverified uniform spacing for multi-lamp approach bars')
    parser.add_argument('--work',type=Path,help='Alternative terrain working folder for a single airport')
    parser.add_argument('--preview-vasi', action='store_true', help='Generate nominal two-box VASI fixture placements')
    args = parser.parse_args()
    if args.work and args.icao=='ALL':
        parser.error('--work requires a single airport')
    if args.preview_bar_spacing_ft is not None and (not math.isfinite(args.preview_bar_spacing_ft) or args.preview_bar_spacing_ft<=0):
        parser.error('--preview-bar-spacing-ft must be finite and positive')
    failures=0
    for icao in ADIP_KEYS if args.icao=='ALL' else [args.icao]:
        field=Airfield(icao,args.work)
        try:
            payload=prepare(field,args)
            # Never overwrite production preparation with a plan-only or spacing-assumption preview.
            tag = ('lighting_plan' if args.plan_only else 'lighting_preview' if args.preview_bar_spacing_ft is not None or args.preview_vasi else 'lighting_blender')
            out=field.working(tag+'.json')
            write_json(out,payload)
            write_json(field.working(tag+'_summary.json'),payload['summary'])
            s=payload['summary']
            print(f"{icao}: {s['source_records']} records | {s['fixture_placements']} placements | {s['deferred_records']} deferred | {s['terrain_backend']}")
            print(f'  Wrote {out}')
        except Exception as exc:
            failures+=1
            print(f'{icao}: ERROR: {exc}',file=sys.stderr)
    return 1 if failures else 0


if __name__=='__main__':
    sys.exit(main())
