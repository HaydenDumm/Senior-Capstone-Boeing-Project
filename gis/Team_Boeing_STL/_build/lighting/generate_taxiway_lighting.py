"""Generate REVIEW-ONLY nominal blue taxiway edge lights from airport surfaces.
Run from anywhere after saving in gis/Team_Boeing_STL/_build/lighting/.
No existing airport data is edited. Requires geopandas, shapely >= 2, pyogrio.
"""
import argparse
from collections import Counter
import math
from pathlib import Path

import geopandas as gpd
from shapely.geometry import Point
from shapely.ops import unary_union

FT = 0.3048
CRS = 'EPSG:32615'
EDGE_OFFSET_FT = 5.0
STRAIGHT_SPACING_FT = 100.0
CURVE_SPACING_FT = 40.0
OTHER_PAVEMENT_CLEARANCE_FT = 10.0
MIN_SEPARATION_FT = 10.0
BUILDING_CLEARANCE_FT = 15.0
ROOT = Path(__file__).resolve().parents[2]


def line_parts(geom):
    if geom.is_empty:
        return
    if geom.geom_type in ('LineString', 'LinearRing'):
        if geom.length >= MIN_SEPARATION_FT * FT:
            yield geom
    elif hasattr(geom, 'geoms'):
        for part in geom.geoms:
            yield from line_parts(part)


def sample_line(line):
    """Sample with shorter intervals near bends (heuristic, not FAA curve design)."""
    length = line.length
    closed = line.is_ring
    def at(s):
        return line.interpolate(s % length if closed else max(0, min(length, s)))
    # Dense sampling estimates local change of direction across a ~100 ft window.
    n = max(1, math.ceil(length / (5 * FT)))
    step = length / n
    weights = [0.0]
    modes = []
    for i in range(n):
        s = (i + 0.5) * step
        a, b, c = at(s - 50 * FT), at(s), at(s + 50 * FT)
        u = (b.x-a.x, b.y-a.y)
        v = (c.x-b.x, c.y-b.y)
        turn = abs(math.degrees(math.atan2(u[0]*v[1]-u[1]*v[0], u[0]*v[0]+u[1]*v[1])))
        curved = turn >= 12.0
        spacing = (CURVE_SPACING_FT if curved else STRAIGHT_SPACING_FT) * FT
        modes.append('CURVE' if curved else 'STRAIGHT')
        weights.append(weights[-1] + step / spacing)
    # Equal increments in weighted distance distribute lights around the entire edge.
    from bisect import bisect_right
    intervals = max(1, math.ceil(weights[-1]))
    if closed:
        intervals = max(3, intervals)
    for k in range(intervals if closed else intervals + 1):
        w = weights[-1] * k / intervals
        j = min(n-1, max(0, bisect_right(weights, w)-1))
        fraction = (w-weights[j]) / (weights[j+1]-weights[j])
        yield at((j+fraction)*step), modes[j]


def generate(surfaces, lights, centerlines=None, buildings=None):
    """Inputs in UTM metres. Output rows in the same CRS, no side effects."""
    classes = surfaces['surface_class'].str.upper()
    taxi = unary_union(list(surfaces.loc[classes == 'TAXIWAY', 'geometry']))
    if taxi.is_empty:
        raise ValueError('No TAXIWAY polygons found')
    other = unary_union(list(surfaces.loc[classes != 'TAXIWAY', 'geometry']))
    paved = taxi.union(other)
    # Dissolve first; prevents lights at internal edges between touching taxiways.
    # Exclude edges adjacent to other pavement, including clipped entrance caps.
    edge = taxi.buffer(EDGE_OFFSET_FT * FT).boundary
    if not other.is_empty:
        edge = edge.difference(other.buffer(OTHER_PAVEMENT_CLEARANCE_FT * FT))
    named = None
    if centerlines is not None and 'ref' in centerlines.columns:
        named = centerlines[centerlines['ref'].fillna('').astype(str).str.strip() != ''].copy()
    building_zone = None
    if buildings is not None and len(buildings):
        building_zone = unary_union(list(buildings.geometry)).buffer(BUILDING_CLEARANCE_FT * FT)
    rows, rejected = [], Counter()
    existing = lights.geometry
    accepted = []
    # Stable ordering helps repeatability across runs on identical inputs.
    for line in sorted(line_parts(edge), key=lambda g: (*g.bounds, g.length)):
        for p, mode in sample_line(line):
            if building_zone is not None and building_zone.covers(p):
                rejected['near_building'] += 1
                continue
            if paved.covers(p):
                rejected['on_pavement'] += 1
                continue
            if not other.is_empty and other.distance(p) < OTHER_PAVEMENT_CLEARANCE_FT * FT - 1e-6:
                rejected['near_other_pavement'] += 1
                continue
            # Reject offset-line corners where another taxiway edge is too close.
            if not 2 * FT <= taxi.distance(p) <= 10 * FT:
                rejected['outside_offset_range'] += 1
                continue
            if len(existing) and existing.distance(p).min() < MIN_SEPARATION_FT * FT:
                rejected['near_existing_light'] += 1
                continue
            if any(p.distance(q) < MIN_SEPARATION_FT * FT for q in accepted):
                rejected['near_generated_light'] += 1
                continue
            ref = ''
            if named is not None and len(named):
                distances = named.geometry.distance(p)
                if distances.min() <= 80 * FT:
                    ref = str(named.loc[distances.idxmin(), 'ref']).strip()
            row = {c: None for c in lights.columns if c != lights.geometry.name}
            row.update(light_group='TAXIWAY', light_type='EDGE', ref=ref,
                       color='BLUE', fixture='ELEVATED', verified=0,
                       faa_ref='AC 150/5340-30J section 2.5 (design reference only)',
                       src='Generated from consolidated airport surfaces', src_date='',
                       method='NOMINAL_TAXIWAY_EDGE', src_layer='Taxiway_Lighting',
                       notes=f'Unverified simulation candidate; {mode} spacing heuristic; '
                             'actual installation and entrance geometry require review.',
                       geometry=p)
            rows.append(row)
            accepted.append(p)
    if not rows:
        raise ValueError('No candidate lights accepted; inspect input geometry and filters')
    return gpd.GeoDataFrame(rows, geometry='geometry', crs=CRS), rejected


