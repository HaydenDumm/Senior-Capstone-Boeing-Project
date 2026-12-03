"""Stage reviewed taxiway edge lights without modifying the active GeoPackage.
Install under gis/Team_Boeing_STL/_build/lighting; run with KSUS.
"""
import argparse
from pathlib import Path
import shutil
import tempfile
import geopandas as gpd
import pandas as pd
import pyogrio

ROOT = Path(__file__).resolve().parents[2]


def normalized_attributes(frame):
    """Normalize missing values without changing any nonmissing attributes."""
    attrs = frame.drop(columns=frame.geometry.name).astype(object)
    return attrs.where(attrs.notna(), None)


def merge(source, preview, output):
    if output.exists():
        raise FileExistsError(f'Rename existing staged output first: {output}')
    for path in (source, preview):
        if not path.is_file():
            raise FileNotFoundError(path)
        if any(Path(str(path)+s).exists() for s in ('-wal','-shm','-journal')):
            raise RuntimeError(f'Close QGIS and other writers before copying {path}')
    layers = pyogrio.list_layers(source)
    if len(layers) != 1:
        raise ValueError('Expected exactly one source layer')
    layer = layers[0][0]
    base = pyogrio.read_dataframe(source, layer=layer, fid_as_index=True)
    new = pyogrio.read_dataframe(preview)
    if base.crs is None or new.crs is None or base.crs.to_epsg()!=4326 or new.crs.to_epsg()!=4326:
        raise ValueError('Expected EPSG:4326 in both inputs')
    if len(base)!=366 or (base.light_group=='TAXIWAY').any():
        raise ValueError('Expected untouched KSUS source with 366 records and no taxiway lights')
    if not len(new) or set(new.columns)!=set(base.columns):
        raise ValueError('Preview empty or fields do not match source')
    for field, expected in {'light_group':'TAXIWAY','light_type':'EDGE','color':'BLUE','fixture':'ELEVATED','verified':0}.items():
        if not new[field].eq(expected).fillna(False).all():
            raise ValueError(f'Unexpected preview value in {field}')
    if (new.geometry.isna() | new.geometry.is_empty | ~new.geometry.is_valid).any() or not new.geom_type.eq('Point').all():
        raise ValueError('Invalid preview geometry')
    if new.geometry.duplicated().any():
        raise ValueError('Duplicate preview points')
    new = new[base.columns].copy()
    for field in base.columns.drop(base.geometry.name):
        if pd.api.types.is_numeric_dtype(base[field]):
            new[field] = pd.to_numeric(new[field], errors='raise')
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent) as tmp:
        stage = Path(tmp)/output.name
        shutil.copy2(source, stage)
        pyogrio.write_dataframe(new, stage, layer=layer, append=True)
        after = pyogrio.read_dataframe(stage, layer=layer, fid_as_index=True)
        if len(after)!=len(base)+len(new) or not base.index.isin(after.index).all():
            raise ValueError('Unexpected merged record count or missing original IDs')
        pd.testing.assert_frame_equal(normalized_attributes(base), normalized_attributes(after.loc[base.index]), check_dtype=False, check_exact=True)
        if not base.geometry.geom_equals_exact(after.loc[base.index].geometry, tolerance=0).all():
            raise ValueError('Original coordinates changed')
        added = after.loc[~after.index.isin(base.index)]
        if len(added)!=len(new) or not added.light_group.eq('TAXIWAY').all():
            raise ValueError('Unexpected appended rows')
        # Verify appended geometry and non-null values in write order.
        if not added.geometry.reset_index(drop=True).geom_equals_exact(new.geometry.reset_index(drop=True), tolerance=0).all():
            raise ValueError('Appended coordinates changed')
        pd.testing.assert_frame_equal(normalized_attributes(new).reset_index(drop=True), normalized_attributes(added).reset_index(drop=True), check_dtype=False, check_exact=True)
        stage.rename(output)
    print(f'Original records preserved: {len(base)} (including original FIDs)')
    print(f'Taxiway records appended: {len(new)}')
    print(f'Total GIS records: {len(after)}')
    print(f'Expected physical placements with MALSR and VASI enabled: {441+len(new)}')
    print(f'Staged file: {output}')
    print('Active source unchanged.')


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('icao', choices=['KSUS'], type=str.upper)
    p.add_argument('--preview', type=Path)
    a = p.parse_args()
    work = ROOT/'_working/lighting'/a.icao
    source = ROOT/'St_Louis/Data/Culture/Airfields_Boeing'/a.icao/'Vectors'/f'{a.icao}_Lights.gpkg'
    merge(source, a.preview or work/f'{a.icao}_Taxiway_Lighting_Preview_v2.gpkg', work/f'{a.icao}_Lights_Staged.gpkg')

if __name__=='__main__':
    main()
