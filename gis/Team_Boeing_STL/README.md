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

## Layers (`_build/LAYER_CATALOG.csv` lists every file)

Each airfield has **five layers** in `St_Louis/Data/Culture/Airfields_Boeing/<ICAO>/Vectors/`, one GeoPackage each, one geometry type, EPSG:4326. Every feature keeps `src`, `src_date`, `method`, `verified` and `notes`, so provenance stays per feature. Counts are KSTL / KSUS / 1H0.

| Layer | Geometry | Type field | Contents | Features |
|---|---|---|---|---|
| `<ICAO>_Surfaces` | Polygon | `surface_class` | Every runway and paved surface, with **no overlaps** and grass islands left as holes. RUNWAY (FAA-surveyed outlines; the crossing area of two runways belongs to the longer one), TAXIWAY, APRON, RUNWAY_SHOULDER, TAXIWAY_SHOULDER, STOPWAY (blast pads / overruns). Pieces are merged per class + `ref` (shoulders per class), so one taxiway is usually one feature. Every non-grass hole was filled (imagery-checked), so the only holes left are grass islands (KSTL 74, KSUS 44, 1H0 5). 1H0 07/25 is RUNWAY with `surface = TURF`. Other fields: `ref` (runway / taxiway / apron name), `surface`, `width_ft`, `length_ft`, `movement_area`, plus the FAA runway attributes (PCN, treatment, edge lights...). | 391 / 72 / 10 |
| `<ICAO>_Marking_Lines` | LineString | `mark_type` | Painted lines: runway centreline / edge / end / threshold, taxiway and taxilane centrelines, hold lines (runway, ILS, LAHSO, intermediate), non-movement boundary, taxiway edges (solid / dashed). `left_side` gives the side convention. | 561 / 275 / 70 |
| `<ICAO>_Marking_Areas` | Polygon | `mark_type` | Painted runway areas: threshold stripes and bar, aiming point, TDZ bars, side stripes, designation numbers. | 432 / 133 / 36 |
| `<ICAO>_Lights` | Point | `light_group`, `light_type` | All lights: RUNWAY (edge, threshold/end, centreline, TDZ, REIL), APPROACH (ALS stations), TAXIWAY (edge), PAPI_VASI. `color` is the main colour; bidirectional fixtures also have `dir_a/dir_b/color_b`. | 4605 / 366 / 72 |
| `<ICAO>_Points` | Point | `point_type` | ARP, RUNWAY_END, THRESHOLD (with displaced distance), DESIGNATION (painted number anchor), NAVAID. | 40 / 17 / 11 |

