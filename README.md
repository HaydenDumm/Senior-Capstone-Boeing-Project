# Airfield GIS Pipeline

**Transforming real-world geospatial data into 3D environments for flight simulation.**

University of Missouri Senior Capstone · Sponsored by Boeing

![St. Louis Lambert International terminal and surrounding airfield rendered in Blender](showcase/lambert.webp)

*St. Louis Lambert International — offline Blender visualization.*

https://github.com/user-attachments/assets/b26a0358-5252-421c-a1d4-ccfd25681ea6

## Overview

Airfield GIS Pipeline is a geospatial engineering and 3D environment reconstruction project developed to support flight simulation across three St. Louis-area airfields.

The project combines real-world aviation surveys, geographic datasets, terrain elevation, computational geometry, and 3D modeling to produce structured spatial data and detailed airfield environments.

Deliverables include geospatial datasets, QGIS projects, Blender environments, and a dedicated export mapped to Boeing’s data schema.

### Project at a Glance


| Metric | Scope |
| --- | --- |
| Airfields | 3 |
| Geographic coverage | 15-nautical-mile study radius per airfield |
| GIS records | 8,211 |
| Records containing geometry | 8,162 |
| Core GIS layers | 15 |
| Technology stack | Python, QGIS, GeoPackage, Blender |

| Airfield | Identifier |
| --- | --- |
| St. Louis Lambert International | KSTL |
| Spirit of St. Louis | KSUS |
| Creve Coeur | 1H0 |

## System Architecture

![Architecture diagram showing geospatial data sources, Python processing, QGIS, GeoPackage datasets, Blender scene generation and Boeing export](showcase/architecture.svg)

The pipeline integrates multiple geographic and aviation data sources into standardized spatial datasets that support both 3D environment generation and sponsor-specific data delivery.

Vector datasets are stored in WGS 84, with UTM Zone 15N used for metric spatial operations. Core features retain source, date, methodology, verification status, and notes to support data provenance and validation.

The [scene preparation workflow](gis/Team_Boeing_STL/_build/scene/prepare_team_surfaces.py) prepares pavement geometry, terrain alignment, and surface markings for Blender. A separate [Boeing export workflow](gis/Team_Boeing_STL/_build/gis_layers/export_boeing_ig.py) maps GIS attributes and files to the sponsor’s required data structure.

## From GIS to 3D

![Comparison between processed GIS layers and the corresponding Blender environment](showcase/gis-to-3d.webp)

*Processed geographic layers alongside their corresponding 3D visualization at St. Louis Lambert International.*

Structured geospatial features provide the foundation for reconstructing airfield surfaces, pavement markings, infrastructure, and lighting within the 3D environments.

The comparison illustrates how spatial data translates into visual geometry and materials. Minor differences remain between the original GIS polygons and the rendered terrain meshes.

## Engineering Highlights

### Geospatial Data Processing

- Integration of aviation surveys, OpenStreetMap data, aerial imagery, and terrain elevation datasets.
- Standardized spatial schemas and coordinate reference systems.
- Feature-level source attribution and verification metadata.
- Organization of airfield data into reusable GeoPackage layers.

### Computational Geometry

- Generation of pavement geometry from surveyed boundaries and centerlines.
- Polygon buffering, smoothing, and spatial transformations.
- Correction of overlapping geometry and unintended gaps.
- Preservation of meaningful terrain and pavement boundaries.
- Generation and refinement of runway and taxiway markings.

### 3D Environment Reconstruction

- Terrain reconstruction using geographic elevation data.
- Conversion of processed spatial features into 3D geometry.
- Detailed airport buildings and infrastructure.
- Regional environment and vegetation modeling.
- Daytime and nighttime airfield lighting.

### Data Validation

The project incorporates spatial validation and source comparison to evaluate the generated datasets.

Documented validation results include:

- Runway lengths matching FAA NASR values within 1 ft.
- No overlaps or slivers flagged during the November 8, 2026 coverage check, subject to its configured thresholds.
- Imagery-based verification of selected pavement boundaries, markings, and lighting features.

Some nominal runway markings differed from imagery by approximately 3–10 ft. Later surface revisions also postdate the documented coverage check.

Further implementation details, validation methodology, and known limitations are available in the [GIS documentation](gis/Team_Boeing_STL/README.md).

## Geospatial Dataset

The core GIS dataset consists of five feature layers per airfield, covering pavement surfaces, marking lines, marking areas, lighting, and reference points.

