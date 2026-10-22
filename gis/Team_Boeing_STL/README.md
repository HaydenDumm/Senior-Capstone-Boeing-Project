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
| **From OSM, checked against imagery 2026-10-19** (`verified = 1`) | Taxiways (KSTL 149, KSUS 68, 1H0 4 pieces), Ramps_Aprons (8 / 22 / 2), Airfield_Boundary | Written by `_build/promote_osm_drafts.py`. The reviewed draft pavement is cut into one polygon per taxiway piece by nearest OSM centerline. Junctions go to the named, longer taxiway, so a taxiway is also split where it crosses a longer one or a runway. `twy_id` comes from OSM `ref` tags, carried along unnamed segments that continue a named one. Pieces with an empty `twy_id` (all of 1H0, plus short connectors and hangar lanes elsewhere) need names from the airport diagram. Aprons have runway and apron-to-apron overlap removed. |
| **Empty, schema ready** | Runway_Shoulders, Runway_Overruns_Stopways, Taxiway_Markings, Airfield_Signs, Rotating_Beacon, Arresting_Gear (KSTL), Apron_Floodlights (KSTL), KSUS/1H0 Taxiway_Lighting | The public ADIP data doesn't include these. Digitize them from imagery and the airport diagrams, or start from the OSM staging layers below. **`_working/OSM/<ICAO>/<ICAO>_OSM_Taxiway_Draft_Polygons.gpkg`** is a cleaned taxiway surface ready to review. |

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

| `promote_osm_drafts.py <ICAO> [--force] [--unverified]` | `python-qgis` | Copies the reviewed OSM taxiway/apron/boundary drafts into the deliverable `Taxiways`, `Ramps_Aprons` and `Airfield_Boundary` layers (see Layer status). Won't overwrite filled layers without `--force`. |
| `add_dem_layers.py` | `python-qgis` | Adds each airfield's 10 m DEM from `_working/terrain/<ICAO>/` to the `.qgz` (Terrain group, hidden). Re-run it after `make_project.py`. |

### Terrain and Blender pipeline (same for every airfield)
Each script takes the airfield code (`KSTL`, `KSUS` or `1H0`). Run them in this order. `python-qgis` is `C:\Program Files\QGIS 4.2.2\bin\python-qgis.bat`.

| Step | Command | Does |
|---|---|---|
| 1 | `python-qgis prepare_terrain.py <ICAO>` | Crops the USGS 1/3 arc-second tile (stored once in `KSTL/Elevation/`) to 10 × 10 km around the ARP. Writes the DEM, height array, metadata and the 20 m terrain mesh to `_working/terrain/<ICAO>/`. |
| 2 | `python-qgis fetch_surrounding_buildings.py <ICAO>` | Downloads OSM building footprints for the crop (cached; skipped if already downloaded). |
| 3 | `python-qgis prepare_scene.py <ICAO> [--surrounding]` | Drapes FAA runways and nominal paint onto the terrain and builds building solids: OSM aeroway buildings plus other OSM buildings inside the aerodrome boundary. `--surrounding` also keeps everything outside the boundary (used for KSTL). |
| 4 | `python-qgis prepare_taxiways.py <ICAO>` | Drapes the OSM taxiway drafts, aprons, centerlines and boundary onto the terrain. |
| 5 | `blender --background blender/<ICAO>/<ICAO>.blend --python build_airfield_blender.py -- <ICAO> [--preview DIR]` | Fills the empty template's collections (terrain, runways, taxiways, markings, buildings, daylight). Backs up to `blender/<ICAO>/backups/` first and refuses to run if the scene already has terrain. |

### Detail pass (building heights, textures, roofs, land cover)
These update an existing `blender/<ICAO>/<ICAO>.blend` in place, so hand edits survive. Each one backs up to `blender/<ICAO>/backups/` first. Aerial imagery is **reference and classification input only**: it is never draped on the terrain.

