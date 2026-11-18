"""Read-only validation of consolidated airport lighting against the repository ADIP snapshot.

Install in gis/Team_Boeing_STL/_build/lighting/.
Run: python validate_lighting.py 1H0  (or KSUS, KSTL, ALL)
Requires GeoPandas and pyogrio. Reports are written under _working/lighting_validation.
A successful structural audit is not an FAA compliance or as-built location certification.
"""
import argparse
from collections import Counter, defaultdict
import csv
import json
import math
from pathlib import Path
import re
import sys

import geopandas as gpd
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from airfield import ROOT, Airfield, ADIP_KEYS

GROUPS = {'RUNWAY', 'APPROACH', 'PAPI_VASI', 'TAXIWAY', 'BEACON', 'FLOODLIGHT'}
RUNWAY_TYPES = {'EDGE', 'CENTERLINE', 'THRESHOLD', 'THRESHOLD_END', 'END', 'TDZ', 'REIL'}
APPROACH_TYPES = {'CENTERLINE_BAR', 'CROSSBAR_500', 'CROSSBAR_1000', 'SIDE_ROW_BAR', 'SEQ_FLASHER', 'UNMODELLED'}
REQUIRED = {'light_group', 'light_type', 'ref', 'end_id', 'color', 'fixture', 'rotation_deg',
            'station_ft', 'dir_a', 'dir_b', 'color_b', 'src', 'src_date', 'method', 'verified', 'src_layer'}


def value(row, key):
    """Normalize missing attributes without converting null to the text 'nan'."""
    v = row.get(key)
    return '' if v is None or pd.isna(v) else str(v).strip()


def number(row, key):
    try:
        n = float(row.get(key))
        return n if math.isfinite(n) else None
    except (TypeError, ValueError):
        return None


def write_csv(path, rows, columns):
    with path.open('w', newline='', encoding='utf-8-sig') as stream:
        writer = csv.DictWriter(stream, fieldnames=columns)
        writer.writeheader()
        writer.writerows(rows)