**KSTL surfaces (2026-11-09): pavement buffers + offset shoulders.** Taxiways are the OSM centrelines buffered to 75 ft with 15 m fillets; paved pads from the imagery are kept with straightened outlines. Every shoulder is a pure offset of the pavement edge: each taxiway centreline piece side and each runway side has ONE width, measured on the Esri imagery as the median distance from the pavement edge to the first grass (`_build/hole_checks/KSTL_offset_measurements.json`), made consistent per taxiway (`_build/KSTL_shoulder_widths.json`; typical 8-10 m, 0 where grass meets the pavement). Pads get their own offset. Concave corners where shoulders meet are filled with an 8 m radius. Enclosed rings are all-or-nothing: filled when paved, kept as grass islands otherwise; island outlines get only a 3 m smoothing. Built by `build_offsets.py`, then `heal_slivers.py` and `build_edges.py`. **Second round (v6, 2026-11-09):** (1) extra offset passes on edges that still stopped short of the grass: the browser measured, per 6 m section, how far pavement continues past our edge (`edge_spec.py` → imagery check → `offset_pass.py`); each continuous stretch becomes one constant-width offset with 20 m cosine tapers (pass 1 +58,050 m², pass 2 +16,900 m²), then `smooth_islands.py` smooths island outlines (σ 4 m). (2) Blast pads at 06, 24, 11, 29, 30R and 12L added as STOPWAY rectangles on the runway axis, sized from the imagery (`pad_spec.py`, `add_pads.py`; 12R and 30L pads were already covered). (3) Shoulder pieces lying on grass (24 pieces, imagery ≥ 60 % grass) carved back (`carve_grass.py`) and re-offset to the grass line. Then `heal_slivers.py`, coverage simplify 0.3 m, `fix_valid.py`, `build_edges.py`. Imagery results in `_build/hole_checks/KSTL_e*`, `KSTL_pad_spec.json`, `KSTL_x_*`. Not covered yet: old service ramps (~80,000 m²); apron outlines still follow the imagery. Previous build: `_working/backups/kstl_offsets_v1_2026-11-09/`. **KSUS and 1H0 (v6, 2026-11-09), same method without shoulders (neither field has paved shoulders):** taxiways are the OSM centrelines buffered to their imagery-measured standard width (35 or 50 ft, `_build/<ICAO>_twy_widths.csv`) with 15 m fillets and imagery pads (`build_clean_surfaces.py`); non-grass holes filled (`finalize_surfaces.py`, GRASS_MAX 0.5); two imagery offset passes (`offset_pass.py`, second pass converged: KSUS +95 m², 1H0 0); island smoothing; a small blast pad at KSUS 26R (no others found); fillet-closed grass medians carved back (`carve_grass.py`, 26 pieces at KSUS, 3 at 1H0); wide ramps the 30 m offset check cannot reach given back from the previous imagery-traced build where the imagery shows < 30 % grass (`addback.py`). Then heal, simplify, `fix_valid.py`, `build_edges.py`. Imagery results in `_build/hole_checks/<ICAO>_e*`, `_x_pct`, `_rm_green`, `_b1_holeres`. Previous KSUS/1H0 layers: `_working/backups/backup_2026-11-09_pre_ksus_1h0_offsets.tgz`.

`src_layer` on Lights and Points names the old per-type layer a feature came from. The old per-type files (Runways, Runway_Lighting, Airfield_Surfaces, ...) are kept in `_working/source_layers/<ICAO>/` as the inputs for `consolidate.py`; empty placeholder layers (Airfield_Boundary, Airfield_Signs, Arresting_Gear, Apron_Floodlights, Rotating_Beacon, Runway_Overruns_Stopways, KSUS/1H0 Taxiway_Lighting) were dropped.

