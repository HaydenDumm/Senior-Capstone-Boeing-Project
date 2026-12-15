# Airfield GIS Pipeline

**Transforming real-world geospatial data into 3D environments for flight simulation.**

University of Missouri Senior Capstone · Sponsored by Boeing

![St. Louis Lambert International terminal and surrounding airfield rendered in Blender](showcase/lambert.webp)

*St. Louis Lambert International — offline Blender visualization.*

https://github.com/user-attachments/assets/b26a0358-5252-421c-a1d4-ccfd25681ea6

## Overview

Airfield GIS Pipeline reconstructs three St. Louis-area airfields and their surrounding regions for flight simulation. The team combined FAA surveys, OpenStreetMap, aerial imagery, elevation and lidar data, and canopy-height maps. From these we built airfield GIS datasets, terrain, custom airport buildings, airfield lighting, regional vegetation and complete Blender environments.

Deliverables include GeoPackage datasets, a QGIS project, Blender scenes for each airfield, exported building models, and a dedicated export mapped to Boeing's image-generator data schema.

## Simulation Videos

https://drive.google.com/drive/folders/17DXAJneNzd4_r3IkcplHP98X8RZnjh4E?usp=drive_link

### Project at a Glance

| Metric | Scope |
| --- | --- |
| Airfields | 3 |
| Regional coverage | 15-nautical-mile study radius per airfield; **3,894 km² (1,503 mi²)** of unique area |
| Airfield GIS records | **8,211** across 15 core layers (8,162 with geometry) |
| Regional data collected | **154,266** unique building footprints · **17,864 km** of roads · **2,890** obstructions |
| Custom building models | **46** placed airport-specific models, defined in 33 asset files |
| Airfield lighting | **7,045** light fixtures in the night scenes, covering 9 lighting system types |
| Terrain | Lidar-corrected 10 km core plus a ~2,300 km² outer ring per airfield |
| Vegetation | Millions of trees placed from canopy-height data, drawn with 5 native Missouri species |
| Technology stack | Python, QGIS / PyQGIS, GeoPackage, PDAL, Blender (bpy, Geometry Nodes) |

| Airfield | Identifier |
| --- | --- |
| St. Louis Lambert International | KSTL |
| Spirit of St. Louis | KSUS |
| Creve Coeur | 1H0 |

## System Architecture

![Architecture diagram showing geospatial data sources, Python processing, QGIS, GeoPackage datasets, Blender scene generation and Boeing export](showcase/architecture.svg)

Aviation surveys, regional geographic data, elevation and imagery are processed in Python and QGIS into standardized datasets. These datasets feed two outputs: the 3D environments and a sponsor-specific data export.

Vector datasets are stored in WGS 84, with UTM Zone 15N used for metric operations. Each Blender scene records its UTM origin and NAVD88 vertical datum, so the 3D geometry stays aligned with the source data. Core features carry source, date, method, verification status and notes for provenance.

## What the Team Built

### Airfield GIS and Computational Geometry

- Runways, runway ends, thresholds and navaids from FAA-surveyed data (ADIP / NASR).
- Taxiways, aprons and shoulders built from OpenStreetMap centerlines buffered to imagery-measured widths. The surfaces do not overlap, and grass islands are kept as holes.
- Runway and taxiway markings generated to FAA standards from the surveyed thresholds.
- Validation:
  - Runway lengths match FAA NASR values within 1 ft.
  - A November 8, 2026 coverage check flagged no overlaps or slivers. Later surface revisions postdate that check.
  - Imagery checks showed some nominal markings 3–10 ft from their painted positions.

The [surface preparation workflow](gis/Team_Boeing_STL/_build/scene/prepare_team_surfaces.py) drapes the pavement onto the terrain and places paint above it. Details are in the [GIS documentation](gis/Team_Boeing_STL/README.md).

### Regional Data Acquisition

Each airfield has a 15 NM study area of about 2,424 km². The three circles overlap, so the team's combined unique coverage is **3,894 km²**.

| Regional dataset (15 NM) | Lambert | Spirit | Creve Coeur | Unique total |
| --- | ---: | ---: | ---: | ---: |
| Building footprints | 134,580 | 74,674 | 108,173 | 154,266 |
| Road features | 59,810 | 44,692 | 58,956 | 73,531 |
| Road length (km) | 13,814 | 10,470 | 13,184 | 17,864 |
| Obstructions | 2,769 | 1,592 | 2,366 | 2,890 |
| Vegetation polygons | 16,652 | 4,472 | 12,522 | 18,008 |

The per-airfield columns overlap and are not additive. The unique totals de-duplicate features by source ID. The study areas also include clipped elevation, land-cover and tree-canopy rasters.

### Terrain Reconstruction

- A USGS 1/3 arc-second (~10 m) DEM is reprojected to a 10 m UTM grid around each airfield.
- 2017 USGS 1 m lidar ground is blended in near each airfield. Without it, the DEM was up to 16 m off the FAA-surveyed runway-end elevations at Lambert.
- **Two-tier terrain:**
  - A 10 × 10 km core mesh at 20 m spacing (250,000 vertices).
  - An outer ring of about 2,326 km² out to the 15 NM boundary (about 456,000 triangles), with spacing that coarsens from 50 m to 200 m with distance.
