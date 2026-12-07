"""Create an additions-only KSTL lighting GeoPackage, following the KSUS pattern.

Uses the EXISTING KSTL_Lights.gpkg as the source anchors and the already
prepared KSTL_Physical_Lights.gpkg as candidate expanded lamp positions.
Only expanded approach-bar lamps not represented by a source anchor are added.
The original GeoPackages are never modified.

Run from repository root:
    python build_kstl_additional_lights.py \
      --source gis/Team_Boeing_STL/St_Louis/Data/Culture/Airfields_Boeing/KSTL/Vectors/KSTL_Lights.gpkg \
      --physical gis/Team_Boeing_STL/_working/terrain/KSTL/KSTL_Physical_Lights.gpkg \
      --output gis/Team_Boeing_STL/St_Louis/Data/Culture/Airfields_Boeing/KSTL/Vectors/KSTL_Additional_Lights.gpkg

Requires: geopandas, pyogrio, pandas, pyproj, shapely.
"""
import argparse
from collections import Counter
from pathlib import Path

import geopandas as gpd
import pandas as pd
import pyogrio

BAR_TYPES = {'CENTERLINE_BAR', 'SIDE_ROW_BAR', 'CROSSBAR_500', 'CROSSBAR_1000'}


def make_additions(source_path, physical_path, output_path):
    for p in (source_path, physical_path):
        if not p.is_file():
            raise FileNotFoundError(p)
    if output_path.exists():
        raise FileExistsError(f'Output already exists: {output_path}. Move or rename it first.')
    if output_path.resolve() in (source_path.resolve(), physical_path.resolve()):
        raise ValueError('Output must not overwrite source or physical GeoPackage')

    source_layers = pyogrio.list_layers(source_path)
    physical_layers = pyogrio.list_layers(physical_path)
    if len(source_layers) != 1 or len(physical_layers) != 1:
        raise ValueError('Expected one data layer in each GeoPackage')
    source = pyogrio.read_dataframe(source_path, layer=source_layers[0][0], fid_as_index=True)
    physical = pyogrio.read_dataframe(physical_path, layer=physical_layers[0][0])
    if source.crs is None or physical.crs is None:
        raise ValueError('Both inputs must have a known coordinate reference system')
    if len(source) != 4605:
        raise ValueError(f'Expected 4605 KSTL source records, found {len(source)}')
    if len(physical) != 5357:
        raise ValueError(f'Expected 5357 KSTL physical fixtures from the 3-ft preview, found {len(physical)}')
    mandatory = {'source_fid', 'fixture_id', 'light_group', 'light_type', 'geometry'}
    if not mandatory.issubset(physical.columns):
        raise ValueError(f'Physical export missing columns: {sorted(mandatory - set(physical.columns))}')
    if physical.fixture_id.isna().any() or physical.fixture_id.duplicated().any():
        raise ValueError('Missing or duplicate physical fixture IDs')
    if source.geometry.isna().any() or physical.geometry.isna().any():
        raise ValueError('Missing point geometries')
    if not source.geom_type.eq('Point').all() or not physical.geom_type.eq('Point').all():
        raise ValueError('Expected point geometries')

    bar_source = source[(source.light_group == 'APPROACH') & source.light_type.isin(BAR_TYPES)]
    bar_physical = physical[(physical.light_group == 'APPROACH') & physical.light_type.isin(BAR_TYPES)].copy()
    if len(bar_source) != 220:
        raise ValueError(f'Expected 220 approach bar source anchors, found {len(bar_source)}')
    if not set(bar_physical.source_fid.astype(int)).issubset(set(bar_source.index.astype(int))):
        raise ValueError('Physical bars contain unrecognized source FIDs; cannot safely subtract anchors')

    # Treat one lamp per bar as represented by the original source anchor.
    # Even-lamp bars have no central lamp: their two nearest lamps sit half
    # the preview spacing (1.5 ft) from the source center. This creates a
    # small preview-only displacement for the retained source point.
    metric_crs = 'EPSG:32615'
    source_xy = bar_source.to_crs(metric_crs)
    physical_xy = bar_physical.to_crs(metric_crs)
    keep_indices = []
    removed_anchor_ids = []
    max_anchor_dist_m = 0.0
    groups = bar_physical.groupby('source_fid', sort=False)
    if len(groups) != len(bar_source):
        raise ValueError('Not every source approach bar has physical lamp placements')
    for fid, sub in groups:
        fid = int(fid)
        original = source_xy.loc[fid].geometry
        distances = physical_xy.loc[sub.index].geometry.distance(original)
        anchor_index = distances.idxmin()
        anchor_dist = float(distances.loc[anchor_index])
        max_anchor_dist_m = max(max_anchor_dist_m, anchor_dist)
        lamp_count = int(source.loc[fid, 'n_lights'])
        expected_offset_m = 0.0 if lamp_count % 2 else 1.5 * 0.3048
        # Match the 3-ft preview geometry for odd AND even lamp counts.
        # Reject larger offsets that might indicate stale or mismatched inputs.
        if len(sub) != lamp_count:
            raise ValueError(f'Source FID {fid}: expected {lamp_count} lamps, found {len(sub)}')
        if abs(anchor_dist - expected_offset_m) > 0.15:
            raise ValueError(
                f'Source FID {fid}: nearest lamp {anchor_dist:.3f} m from anchor, '
                f'expected {expected_offset_m:.3f} m for {lamp_count}-lamp bar'
            )
        removed_anchor_ids.append(bar_physical.loc[anchor_index, 'fixture_id'])
        keep_indices.extend(idx for idx in sub.index if idx != anchor_index)

    additions = bar_physical.loc[keep_indices].copy()
    additions['addition_reason'] = 'EXTRA_BAR_LAMP'
    # The KSTL source already contains each PAPI position; do not double-count it.
    expected = len(bar_physical) - len(bar_source)
    if len(additions) != expected or len(additions) != 752:
        raise ValueError(f'Expected 752 extra KSTL bar lamps, found {len(additions)}')
    if not additions.fixture_id.is_unique:
        raise ValueError('Duplicate output IDs')
    if additions.geometry.isna().any() or additions.geometry.is_empty.any():
        raise ValueError('Invalid additions geometry')

    output_path.parent.mkdir(parents=True, exist_ok=True)
    # GeoPackage feature identifier gets a fresh FID; preserve source_fid and fixture_id.
    additions.to_file(output_path, layer='additional_lights', driver='GPKG', engine='pyogrio', index=False)
    verify = pyogrio.read_dataframe(output_path, layer='additional_lights')
    if len(verify) != 752 or not verify.fixture_id.is_unique:
        raise RuntimeError('Output verification failed')
    print(f'KSTL source records: {len(source)} (left untouched)')
    print(f'Physical preview placements: {len(physical)}')
    print(f'Approach-bar source anchors: {len(bar_source)}')
    print(f'Extra approach-bar lamps exported: {len(verify)}')
    print(f'Existing PAPI locations added: 0 (already in source)')
    print(f'Maximum anchor offset: {max_anchor_dist_m:.3f} m')
    print('By light type:', dict(Counter(verify.light_type)))
    print(f'Output: {output_path} (layer: additional_lights)')
    print('CAUTION: Preview lamp spacing is nominal/unverified, not as-built.')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', type=Path, required=True)
    parser.add_argument('--physical', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    make_additions(args.source, args.physical, args.output)


if __name__ == '__main__':
    main()