| Step | Command | Does |
|---|---|---|
| 6 | `python-qgis fetch_naip.py <ICAO>` | Downloads USDA NAIP 2022 imagery (public domain) for the 10 km crop. The RGB mosaic goes to `St_Louis_Imagery/Data/Imagery/` and the near-infrared band to `_working/landcover/` (not in git). Each source tile is verified before mosaicking. |
| 7 | `python-qgis fetch_osm_landcover.py <ICAO>` | Downloads OSM water, land use, parks, parking, roads and rail for the crop. |
| 8 | `python-qgis classify_landcover.py <ICAO>` | Classifies the crop at 2 m into water, trees, grass, field, soil, asphalt, concrete and gravel, from NAIP plus OSM overrides. Vegetation is measured as near-infrared ÷ visible brightness, tuned against OSM-mapped woods, parks, roads and roofs (NDVI misread a third of the woods). It also writes `<ICAO>_landcover_ground_2m.tif`: the same map with roads, parking, rail, airfield pavement and buildings filled from their surroundings, for step 14. Writes `_working/landcover/<ICAO>_Landcover.gpkg` and a coloured raster for QGIS review. Shadows and dark roofs also read as water, so colour-only water is kept only as solid open water of 2 ha or more, or where OSM maps water. In built-up surroundings (over 10% buildings or roads within about 200 m, or OSM urban land use), colour-only "soil" becomes grass where it's green and pavement otherwise. That stops parking lots full of cars and dry lawns from showing as dirt. Patches under 400 m² merge into their neighbours, and edges are simplified to 4 m. Checked against NAIP for all three airfields. |
| 9 | Download the lidar tiles in `_working/lidar/tiles.json` into `_working/lidar/` | USGS 2017 St. Louis lidar, about 1.4 GB, kept out of git. |
| 10 | `python-qgis measure_building_heights.py <ICAO>` | Measures each OSM building from last-return lidar: the 90th-percentile roof minus the surrounding ground (towers use the top). Writes `_working/lidar/<ICAO>_building_heights.csv`. `prepare_scene.py` also reads this file. |
| 11 | `blender ... --python apply_building_heights_blender.py -- <ICAO>` | Moves roofs to the measured heights. OSM-tagged heights are kept. |
| 12 | `blender ... --python apply_building_textures_blender.py -- <ICAO>` | Picks a CC0 wall/roof material pair per building (glass, hangar steel, warehouse, office, brick, commercial, parking, house) and sets UVs in metres. |
| 13 | `blender ... --python apply_building_models_blender.py -- <ICAO>` | Rebuilds each building as a simple model from its OSM footprint, using the style chosen in step 12. **Houses** (roughly rectangular) get a gable or hip roof, with windows painted on every wall by the wall material (two rows if two storeys) instead of modelled. Following Boeing's guidance that details you can't tell apart from the air shouldn't be geometry, only **airport** buildings get overhangs, front doors, chimneys, parapets, rooftop units and dock doors. Everything off the airport stays low-poly: about 20 triangles per house, and other buildings are their extruded footprint. Their walls are lap siding, red brick or stucco, with asphalt-shingle roofs. On the airport, **commercial, office and brick** buildings get a parapet and rooftop HVAC units. **Warehouses** also get loading-dock doors, and **hangars** an 8° gable and a large door. Terminals, towers and parking structures stay as they are. All models share a small `Kit - …` material set, and colours vary per building. Re-run it after step 11; step 12 now leaves modelled buildings alone. |
| 14 | `python-qgis prepare_ground.py <ICAO>` | Needs step 8. It writes two outputs to `_working/terrain/<ICAO>/ground/` (not in git), in about 20 s. **Blend weights:** two RGBA PNGs with one soft weight per land-cover class, blurred 2 m. House-scale pavement (driveways, unmapped roofs, road shadows) is folded into its surroundings first. **Roads:** OSM roads at typical widths and rail ballast become ribbons along their centre lines, with a vertex pair every 20 m at terrain height, lifted 0.2 m. Driveways and parking aisles are left out, since they can't be seen from the air. Parking areas are cut to the terrain triangles. Airfield pavement is left out, and the output is 2.5 km tiles. |
| 15 | `blender ... --python apply_ground_textures_blender.py -- <ICAO>` | Puts one material, `Ground - blended land cover`, on the 20 m terrain. It blends the eight class textures by the weights, which are packed into the .blend: Grass004, Ground037, Ground072, Asphalt033, Concrete034 and Gravel043, plus procedural tree crowns and water. Natural classes are looked up through a ~4 m noise warp, so woods and fields meet along irregular edges. Paved classes stay straight. Everything is matte (roughness about 0.9, low specular) with a muted palette. Roads, parking and rail are crisp meshes in `01_TERRAIN / Roads, parking and rail`. Re-run steps 14–15 whenever the land cover or OSM roads change. |
| 16 | `blender ... --python merge_buildings_blender.py -- <ICAO>` | Run last. For fast viewing, it joins a copy of each building collection (airport buildings and each OSM neighbourhood tile) into one object in `08_MERGED_BUILDINGS`, keeping the same materials and per-building colours. That's 4,427 KSTL buildings in 93 objects. It then excludes `05_AIRPORT_BUILDINGS` and `06_RESIDENTIAL_BUILDINGS` from the view layer: the originals stay in the file for steps 11–13, but aren't drawn or rendered. Re-run it after any of those steps. To hand-edit a building, tick 05/06 back on in the Outliner, edit, then re-run it. |