**Provenance (`method`):** runways, runway ends, thresholds, navaids and the ARP are FAA-surveyed (ADIP, NASR 2026-10-01). Runway markings and most lights are laid out to FAA standards from the surveyed thresholds (`FAA_STD_NOMINAL`, positions nominal; snap to imagery before `verified = 1`). KSTL edge and taxiway lights and KSTL/1H0 PAPIs come from OSM fixtures (`OSM*`). Taxiways and aprons are OSM outlines/centrelines plus Esri-imagery infill; shoulders are imagery-measured. Aprons are assumed non-movement; KSUS/1H0 paved `surface` is PAVED (concrete vs asphalt not verified).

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
| `build_marking_lines.py` | `python3` (geopandas) | Builds `<ICAO>_Marking_Lines.gpkg` from the FAA runway layers and the OSM staging layers. Usage: `python3 build_marking_lines.py <Team_Boeing_STL dir>`. It overwrites the Marking_Lines layers, so re-run it only before any hand edits. |
| `build_shoulders_edges.py` | `python3` (geopandas) | Builds the runway/taxiway shoulder polygons and adds TWY_EDGE / TWY_EDGE_DASHED rows to `<ICAO>_Marking_Lines`. Usage: `python3 build_shoulders_edges.py <Team_Boeing_STL dir> --out <dir>` (writes to `--out`; copy results into the Vectors folders). Run after `build_marking_lines.py`. |
| `build_surfaces.py` | `python3` (geopandas, rasterio, scikit-image) | Builds `<ICAO>_Airfield_Surfaces`, regenerates TWY_EDGE lines and extends hold lines in `<ICAO>_Marking_Lines`. Usage: `python3 build_surfaces.py <Team_Boeing_STL dir> --step2 <dir written by build_shoulders_edges.py> --masks _build/step3_masks --out <dir>`; copy results into the Vectors folders. The imagery masks were classified in a browser from Esri tiles: `mask_spec.py`/`mask_io.py` (pavement near the drafts) and `fill_spec.py`/`fill_io.py` (non-grass in pockets enclosed by the surfaces) and `band_spec.py`/`band_io.py` (pavement within 60 m of the surfaces, OSM buildings/parking/roads removed via Overpass). Mask edges are traced with sub-pixel contours, so outlines are smooth rather than cell-shaped. |
| `consolidate.py` | `python3` (geopandas) | Merges the per-type layers into the five deliverable layers above. Usage: `python3 consolidate.py _working/source_layers <out dir>` (input folder laid out `<ICAO>/Vectors/<ICAO>_<Layer>.gpkg`). Then run `finalize_surfaces.py`. Run it after any of the build scripts below, which still write the per-type layers. |
| `check_coverage.py` | `python3` (geopandas) | Coverage check of `<ICAO>_Surfaces`: schema, overlaps (none allowed, runways included), slivers/cracks, grass-island and vertex counts. Usage: `python3 check_coverage.py <Team_Boeing_STL dir> --qa <dir for report>`. Exit code 1 on any problem. Last run 2026-11-08: 0 overlaps and 0 slivers at all three airfields. |
| `finalize_surfaces.py` | `python3` (geopandas) | Final pass on `<ICAO>_Surfaces` after `consolidate.py`: fills every hole that is not a grass island (imagery check from `hole_spec.py`, results in `_build/hole_checks/`; a hole stays only if it is ≥ 70 % grass) with the neighbouring class, then merges pieces by class + `ref`. Usage: `python3 finalize_surfaces.py <consolidated Vectors dir> <out dir> _build/hole_checks`. Last run 2026-11-08: KSTL 29, KSUS 19, 1H0 7 holes filled. |
| `patch_styles.py` | `python3` (lxml) | Applies the readable project styling: Surfaces coloured by `surface_class` with no outlines, centrelines/holds emphasised and taxiway edges muted, small lights, one label per runway end. Usage: `python3 patch_styles.py <in.qgs> <out.qgs>`. |
| `measure_twy.py` → `build_clean_surfaces.py` → `finalize_surfaces.py` → `polish_surfaces.py` → `grow_rims.py` → `carve_smooth.py` → `heal_slivers.py` → `build_edges.py` | `python3` (geopandas) | KSTL buffer build, in that order: measure shoulder widths per centreline from the previous surfaces; build buffered taxiways/shoulders; merge pieces; join unnamed pieces, add back solid pavement outside the buffers, simplify; grow ring edges up to the grass (variable offset from the imagery); close slivers; draw edge lines and re-extend holds from the final surfaces. Each script's docstring has its usage. |
| `apply_osm_refinements.py` | `python3` (geopandas) | Run after the fetch. It uses OSM fixtures to refine PAPI stations and KSTL edge lights, and seeds KSTL taxiway lights. It also rebuilds the taxiway drafts with imagery-measured widths (KSTL 75 ft; KSUS 50 ft near 08R/26L, 35 ft elsewhere; 1H0 35 ft), drops taxilanes, and clips out runway pavement and aprons. |
| `export_for_blender.py` | QGIS Python console | **BlenderGIS imports Shapefile, not GeoPackage.** This exports every non-empty layer to `_working/blender_shp/<ICAO>/*.shp` in UTM 15N for Hayden. The `.gpkg` files remain the Boeing deliverable. |
| `make_project.py` | QGIS console or `python3` | Builds a fresh `.qgz` with the old per-type layer layout. Superseded by the current project file; kept for the basemap list and styling code. |
| `build_gis.py` | `python3` (geopandas) | Regenerates everything from `adip.json`. It **won't overwrite existing layers** unless you pass `--force`, so your edits are safe. |