- Ground materials come from a land-cover classification of 1 m USDA NAIP imagery and OpenStreetMap at 2 m. The outer ring uses ESA WorldCover.

### Custom Airport Buildings

The team modeled **46 airport-specific buildings**, defined in 33 Blender asset files, using reference photography and lidar-derived roof heights:

- **Lambert (31):** Terminal 1 and Terminal 2, Concourses A–E, the control tower and tower base, parking garages, the MetroLink station, the fire station, the Boeing building, and multiple hangar types.
- **Creve Coeur (14):** the terminal and hangar rows.
- **Spirit of St. Louis (1):** the control tower.

Building footprints come from OpenStreetMap, and roof heights come from lidar. Boeing's feedback favored low-polygon models, so detailed geometry such as windows, joints and trim was baked into 1024 px texture atlases on simplified shells. Each model is also exported as `.glb`, with a placement file listing its location, elevation and heading. Thousands of additional surrounding buildings near each airfield were generated from OpenStreetMap footprints.

### Airfield Lighting

| Lighting | Lambert | Spirit | Creve Coeur | Total |
| --- | ---: | ---: | ---: | ---: |
| Light fixtures in the night scenes | 5,357 | 1,616 | 72 | **7,045** |

- **Systems represented:**
  - runway edge, threshold and end
  - runway centerline
  - touchdown zone
  - approach lighting (including MALSR and sequenced flashers)
  - PAPI
  - VASI
  - REIL
  - taxiway edge
- **Positions:** laid out to FAA Advisory Circular standards from surveyed thresholds, or taken from mapped fixtures and checked against imagery.
- **Placement:** automated from GIS lighting layers using a shared library of 8 low-poly fixture types.
- **Optics:** 233 behavior definitions show color by viewing direction, such as bidirectional edge lights and PAPI units.
- **Night scenes:** a dark sky, moonlight and emissive fixtures.

Light positions are nominal where the source data says so. The lighting is a visual representation and has not been certified to FAA standards.

### Vegetation and Regional Environments

- Tree positions and heights come from measured canopy-height data and lidar. No trees are invented: each scene contains between **2.5 and 4.1 million trees** across its 15 NM region.
- Five native Missouri species (sycamore, white oak, sugar maple, eastern red cedar and flowering dogwood), each with a near and a far level of detail. Species are chosen from land cover, distance to water and tree height.
- Trees are drawn with Geometry Nodes instancing. Low-poly regional buildings fill the outer ring.

### Scene Assembly

Each airfield scene combines terrain, pavement, markings, buildings, lighting, the regional ring and vegetation. The building, region, vegetation and lighting assets are linked from separate files, so scenes stay modular. The pipeline mixes automated steps (terrain, land cover, lighting placement, vegetation, the Boeing export) with hand modeling, imagery-based verification and manual scene fixes. Daytime and nighttime variants are included.

### Boeing Data Export

A [dedicated export](gis/Team_Boeing_STL/_build/gis_layers/export_boeing_ig.py) maps the team's layers to the file layout, names and attribute values of Boeing's demo airfield. It produces Shapefiles for surfaces, markings, taxiway edge lights and cultural model placements, plus DAFIF-style runway records. Features with no matching Boeing type are kept separately rather than discarded. Open items, such as runway lighting codes, are listed in the [conversion documentation](gis/Team_Boeing_STL/Boeing_Conversion/README.md).

## From GIS to 3D

![Comparison between processed GIS layers and the corresponding Blender environment](showcase/gis-to-3d.webp)

*Processed geographic layers alongside their corresponding 3D visualization at St. Louis Lambert International.*

Minor differences remain between the original GIS polygons and the rendered terrain meshes.

## Airfield GIS Dataset

The core GIS dataset has five feature layers per airfield: pavement surfaces, marking lines, marking areas, lighting and reference points.

| Feature category | Lambert | Spirit | Creve Coeur | Total |
| --- | ---: | ---: | ---: | ---: |
| Surfaces | 362 | 72 | 11 | 445 |
| Marking lines and areas | 966 | 408 | 106 | 1,480 |
| Lights and reference points | 4,645 | 1,558 | 83 | 6,286 |
| **Total records** | **5,973** | **2,038** | **200** | **8,211** |

