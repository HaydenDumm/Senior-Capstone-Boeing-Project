"""Export prepared lighting JSON to a separate WGS84 physical-fixture GeoPackage.
Install in gis/Team_Boeing_STL/_build/lighting/. Requires geopandas, pyogrio, pyproj.
This exports prepared positions, not post-snap Blender geometry or surveyed lights.
"""
import argparse
from collections import Counter
import json
import math
from pathlib import Path
import tempfile

import geopandas as gpd
from pyproj import Transformer

AIRPORTS = ('1H0', 'KSUS', 'KSTL')
LAYER = 'physical_lights'


def require(condition, message):
    if not condition:
        raise ValueError(message)


def export(airport, source, output, overwrite=False):
    source, output = Path(source), Path(output)
    require(output.suffix.lower() == '.gpkg', 'Output must be a GeoPackage')
    require(output.name.lower() == f'{airport}_Physical_Lights.gpkg'.lower(),
            'Output must be named <ICAO>_Physical_Lights.gpkg; source files are protected')
    require(not output.exists() or overwrite, f'{output} exists; use --overwrite after backing it up')
    for suffix in ('-wal', '-shm', '-journal'):
        require(not Path(str(output)+suffix).exists(), 'Close QGIS before replacing output')
    p = json.loads(source.read_text(encoding='utf-8-sig'))
    require(p['airport'] == airport and p['schema_version'] == 1, 'Airport/schema mismatch')
    require(p['crs'] == 'EPSG:32615' and p['units'] == 'metres', 'Unsupported local CRS/units')
    s = p['summary']
    require(not s['plan_only'], 'Plan-only data has no prepared elevations')
    origin = [float(p[k]) for k in ('origin_easting','origin_northing','origin_elevation')]
    require(all(map(math.isfinite, origin)), 'Invalid scene origin')
    records = {r['source_id']: r for r in p['records']}
    fixtures = p['fixtures']
    require(len(records) == len(p['records']) == s['source_records'], 'Source count/ID mismatch')
    require(len(fixtures) == s['fixture_placements'] and len(fixtures)>0, 'Fixture count mismatch')
    require(len(p['deferred']) == s['deferred_records'], 'Deferred count mismatch')
    expected = {k: int(r['nominal_lamp_count']) for k,r in records.items() if r['placement_status']=='PREPARED'}
    require(Counter(f['source_id'] for f in fixtures) == expected, 'Source-to-fixture count mismatch')
    require(len({f['id'] for f in fixtures}) == len(fixtures), 'Duplicate fixture IDs')
    groups = Counter(f['light_group'] for f in fixtures)
    require(groups == s['placements_by_group'], 'Group count mismatch')
    to_utm = Transformer.from_crs(4326, 32615, always_xy=True)
    rows = []
    for f in fixtures:
        a = dict(f['attributes'])  # Keep original and expanded GIS attributes.
        x,y,z = map(float, f['position_local_m'])
        lon,lat = float(f['longitude']),float(f['latitude'])
        require(all(map(math.isfinite,(x,y,z,lon,lat))) and -180<=lon<=180 and -90<=lat<=90, f"{f['id']}: invalid coordinate")
        east,north = to_utm.transform(lon,lat)
        require(math.hypot(east-origin[0]-x,north-origin[1]-y)<0.01, f"{f['id']}: geographic/local coordinates disagree")
        beams = f['beams']
        colors = list(dict.fromkeys(b['color'] for b in beams if b.get('color')))
        family = f['fixture_family']
        flashing = any(b.get('flashing',False) for b in beams) or bool(a.get('flashing'))
        # Display only: preserve both directional colors in source attributes and beams_json.
        display = 'RED/WHITE' if family in ('PAPI','VASI') else '/'.join(sorted(colors)) if colors else 'UNKNOWN'
        if flashing and display == 'WHITE':
            display = 'WHITE_FLASH'
        a.update(airport=airport, fixture_id=f['id'], source_id=f['source_id'],
                 source_fid=records[f['source_id']]['source_fid'],
                 source_light_type=records[f['source_id']]['attributes']['light_type'],
                 light_group=f['light_group'], light_type=f['light_type'], fixture_family=family,
                 longitude=lon, latitude=lat, local_x_m=x, local_y_m=y,
                 terrain_local_z_m=z, terrain_elevation_m=origin[2]+z,
                 vertical_datum=p.get('vertical_datum'), facing_grid_deg=f['facing_grid_deg'],
                 rotation_z_deg=f['rotation_z_deg'], layout_method=f['layout_method'],
                 verified=f['verified'], display_color=display, is_flashing=int(flashing),
                 beams_json=json.dumps(beams,separators=(',',':')), 
                 snap_to_surface=int(f['snap_to_surface_in_blender']), position_stage='PREPARED_JSON')
        rows.append(a)
    frame = gpd.GeoDataFrame(rows, geometry=gpd.points_from_xy([r['longitude'] for r in rows], [r['latitude'] for r in rows]), crs='EPSG:4326')
    output.parent.mkdir(parents=True, exist_ok=True)
    # Write and verify a temporary file before replacing any existing export.
    with tempfile.TemporaryDirectory(dir=output.parent) as temp:
        staged = Path(temp)/output.name
        frame.to_file(staged, layer=LAYER, driver='GPKG', engine='pyogrio', index=False)
        check = gpd.read_file(staged, layer=LAYER, engine='pyogrio')
        require(len(check)==len(frame) and check.crs.to_epsg()==4326, 'Export count/CRS mismatch')
        require(check.fixture_id.is_unique and set(check.fixture_id)==set(frame.fixture_id), 'Export IDs mismatch')
        lhs=frame.set_index('fixture_id').sort_index(); rhs=check.set_index('fixture_id').sort_index()
        require(lhs.geometry.equals(rhs.geometry), 'Export geometry mismatch')
        require(Counter(check.light_group)==groups, 'Export group count mismatch')
        if output.exists() and not overwrite:
            raise FileExistsError(output)
        staged.replace(output)
    print(f'{airport}: {len(records)} source records | {len(frame)} exported fixtures | {s["deferred_records"]} deferred')
    for family, count in sorted(Counter(frame.fixture_family).items()):
        print(f'  {family}: {count}')
    print(f'CRS: EPSG:4326 | unique fixture IDs: {len(frame)}')
    print(f'Wrote: {output} (layer: {LAYER})')
    return output


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('airport',type=str.upper,choices=AIRPORTS)
    parser.add_argument('--input',type=Path,help='Override prepared JSON path')
    parser.add_argument('--output',type=Path,help='Override physical GeoPackage path')
    parser.add_argument('--overwrite',action='store_true',help='Replace existing physical export only')
    args=parser.parse_args()
    root=Path(__file__).resolve().parents[2]
    airport=args.airport
    source=args.input or root/'_working'/'terrain'/airport/f'{airport}_lighting_blender.json'
    output=args.output or root/'St_Louis'/'Data'/'Culture'/'Airfields_Boeing'/airport/'Vectors'/f'{airport}_Physical_Lights.gpkg'
    export(airport,source,output,args.overwrite)


if __name__=='__main__':
    main()
