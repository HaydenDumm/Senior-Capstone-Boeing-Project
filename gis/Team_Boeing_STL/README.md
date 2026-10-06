# Team Boeing – St. Louis gaming area GIS (KSTL / KSUS / 1H0)

Open **`Team_Boeing_STL.qgz`** in QGIS. Paths are relative, so the folder can live anywhere (or in the GitHub repo).

## What's here

```
Team_Boeing_STL/
├─ Team_Boeing_STL.qgz              QGIS project: all layers grouped + design-doc basemaps
├─ St_Louis/Data/
│  ├─ Gaming_Area_15NM.gpkg         15 NM circles (per airfield), union, bbox
│  └─ Culture/
│     ├─ Airfields_Boeing/{KSTL,KSUS,1H0}/{Models,Textures,Vectors,Elevation}
│     └─ OSM/{Buildings,Roads/{Arterials,MajorHighways,MinorHighways,Residential},Waterbodies}
├─ St_Louis_Imagery/Data/Imagery/
└─ _build/                          scripts + source data (exclude when packaging for Boeing)
```

This matches the folder structure in the project research doc. Every vector file is one GeoPackage holding one layer with a single geometry type in **EPSG:4326 (WGS 84)**, as the spec requires. The project displays in UTM 15N so measurements come out in feet/metres. The data itself stays in WGS 84.

## Layer status (`_build/LAYER_CATALOG.csv` lists every file)

| Status | Layers | Notes |
|---|---|---|
| **Surveyed** (FAA ADIP, NASR effective 2026‑10‑01) | Runways, Runway_Centerlines, Runway_Ends, Runway_Thresholds, Navaids (ILS GS/LOC, VOT, DME), Airport_Reference_Point | Runway polygons are the FAA-surveyed pavement outlines. End attributes include ALS type, VGSI, marking class, TDZ/CL lights, REIL, displaced thresholds and declared distances. |
| **Generated, nominal** (`method = FAA_STD_NOMINAL`, `verified = 0`) | Runway_Lighting (edge, threshold/end, centerline, TDZ, REIL), Approach_Lighting (ALSF‑2 / MALSR / MALS light-bar stations), Glideslope_Indicators (PAPI units / VASI placeholder), Runway_Markings (threshold stripes, threshold bar, aiming point, TDZ bars, centerline, side stripes), Runway_Designations | Laid out from the surveyed thresholds using AC 150/5340‑30J, AC 150/5340‑1M and FAA Order JO 6850.2C. Pattern, count, colour and size follow the standard. **Positions are nominal**, so snap them to imagery. |
| **Refined from OSM** (`method` starts with `OSM`, `verified = 0`) | KSTL Runway_Lighting edge lights (312 OSM fixtures + 77 gap-fill), KSTL & 1H0 Glideslope_Indicators (PAPI station from OSM, standard unit layout), KSTL Taxiway_Lighting (2,128 OSM taxiway edge lights) | Applied by `_build/apply_osm_refinements.py` on 2026-10-06. Details are in `_build/osm_refinement_log.txt`. |
| **Empty, schema ready** | Taxiways, Ramps_Aprons, Runway_Shoulders, Runway_Overruns_Stopways, Airfield_Boundary, Taxiway_Markings, Airfield_Signs, Rotating_Beacon, Arresting_Gear (KSTL), Apron_Floodlights (KSTL), KSUS/1H0 Taxiway_Lighting | The public ADIP data doesn't include these. Digitize them from imagery and the airport diagrams, or start from the OSM staging layers below. **`_working/OSM/<ICAO>/<ICAO>_OSM_Taxiway_Draft_Polygons.gpkg`** is a cleaned taxiway surface ready to review. |

### Accuracy checks done
- Runway lengths from the surveyed end coordinates match NASR within 1 ft, and polygon widths match exactly.
- All generated markings fall inside the pavement. A secondary runway's markings are interrupted where it crosses a primary runway (06/24 at 12R/30L).
- Overlay on Esri World Imagery (12R, 30R, 24):
  - The pavement outlines, threshold bar and stripe layout line up with the paint.
  - Painted stripes and TDZ bars sit about 3–10 ft along-runway from nominal.
  - **Snap marking features to imagery before setting `verified = 1`.**