| Feature category | Lambert | Spirit | Creve Coeur | Total |
| --- | ---: | ---: | ---: | ---: |
| Surfaces | 362 | 72 | 11 | 445 |
| Marking lines and areas | 966 | 408 | 106 | 1,480 |
| Lights and reference points | 4,645 | 1,558 | 83 | 6,286 |
| **Total records** | **5,973** | **2,038** | **200** | **8,211** |

Of these records, **8,162 contain geometry**. The remaining 49 records were excluded from the spatial conversion, as documented in the [conversion notes](gis/Team_Boeing_STL/Boeing_Conversion/README.md).

Counts are derived from the [core delivered datasets](gis/Team_Boeing_STL/St_Louis/Data/Culture/Airfields_Boeing/) at the [original project handoff](https://github.com/Zkbeyer/airfield-gis-pipeline/commit/15c0b515d7f7be9e78ef1e59a71c6aa91af7e4d5) and exclude specialty layers.

## Environment Showcase

The reconstructed environments capture the distinct infrastructure, terrain, and geographic characteristics of three St. Louis-area airfields.

### Spirit of St. Louis & Creve Coeur

| Spirit of St. Louis · KSUS | Creve Coeur · 1H0 |
| --- | --- |
| ![Spirit of St. Louis Airport and surrounding terrain](showcase/spirit.webp) | ![Creve Coeur Airport hangars and apron](showcase/creve-coeur.webp) |
| Parallel runways and the Missouri River floodplain | General aviation infrastructure and hangar environments |

### Day & Night Visualization

![Daytime and nighttime visualization of Lambert runway 06](showcase/runway-06.webp)

*Matching daytime and nighttime views demonstrating airfield surfaces, markings, and lighting.*

The visualizations in this README were produced using offline Blender presentation copies after the project handoff. Camera animation, atmospheric lighting, material adjustments, and selective vegetation cleanup were introduced for presentation purposes. The original delivered environments remain unchanged.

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

Alternatively, clone an individual fork of the project.

For an existing clone, run `git lfs pull` from the repository root. Keep the relative directory structure intact.

### Explore the GIS Project

Open [Team_Boeing_STL.qgz](gis/Team_Boeing_STL/Team_Boeing_STL.qgz) in QGIS.

Current vector datasets are located under:

```text
St_Louis/Data/Culture/Airfields_Boeing/<ICAO>/Vectors
```

The older `Team_Boeing_STL_repository.qgz` project uses the `St_Louis/Airports` directory.

### Explore the 3D Environments

Open the corresponding airport scene in the [Blender directory](blender/).

Some original asset libraries reference machine-specific texture paths and may require relinking.

### Terrain Reconstruction

To rebuild terrain, download the external [USGS elevation dataset](https://prd-tnm.s3.amazonaws.com/StagedProducts/Elevation/13/TIFF/historical/n39w091/USGS_13_n39w091_20120601.tif) and place it at:

```text
gis/Team_Boeing_STL/St_Louis/Elevation/USGS_13_n39w091_20120601.tif
```

Reconstruction involves individual processing steps and manual validation.

## Project Resources

| Resource | Description |
| --- | --- |
| [GIS documentation](gis/Team_Boeing_STL/README.md) | Data sources, spatial processing, validation, and implementation details |
| [Boeing conversion documentation](gis/Team_Boeing_STL/Boeing_Conversion/README.md) | Sponsor-specific data conversion |
| [Blender environments](blender/) | Airport scenes, detailed assets, and materials |
| [Modeling references](references/) | Reference materials used during development |
| [Cinematic flythrough — MP4](showcase/airfields.mp4) | Downloadable offline Blender demonstration |

## Project Team

Developed collaboratively by the University of Missouri senior capstone team, with sponsorship from The Boeing Company.

### Contributors

| Team Member | GitHub |
| --- | --- |
| Zack Beyer | [@Zkbeyer](https://github.com/Zkbeyer) |
| Hayden Dumm | [@HaydenDumm](https://github.com/HaydenDumm) |
| Braeden Penrod | [@oRackzyy](https://github.com/oRackzyy) |
| Kyle Blank | [@kcbhgh](https://github.com/kcbhgh) |
| Luke Snyder | [@SnyderL2002](https://github.com/SnyderL2002) |

## Acknowledgments

Special thanks to The Boeing Company for sponsoring the project and providing industry guidance, technical requirements, and simulation context throughout development.

This project was completed as part of the University of Missouri's Senior Capstone program.

## Licensing

Copyright © 2026 The Boeing Company. All rights reserved.

The [license](LICENSE) documents project ownership, distribution restrictions, and applicable third-party data terms, including [© OpenStreetMap contributors](https://www.openstreetmap.org/copyright).