Of these records, **8,162 contain geometry**. The other 49 were excluded from the spatial conversion, as documented in the [conversion notes](gis/Team_Boeing_STL/Boeing_Conversion/README.md). Counts come from the [core delivered datasets](gis/Team_Boeing_STL/St_Louis/Data/Culture/Airfields_Boeing/) at the [original project handoff](https://github.com/Zkbeyer/airfield-gis-pipeline/commit/15c0b515d7f7be9e78ef1e59a71c6aa91af7e4d5) and exclude specialty layers.

## Environment Showcase

### Spirit of St. Louis & Creve Coeur

| Spirit of St. Louis · KSUS | Creve Coeur · 1H0 |
| --- | --- |
| ![Spirit of St. Louis Airport and surrounding terrain](showcase/spirit.webp) | ![Creve Coeur Airport hangars and apron](showcase/creve-coeur.webp) |
| Parallel runways and the Missouri River floodplain | General aviation infrastructure and hangar environments |

### Day & Night Visualization

![Daytime and nighttime visualization of Lambert runway 06](showcase/runway-06.webp)

*Matching daytime and nighttime views showing airfield surfaces, markings and lighting.*

The visualizations in this README were produced from offline Blender presentation copies after the project handoff. Camera animation, atmospheric lighting, material adjustments and selective vegetation cleanup were added for presentation only. The original delivered environments are unchanged, and no real-time simulator footage is shown.

## Getting Started

### Requirements

| Software | Purpose |
| --- | --- |
| Git LFS | Download large project assets |
| QGIS 4.2 | Explore and process geographic datasets |
| Blender 5.2 | Explore the reconstructed 3D environments |

### Clone the Repository

With repository access and [Git LFS](https://git-lfs.com/) installed, clone the [original project repository](https://github.com/HaydenDumm/Senior-Capstone-Boeing-Project):

```sh
git lfs install
git clone https://github.com/HaydenDumm/Senior-Capstone-Boeing-Project.git
cd Senior-Capstone-Boeing-Project
git lfs pull
```

You can also clone an individual fork of the project.

For an existing clone, run `git lfs pull` from the repository root. Keep the relative directory structure intact.

### Explore the GIS Project

Open [Team_Boeing_STL.qgz](gis/Team_Boeing_STL/Team_Boeing_STL.qgz) in QGIS.

Current vector datasets are under:

```text
St_Louis/Data/Culture/Airfields_Boeing/<ICAO>/Vectors
```

The older `Team_Boeing_STL_repository.qgz` project uses the `St_Louis/Airports` directory.

### Explore the 3D Environments

Open the airport scene in the [Blender directory](blender/):

| Scene | Contents |
| --- | --- |
| `<ICAO>.blend` | Daytime airfield environment |
| `<ICAO>_lighting_night.blend` | Nighttime lighting |
| `<ICAO>_region.blend` / `<ICAO>_vegetation.blend` | 15 NM terrain ring, regional buildings and trees (linked into the main scene) |

Shared assets are in `blender/assets/` (airport buildings, the lighting fixture library and native trees). Some asset libraries reference machine-specific texture paths and may need relinking.

### Terrain Reconstruction

To rebuild the terrain, download the external [USGS elevation dataset](https://prd-tnm.s3.amazonaws.com/StagedProducts/Elevation/13/TIFF/historical/n39w091/USGS_13_n39w091_20120601.tif) and place it at:

```text
gis/Team_Boeing_STL/St_Louis/Elevation/USGS_13_n39w091_20120601.tif
```

Reconstruction involves several processing steps and manual validation.

## Data Sources

FAA ADIP / NASR and FAA Advisory Circulars · OpenStreetMap · USDA NAIP 2022 imagery · USGS 1/3 arc-second DEM and 2017 3DEP lidar · USGS NLCD 2021 · ESA WorldCover 2021 · Meta & WRI canopy height 2024 · ambientCG and Poly Haven CC0 textures · Boeing-provided reference resources.

## Project Resources

| Resource | Description |
| --- | --- |
| [GIS documentation](gis/Team_Boeing_STL/README.md) | Data sources, spatial processing, validation and implementation details |
| [Boeing conversion documentation](gis/Team_Boeing_STL/Boeing_Conversion/README.md) | Sponsor-specific data conversion |
| [Blender environments](blender/) | Airport scenes, detailed assets and materials |
| [Modeling references](references/) | Reference photography used for the building models |
| [Cinematic flythrough — MP4](showcase/airfields.mp4) | Downloadable offline Blender demonstration |

## Project Team

Developed collaboratively by the University of Missouri senior capstone team, with sponsorship from The Boeing Company. The team's work spanned airfield GIS, regional data acquisition, terrain reconstruction, 3D building modeling, airfield lighting, vegetation and scene assembly, and sponsor data integration.

### Contributors

| Team Member | GitHub |
| --- | --- |
| Zack Beyer | [@Zkbeyer](https://github.com/Zkbeyer) |
| Hayden Dumm | [@HaydenDumm](https://github.com/HaydenDumm) |
| Braeden Penrod | [@oRackzyy](https://github.com/oRackzyy) |
| Kyle Blank | [@kcbhgh](https://github.com/kcbhgh) |
| Luke Snyder | [@SnyderL2002](https://github.com/SnyderL2002) |

## Acknowledgments

Special thanks to The Boeing Company for sponsoring the project and for providing industry guidance, technical requirements and simulation context throughout development.

This project was completed as part of the University of Missouri's Senior Capstone program.

## Licensing

Copyright © 2026 The Boeing Company. All rights reserved.

The [license](LICENSE) documents project ownership, distribution restrictions and applicable third-party data terms, including [© OpenStreetMap contributors](https://www.openstreetmap.org/copyright).
