# Airfield GIS Pipeline

**Transforming real-world geospatial data into 3D airfields for flight simulation**

University of Missouri senior capstone · Sponsored by Boeing

[![Lambert’s terminal arches and control tower overlooking the runway network, rendered offline in Blender](showcase/lambert.webp)]([showcase/airfields.mp4](https://github.com/user-attachments/assets/928df11c-cf9b-4aae-83f7-ff594111ddcd))

*St. Louis Lambert International, rendered offline in Blender after project handoff.* **[▶ Open the 30-second film (MP4)]([showcase/airfields.mp4](https://github.com/user-attachments/assets/928df11c-cf9b-4aae-83f7-ff594111ddcd))**

## Project at a glance

| Scope | Handoff |
| --- | --- |
| Airfields | St. Louis Lambert International (KSTL), Spirit of St. Louis (KSUS) and Creve Coeur (1H0) |
| Study radius | 15 nautical miles around each airfield |
| GIS data | **8,162 records with geometry** out of 8,211 total records across **15 core layers** |
| Stack | Python for spatial processing, QGIS and GeoPackage for map data, Blender for 3D environments |

## Zack Beyer’s engineering contribution

Zack integrated the updated QGIS project and supporting GIS data for all three airfields. His contribution brought the airport vector layers, taxiway width measurements, layer catalog and Python processing and validation tools into the team handoff. [View Zack’s integration commit](https://github.com/Zkbeyer/airfield-gis-pipeline/commit/a77f0f467bc5d0ab4566c192beb805c3790daf32).

## How the data moves

The capstone team delivered the QGIS project, airfield layers, Blender environments and a separate export mapped to Boeing’s data schema.

![FAA surveys, OpenStreetMap and imagery feed Python and QGIS. GeoPackages supply Blender and a separate Boeing export. Terrain, buildings and vegetation enter Blender separately.](showcase/architecture.svg)

The team stored vectors in WGS 84 and used UTM zone 15N for metric operations. Core features carry source, date, method, verification and notes fields. The [scene preparation script](gis/Team_Boeing_STL/_build/scene/prepare_team_surfaces.py) clips overlapping pavement, drapes it on terrain and places paint above it. The [Boeing export](gis/Team_Boeing_STL/_build/gis_layers/export_boeing_ig.py) instead maps GIS attributes and files to the sponsor’s layout.

## From GIS to 3D

![Lambert runway and taxiway layers beside the same grass island in Blender, with shoulders and paint visible](showcase/gis-to-3d.webp)

*Lambert, looking straight down. Follow the rounded taxiway turn at lower left. The map uses the delivered surface and marking layers. The render shows how those boundaries read as paint, asphalt, concrete and grass. Small differences remain between the polygons and the terrain mesh.*

### Keeping grass islands open

A centerline locates a taxiway but leaves its edges undefined. [Buffering by half the measured width](gis/Team_Boeing_STL/_build/build_clean_surfaces.py) gives a first outline. Rounding the junctions can close narrow grass medians, while filling every gap can erase them entirely.

The team compared ambiguous gaps with imagery and [cut grass areas back out of the pavement](gis/Team_Boeing_STL/_build/carve_grass.py). The [build notes](gis/Team_Boeing_STL/README.md) record **26 restored pieces at Spirit and 3 at Creve Coeur**. Lambert also required separate paved shoulders.

- **Do the polygons fit together?** The team’s November 8, 2026 [coverage check](gis/Team_Boeing_STL/_build/check_coverage.py) flagged no overlaps or slivers at any field. Its thresholds include 1 m² for overlaps. Later surface edits postdate that check.
- **Do the features match the source?** The team reported runway lengths within 1 ft of FAA NASR values. Imagery still showed some paint 3–10 ft along the runway from its nominal position.

### Handoff record counts

| Core GeoPackage records | Lambert | Spirit | Creve Coeur | Total |
| :--- | ---: | ---: | ---: | ---: |
| Surfaces | 362 | 72 | 11 | 445 |
| Marking lines and areas | 966 | 408 | 106 | 1,480 |
| Lights and reference points | 4,645 | 1,558 | 83 | 6,286 |
| **Records** | **5,973** | **2,038** | **200** | **8,211** |

These are direct row counts from [five core layers per field](gis/Team_Boeing_STL/St_Louis/Data/Culture/Airfields_Boeing/) at [the handoff commit](https://github.com/Zkbeyer/airfield-gis-pipeline/commit/15c0b515d7f7be9e78ef1e59a71c6aa91af7e4d5). Of those rows, **8,162 have geometry**. The [conversion notes](gis/Team_Boeing_STL/Boeing_Conversion/README.md) document the 49 rows excluded for missing geometry. The count excludes specialty layers and supersedes the earlier catalog totals for these five layers.

## Three airfields in Blender

The team’s airport scenes supplied the geometry for these post-handoff portfolio views. The presentation copies add camera paths, atmospheric lighting, material adjustments and selective vegetation cleanup. The offline night view pairs the team’s lights with its later pavement layers.

| Spirit of St. Louis · KSUS | Creve Coeur · 1H0 |
| --- | --- |
| ![Spirit’s parallel runways, river and surrounding terrain](showcase/spirit.webp) | ![Creve Coeur hangar rows between the apron and runway](showcase/creve-coeur.webp) |
| Parallel runways and the Missouri River floodplain | Hangar spacing and apron access |

![Matching daytime and nighttime Blender views down Lambert runway 06](showcase/runway-06.webp)

*Lambert runway 06 from the same camera. Daylight reveals the markings and shoulders. At night the runway and taxiway lights trace the pavement edges.*

## Open the project

With repository access and [Git LFS](https://git-lfs.com/) installed, clone the project and fetch the large assets.

```sh
git lfs install
git clone https://github.com/Zkbeyer/airfield-gis-pipeline.git
cd airfield-gis-pipeline
git lfs pull
```

For an existing clone, run `git lfs pull` at its root. Keep the relative directory structure intact.

- **QGIS 4.2** · Open [Team_Boeing_STL.qgz](gis/Team_Boeing_STL/Team_Boeing_STL.qgz). Current vectors live under `St_Louis/Data/Culture/Airfields_Boeing/<ICAO>/Vectors`. The older `Team_Boeing_STL_repository.qgz` uses `St_Louis/Airports`.
- **Blender 5.2** · Open the matching airport file under [blender/](blender/), such as `blender/KSTL/KSTL.blend`. Some original libraries reference machine-specific texture paths. [Modeling references](references/) and [GIS build instructions](gis/Team_Boeing_STL/README.md) accompany the scenes.
- **Terrain rebuild** · Download the external [USGS elevation tile](https://prd-tnm.s3.amazonaws.com/StagedProducts/Elevation/13/TIFF/historical/n39w091/USGS_13_n39w091_20120601.tif) to `gis/Team_Boeing_STL/St_Louis/Elevation/USGS_13_n39w091_20120601.tif`. Rebuilding involves individual processing steps and manual checks.

## Team and rights

University of Missouri Team Boeing · Original repository `HaydenDumm/Senior-Capstone-Boeing-Project` (Hayden Dumm) · [Zack Beyer’s portfolio fork](https://github.com/Zkbeyer/airfield-gis-pipeline)

Property of The Boeing Company. All rights reserved. The [license](LICENSE) requires written permission for copying, modification, distribution or use and lists third-party terms, including [© OpenStreetMap contributors](https://www.openstreetmap.org/copyright).