def audit(icao, path, airport):
    issues, coverage = [], []
    counts = Counter()
    group_counts = Counter()
    total = 0
    lamp_count = 0
    def issue(level, code, message, *, ref='', fid='', affected=1):
        issues.append(dict(severity=level, code=code, ref=ref, fid=fid,
                           affected=affected, message=message))
    def check(system, ref, expected, observed, status, note=''):
        coverage.append(dict(system=system, ref=ref, expected=expected,
                             observed=observed, status=status, note=note))
        if status in {'MISSING', 'MISMATCH', 'INCOMPLETE', 'REVIEW'}:
            issue('REVIEW', 'COVERAGE_' + status, f'{system}: {expected}; observed {observed}. {note}', ref=ref)
    def finish():
        severity = Counter(x['severity'] for x in issues)
        return dict(airport=icao, input=str(path), adip_effective_date=airport.get('effectiveDate'),
                    records=total, approach_nominal_lamp_count=lamp_count,
                    groups=dict(group_counts), types={f'{g}/{t}': n for (g,t),n in sorted(counts.items())},
                    error_findings=severity['ERROR'], review_findings=severity['REVIEW'],
                    info_findings=severity['INFO'], status='ERROR' if severity['ERROR'] else
                    'REVIEW_REQUIRED' if severity['REVIEW'] else 'STRUCTURAL_CHECKS_PASSED'), issues, coverage
    if not path.is_file():
        issue('ERROR', 'MISSING_FILE', 'Consolidated lighting GeoPackage not found.')
        return finish()
    try:
        data = gpd.read_file(path, engine='pyogrio', fid_as_index=True)
    except Exception as exc:
        issue('ERROR', 'READ_FAILED', str(exc))
        return finish()
    total = len(data)
    missing = REQUIRED - set(data.columns)
    if missing:
        issue('ERROR', 'MISSING_FIELDS', ', '.join(sorted(missing)))
        return finish()
    if data.crs is None or data.crs.to_epsg() != 4326:
        issue('ERROR', 'CRS', f'Expected EPSG:4326; found {data.crs}.')
    if not total:
        issue('ERROR', 'EMPTY_DATASET', 'No lighting records.')
    runways = {r['runwayIdentifier']: r for r in airport['runways']}
    by_runway, colocated = defaultdict(list), defaultdict(list)
    attr_gaps = Counter()
    verified_counts = Counter()
    for fid, row in data.iterrows():
        group, typ, ref, end = (value(row, k) for k in ('light_group','light_type','ref','end_id'))
        counts[group,typ] += 1
        group_counts[group] += 1
        verified_counts[value(row,'verified')] += 1
        def flag(level, code, message):
            issue(level, code, message, ref=ref, fid=str(fid))
        geom = row.geometry
        if geom is None or geom.is_empty or geom.geom_type != 'Point' or not geom.is_valid:
            flag('ERROR','GEOMETRY','Expected a valid, nonempty point.')
        elif not (math.isfinite(geom.x) and math.isfinite(geom.y)):
            flag('ERROR','COORDINATES','Nonfinite point coordinates.')
        else:
            if data.crs is not None and data.crs.to_epsg() == 4326 and not (-180 <= geom.x <= 180 and -90 <= geom.y <= 90):
                flag('ERROR','COORDINATES','Longitude or latitude outside geographic bounds.')
            colocated[(geom.x,geom.y)].append((str(fid),group,typ,ref,end))
        if group not in GROUPS:
            flag('ERROR','UNKNOWN_GROUP',f'Unsupported group {group!r}.')
        if group in {'RUNWAY','APPROACH','PAPI_VASI'}:
            by_runway[ref].append(row)
            if ref not in runways:
                flag('ERROR','UNKNOWN_RUNWAY','Runway reference does not exist in ADIP snapshot.')
            else:
                ends = {e['runwayEndId'] for e in runways[ref]['ends']}
                if group in {'APPROACH','PAPI_VASI'} and end not in ends:
                    flag('ERROR','INVALID_END','Missing or invalid runway end association.')
                for field in ('dir_a','dir_b'):
                    direction = value(row, field)
                    if direction and direction not in ends:
                        flag('ERROR','INVALID_DIRECTION',f'{field}={direction} is not a runway end.')
        if group == 'RUNWAY':
            if typ not in RUNWAY_TYPES:
                flag('REVIEW','UNKNOWN_RUNWAY_TYPE',typ)
            if value(row,'fixture') not in {'INSET','ELEVATED'}:
                flag('REVIEW','FIXTURE','Missing or unsupported runway fixture classification.')
            if not (value(row,'color') or value(row,'color_b')):
                flag('ERROR','COLOR','No runway light color specified in either direction.')
            if not value(row,'rotation_deg'):
                attr_gaps['runway_rotation'] += 1
        elif group == 'APPROACH':
            n = number(row,'n_lights')
            if typ == 'UNMODELLED':
                flag('REVIEW','UNMODELLED_ALS','Approach system is an unmodelled placeholder.')
            elif n is None or n < 1 or not n.is_integer():
                flag('ERROR','LAMP_COUNT','Approach record needs a positive integer n_lights.')
            else:
                lamp_count += int(n)
            if typ not in APPROACH_TYPES:
                flag('REVIEW','UNKNOWN_APPROACH_TYPE',typ)
        elif group == 'PAPI_VASI':
            if not value(row,'vgsi'):
                flag('ERROR','VGSI','Missing indicator system code.')
            if number(row,'angle_deg') is None:
                flag('REVIEW','VGSI_ANGLE','Missing glide-path angle.')
        elif group == 'TAXIWAY' and not ref:
            attr_gaps['taxiway_ref'] += 1
        rotation = number(row,'rotation_deg')
        if value(row,'rotation_deg') and (rotation is None or not 0 <= rotation < 360):
            flag('REVIEW','ROTATION_RANGE','Rotation must be in [0,360) degrees.')
        for field in ('src','src_date','method'):
            if not value(row,field):
                attr_gaps[field] += 1
        if value(row,'verified') not in {'0','1','0.0','1.0'}:
            flag('REVIEW','VERIFIED_FLAG','Expected 0 or 1.')
    for key,n in sorted(attr_gaps.items()):
        messages = {'runway_rotation':'Runway orientations must be derived where directional rendering requires them.',
                    'taxiway_ref':'Taxiway IDs are missing; review spatial associations.',
                    'src_date':'Missing source dates; preserve evidence provenance.',
                    'src':'Missing source attribution.', 'method':'Missing generation method.'}
        issue('REVIEW','MISSING_' + key.upper(),messages[key], affected=n)
    unverified = verified_counts['0'] + verified_counts['0.0']
    if unverified:
        issue('REVIEW','UNVERIFIED','Records remain nominal or unverified; imagery/as-built verification is separate.',affected=unverified)
    known_pairs, other_pairs = 0, 0
    for xy, rows in colocated.items():
        if len(rows) < 2:
            continue
        is_bar_pair = (len(rows)==2 and all(r[1]=='APPROACH' for r in rows)
                       and {r[2] for r in rows}=={'CENTERLINE_BAR','SEQ_FLASHER'}
                       and rows[0][3:]==rows[1][3:])
        if is_bar_pair:
            known_pairs += 1
        else:
            other_pairs += 1
            issue('REVIEW','COLOCATED',f'{len(rows)} records at the same coordinates; inspect before changing.',
                  ref=rows[0][3],fid=';'.join(r[0] for r in rows),affected=len(rows))
    if known_pairs:
        issue('INFO','BAR_FLASHER_COLOCATION','Centerline bar and sequential flasher share station coordinates; keep both pending physical layout review.',affected=known_pairs*2)
    for rid, runway in runways.items():
        rows = by_runway[rid]
        def select(group, types=None, end=None, direction=None):
            return [r for r in rows if value(r,'light_group')==group
                    and (types is None or value(r,'light_type') in types)
                    and (end is None or value(r,'end_id')==end)
                    and (direction is None or value(r,'dir_a')==direction)]
        def presence(system, ref, expected, n):
            status = ('PRESENT' if n else 'MISSING') if expected else ('REVIEW' if n else 'NOT_INDICATED')
            check(system,ref,'Indicated' if expected else 'Not indicated',n,status,
                  'Inventory presence only; not a layout certification.')
        lighted = runway.get('edgeLightIntensity') in {'HIGH','MED','LOW'}
        presence('Runway edge',rid,lighted,len(select('RUNWAY',{'EDGE'})))
        presence('Runway centerline',rid,any(e.get('centerlineLightFlag')=='Y' for e in runway['ends']),len(select('RUNWAY',{'CENTERLINE'})))
        for e in runway['ends']:
            end=e['runwayEndId']; ref=f'{rid}:{end}'
            presence('Threshold',ref,lighted,len(select('RUNWAY',{'THRESHOLD','THRESHOLD_END'},direction=end)))
            end_lights=[r for r in select('RUNWAY',{'END','THRESHOLD_END'})
                        if (value(r,'light_type')=='THRESHOLD_END' and value(r,'dir_a')==end)
                        or (value(r,'light_type')=='END' and value(r,'dir_b')==end)]
            presence('Runway end',ref,lighted,len(end_lights))
            presence('Touchdown zone',ref,e.get('touchdownLightFlag')=='Y',len(select('RUNWAY',{'TDZ'},direction=end)))
            reil=len(select('RUNWAY',{'REIL'},direction=end))
            reil_expected=e.get('reilFlag')=='Y'
            check('REIL',ref,'2 fixtures' if reil_expected else 'Not indicated',reil,
                  ('PRESENT' if reil==2 else 'INCOMPLETE') if reil_expected else ('REVIEW' if reil else 'NOT_INDICATED'))
            als=(e.get('approachLightingSystem') or '').upper()
            ar=select('APPROACH',end=end)
            if als:
                status='MISSING' if not ar else 'MISMATCH' if any(value(r,'als_type')!=als for r in ar) else 'INCOMPLETE' if any(value(r,'light_type')=='UNMODELLED' for r in ar) else 'PRESENT'
                check('Approach',ref,als,len(ar),status,'Verify individual bar/fixture layout separately.')
            else:
                presence('Approach',ref,False,len(ar))
            vgsi=(e.get('vgsi') or '').upper()
            vr=select('PAPI_VASI',end=end)
            if vgsi:
                units=re.match(r'P(\d+)',vgsi)
                if not vr:
                    status='MISSING'
                elif any(value(r,'vgsi')!=vgsi for r in vr):
                    status='MISMATCH'
                elif units:
                    count=int(units.group(1))
                    actual=[value(r,'light_type') for r in vr]
                    status='PRESENT' if Counter(actual)==Counter(str(i) for i in range(1,count+1)) else 'INCOMPLETE'
                else:
                    status='INCOMPLETE' if any(value(r,'light_type')=='0' for r in vr) else 'REVIEW'
                check('VGSI',ref,vgsi,len(vr),status,'Unit 0 is a VASI reference placeholder, not a finished installation.' if vgsi.startswith('V') else 'Check physical siting and optical angles separately.')
            else:
                presence('VGSI',ref,False,len(vr))
    beacon=airport.get('beaconLensColor')
    check('Beacon',icao,beacon or 'Not indicated',group_counts['BEACON'],
          ('PRESENT' if group_counts['BEACON'] else 'MISSING') if beacon else 'REVIEW',
          'Confirm project scope and actual location.')
    for group,label in [('TAXIWAY','Taxiway lights'),('FLOODLIGHT','Apron floodlights')]:
        check(label,icao,'Installation and scope require separate evidence',group_counts[group],'REVIEW',
              'ADIP snapshot is not a complete fixture inventory for this category.')
    return finish()


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('icao',choices=[*ADIP_KEYS,'ALL'])
    parser.add_argument('--input-dir',type=Path,help='Optional folder containing <ICAO>_Lights.gpkg files directly')
    parser.add_argument('--adip',type=Path,help='Optional alternate ADIP JSON snapshot')
    parser.add_argument('--report-dir',type=Path,default=ROOT/'_working'/'lighting_validation')
    args=parser.parse_args()
    airports=list(ADIP_KEYS) if args.icao=='ALL' else [args.icao]
    args.report_dir.mkdir(parents=True,exist_ok=True)
    summaries=[]
    for icao in airports:
        source=args.input_dir/f'{icao}_Lights.gpkg' if args.input_dir else ROOT/'St_Louis'/'Data'/'Culture'/'Airfields_Boeing'/icao/'Vectors'/f'{icao}_Lights.gpkg'
        airport=json.loads(args.adip.read_text(encoding='utf-8'))[ADIP_KEYS[icao]] if args.adip else Airfield(icao).adip()
        summary,issues,coverage=audit(icao,source,airport)
        out=args.report_dir/icao
        out.mkdir(exist_ok=True)
        (out/'summary.json').write_text(json.dumps(summary,indent=2),encoding='utf-8')
        write_csv(out/'issues.csv',issues,['severity','code','ref','fid','affected','message'])
        write_csv(out/'coverage.csv',coverage,['system','ref','expected','observed','status','note'])
        summaries.append(summary)
        print(f"{icao}: {summary['records']} records | {summary['error_findings']} errors | {summary['review_findings']} review findings | {summary['status']}")
    (args.report_dir/'summary.json').write_text(json.dumps(summaries,indent=2),encoding='utf-8')
    print(f'Reports: {args.report_dir.resolve()}')
    return int(any(s['error_findings'] for s in summaries))


if __name__=='__main__':
    raise SystemExit(main())