- Cross-check against OSM-mapped fixtures (2026-10-06):
  - OSM runway lines sit 2–6 ft from the FAA centerlines at KSTL.
  - Approach-light stations: 4 ft median from OSM's mapped ALS.
  - PAPI: the nominal TCH/tan(GPA) estimate was 140–450 ft short along the runway. KSTL and 1H0 stations now come from OSM (residual 2–13 ft). KSUS has no OSM PAPIs, so it is still nominal; check it on imagery.
  - Edge lights: KSTL uses OSM positions. KSUS and 1H0 generated edge lights moved from 5 ft to 10 ft outside the edge, which is the KSTL-observed value and within the AC 2–10 ft limit.
  - Threshold/end lights moved 6 ft outside the threshold (OSM residual 3.8 ft median).
  - **KSTL 12R/30L:** the marked width is 150 ft with 25 ft paved shoulders, but the edge lights sit on the old 200 ft line (about 35 ft outside the 150 ft edge, confirmed on imagery). The outboard threshold/end lights were moved into line with them.
  - 1H0 turf 07/25: the FAA polygon matches the mowed strip on imagery. OSM's line is about 70 ft off and was ignored.

## Scripts (`_build/`)
| Script | Run from | Does |
|---|---|---|
| `fetch_osm_aeroways.py` | QGIS Python console | Pulls OSM taxiways, aprons, hold positions, blast pads, aero buildings and windsocks into `_working/OSM/<ICAO>/` and adds them to the project as **unverified**. It also makes rough draft taxiway polygons (75 ft default width). |
| `apply_osm_refinements.py` | `python3` (geopandas) | Run after the fetch. It uses OSM fixtures to refine PAPI stations and KSTL edge lights, and seeds KSTL taxiway lights. It also rebuilds the taxiway drafts with imagery-measured widths (KSTL 75 ft; KSUS 50 ft near 08R/26L, 35 ft elsewhere; 1H0 35 ft), drops taxilanes, and clips out runway pavement and aprons. |
| `export_for_blender.py` | QGIS Python console | **BlenderGIS imports Shapefile, not GeoPackage.** This exports every non-empty layer to `_working/blender_shp/<ICAO>/*.shp` in UTM 15N for Hayden. The `.gpkg` files remain the Boeing deliverable. |
| `make_project.py` | QGIS console or `python3` | Rebuilds the `.qgz` (styles, groups, basemaps). |
| `build_gis.py` | `python3` (geopandas) | Regenerates everything from `adip.json`. It **won't overwrite existing layers** unless you pass `--force`, so your edits are safe. |

Basemaps in the project come from the design doc's map-services list: ArcGIS World Imagery, Google Satellite/Hybrid/Terrain, NatGeo, OSM, Boundaries, and Mapzen Terrarium. Terrarium tiles hold encoded elevation for DEM work and aren't meant for viewing.

## Open issues for the team / Boeing
1. **1H0 runway 16/34 is limited to 12,500 lb max gross weight** (NASR remark; heavier aircraft need prior permission from the airport manager). An F‑15 weighs 5–6× that. The team chose 1H0 over KSET because of the 4,000 ft length rule, but the weight limit probably rules it out too. Confirm with Boeing.
2. KSUS: closed to aircraft over 100,000 lb, and military aircraft need 24-hour prior permission. An F‑15 is under 100,000 lb, so it's fine.
3. Medium-fidelity lighting: Boeing's medium definition doesn't say whether taxiway or approach lighting is included. All lighting layers are generated wherever FAA data shows the system.
4. 1H0 has no FAA airport diagram, only RNAV approach plates. Use imagery for its taxiway and apron layout.
5. Sources: data comes from `adip.faa.gov` (public API), the FAA ACs/Orders cited in the `faa_ref` fields, and OpenStreetMap (© OpenStreetMap contributors, ODbL) for features marked `method = OSM*`. OurAirports lists KSTL 12R/30L as 200 ft wide, while the FAA survey says 150 ft. The runway is marked at 150 ft with lights on the old 200 ft line (see above).
6. KSTL shoulders: imagery shows 25 ft paved shoulders on 12R/30L (and shoulders on the other runways). `Runway_Shoulders` is still empty, so digitize the shoulders from imagery.