def read(path):
    data = gpd.read_file(path, engine='pyogrio')
    if data.crs is None or data.empty:
        raise ValueError(f'Missing CRS or empty dataset: {path}')
    if (data.geometry.isna() | data.geometry.is_empty | ~data.geometry.is_valid).any():
        raise ValueError(f'Invalid geometry: {path}')
    return data.to_crs(CRS)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('icao', choices=['KSUS', '1H0', 'KSTL'], type=str.upper)
    parser.add_argument('--buildings', type=Path, action='append', help='Additional or alternative building footprint GeoPackage; repeat as needed')
    args = parser.parse_args()
    icao = args.icao
    vectors = ROOT / 'St_Louis/Data/Culture/Airfields_Boeing' / icao / 'Vectors'
    osm = ROOT / '_working/OSM' / icao
    out = ROOT / '_working/lighting' / icao / f'{icao}_Taxiway_Lighting_Preview_v2.gpkg'
    surfaces = read(vectors / f'{icao}_Surfaces.gpkg')
    lights = read(vectors / f'{icao}_Lights.gpkg')
    if (lights['light_group'] == 'TAXIWAY').any():
        raise ValueError('Existing taxiway lights found. Gap-filling requires separate review; no output written.')
    centerpath = osm / f'{icao}_OSM_Taxiway_Centerlines.gpkg'
    centerlines = read(centerpath) if centerpath.exists() else None
    paths = args.buildings or [
        ROOT / 'St_Louis/OSM/Buildings' / f'{icao}_OSM_Buildings.gpkg',
        osm / f'{icao}_OSM_Aero_Buildings.gpkg',
        osm / f'{icao}_OSM_Surrounding_Buildings.gpkg',
    ]
    import pandas as pd
    parts = []
    for path in paths:
        if not path.exists():
            if args.buildings:
                raise FileNotFoundError(path)
            continue
        data = read(path)
        if not data.geom_type.isin(['Polygon', 'MultiPolygon']).all():
            raise ValueError(f'Expected building polygons: {path}')
        parts.append(data[['geometry']])
        print(f'Building footprints: {len(data)} | {path}', flush=True)
    if not parts:
        raise FileNotFoundError('No building footprint layers found; supply --buildings PATH')
    buildings = gpd.GeoDataFrame(pd.concat(parts, ignore_index=True), geometry='geometry', crs=CRS)
    candidates, rejected = generate(surfaces, lights, centerlines, buildings)
    out.parent.mkdir(parents=True, exist_ok=True)
    if out.exists():
        raise FileExistsError(f'{out} exists; rename it before generating again')
    # Match consolidated field order and leave the original source untouched.
    candidates.to_crs(4326).to_file(out, layer=out.stem, driver='GPKG', engine='pyogrio')
    print(f'{icao}: {len(candidates)} nominal taxiway edge candidates')
    print('Rejected:', dict(rejected))
    print('Named candidates:', int((candidates['ref'] != '').sum()))
    print('Existing lighting records unchanged:', len(lights))
    print('Preview:', out)


if __name__ == '__main__':
    main()