Basemaps in the project come from the design doc's map-services list: ArcGIS World Imagery, Google Satellite/Hybrid/Terrain, NatGeo, OSM, Boundaries, and Mapzen Terrarium. Terrarium tiles hold encoded elevation for DEM work and aren't meant for viewing.

## Open issues for the team / Boeing
1. **1H0 runway 16/34 is limited to 12,500 lb max gross weight** (NASR remark; heavier aircraft need prior permission from the airport manager). An F‑15 weighs 5–6× that. The team chose 1H0 over KSET because of the 4,000 ft length rule, but the weight limit probably rules it out too. Confirm with Boeing.
2. KSUS: closed to aircraft over 100,000 lb, and military aircraft need 24-hour prior permission. An F‑15 is under 100,000 lb, so it's fine.
3. Medium-fidelity lighting: Boeing's medium definition doesn't say whether taxiway or approach lighting is included. All lighting layers are generated wherever FAA data shows the system.
4. 1H0 has no FAA airport diagram, only RNAV approach plates. Use imagery for its taxiway and apron layout.
5. Sources: data comes from `adip.faa.gov` (public API), the FAA ACs/Orders cited in the `faa_ref` fields, and OpenStreetMap (© OpenStreetMap contributors, ODbL) for features marked `method = OSM*`. OurAirports lists KSTL 12R/30L as 200 ft wide, while the FAA survey says 150 ft. The runway is marked at 150 ft with lights on the old 200 ft line (see above).
6. KSTL shoulders: built from imagery (27–28 ft on all four runways). The old note of 25 ft on 12R/30L was an estimate; transects measured 28 ft. KSUS and 1H0 have no paved shoulders.

## Additional repository assets

`Team_Boeing_STL.qgz` is the updated Desktop project using `St_Louis/Data/`. The previous repository map is preserved as `Team_Boeing_STL_repository.qgz`; it uses the separate `St_Louis/Airports/`, elevation and OSM assets. Those assets and the existing Blender scenes remain available. The combined `_build/LAYER_CATALOG.csv` includes both layouts.

# St. Louis Gaming Area – Team Boeing

GIS data and 3D scenes for three St. Louis airports: **Lambert (KSTL)**, **Spirit of St. Louis (KSUS)** and **Creve Coeur (1H0)**.

## How to look at it

- **Map data:** open `Team_Boeing_STL_repository.qgz` in QGIS. Everything is already loaded, grouped by airport.
- **3D scenes:** open `blender/KSTL/KSTL.blend` (or KSUS, 1H0) in Blender.

## What's where

- **`St_Louis/`**: the finished data for Boeing. Each airport's own layers (runways, taxiways, lighting, markings, navaids, detailed building models) are in `St_Louis/Data/Culture/Airfields_Boeing/<airport>/` (`Vectors/` layers, `Models/` building models; `St_Louis/Airports/` is an older copy no script uses); elevation, aerial imagery and OpenStreetMap buildings, roads and water each have one folder for the whole area. See `St_Louis/README.md`.
- **`_build/`**: the scripts that create everything, grouped by job: `gis_layers`, `terrain`, `scene`, `buildings`, `hero_buildings` and `region` (the rest of the 15 NM gaming area and its trees).
- **`_working/`**: raw downloads and in-between files. Not part of the delivery.

## Where the data comes from

- **FAA:** runways, navaids and airport points, surveyed.
- **FAA design standards:** runway lights, markings and approach lights, laid out to the official rules.
- **OpenStreetMap:** taxiways, aprons and buildings, checked against aerial photos.
- **USGS:** ground elevation and lidar (for building heights).