Textures are ambientCG CC0 sets in `blender/textures/ambientcg/`. They're free for any use and need no attribution.

`airfield.py` and `terrain_mesh.py` are shared helpers for these scripts. Pass `--work <folder>` to any step for a test build that leaves `_working/terrain/<ICAO>/` alone. Running steps 1–5 for KSTL into a test folder reproduces the current KSTL outputs: identical DEM and mesh, and the same runway, marking, building, taxiway and apron counts.

Current scenes: All three scenes include their surrounding OSM buildings: KSTL 4,298, KSUS 541 and 1H0 3,442 (the last two added 2026-10-22). To add surroundings to a scene that's already built without rebuilding it, run `prepare_scene.py <ICAO> --surrounding`, then `blender ... --python add_buildings_blender.py -- <ICAO>`, then steps 12 and 13. Hand edits in the .blend are kept. OSM maps few houses on the bluffs south of KSUS, so those neighbourhoods stay sparse. Building heights are placeholders by type: hangars 12 m, terminals 15 m, towers 25 m. 1H0's T-hangars are shorter than 12 m in reality.

Basemaps in the project come from the design doc's map-services list: ArcGIS World Imagery, Google Satellite/Hybrid/Terrain, NatGeo, OSM, Boundaries, and Mapzen Terrarium. Terrarium tiles hold encoded elevation for DEM work and aren't meant for viewing.

## Open issues for the team / Boeing
1. **1H0 runway 16/34 is limited to 12,500 lb max gross weight** (NASR remark; heavier aircraft need prior permission from the airport manager). An F‑15 weighs 5–6× that. The team chose 1H0 over KSET because of the 4,000 ft length rule. **Resolved:** Boeing confirmed 1H0 stays in scope despite the limit.
2. KSUS: closed to aircraft over 100,000 lb, and military aircraft need 24-hour prior permission. An F‑15 is under 100,000 lb, so it's fine.
3. Medium-fidelity lighting: Boeing's medium definition doesn't say whether taxiway or approach lighting is included. All lighting layers are generated wherever FAA data shows the system.
4. 1H0 has no FAA airport diagram, only RNAV approach plates. Use imagery for its taxiway and apron layout.
5. Sources: data comes from `adip.faa.gov` (public API), the FAA ACs/Orders cited in the `faa_ref` fields, and OpenStreetMap (© OpenStreetMap contributors, ODbL) for features marked `method = OSM*`. OurAirports lists KSTL 12R/30L as 200 ft wide, while the FAA survey says 150 ft. The runway is marked at 150 ft with lights on the old 200 ft line (see above).
6. KSTL shoulders: imagery shows 25 ft paved shoulders on 12R/30L (and shoulders on the other runways). `Runway_Shoulders` is still empty, so digitize the shoulders from imagery.
