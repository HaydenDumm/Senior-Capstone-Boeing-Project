# St. Louis Gaming Area – Boeing Capstone

GIS data and 3D airport scenes for flight simulation around three St. Louis airports: **Lambert (KSTL)**, **Spirit of St. Louis (KSUS)** and **Creve Coeur (1H0)**.

## What's here

- **`gis/Team_Boeing_STL/`**: the map data (runways, taxiways, lighting, navaids, gaming areas, elevation) and the QGIS project. Start with its [README](gis/Team_Boeing_STL/README.md).
- **`blender/`**: the 3D scenes, one per airport, plus the detailed building models and textures.
- **`references/`**: reference images the team used for modelling.

## Getting the files

Large files (3D scenes, elevation and imagery) are stored with **Git LFS**, so install it before cloning:

```sh
git lfs install
git clone <this repository>
```

If you already have a copy, run `git lfs pull` to download the large files.

The full USGS elevation tile is too large to keep in the repository. If you need to rebuild the terrain, download it and save it as `gis/Team_Boeing_STL/St_Louis/Data/Culture/Airfields_Boeing/KSTL/Elevation/USGS_13_n39w091_20120601.tif`:
https://prd-tnm.s3.amazonaws.com/StagedProducts/Elevation/13/TIFF/historical/n39w091/USGS_13_n39w091_20120601.tif

## Software

- **QGIS 4.2** for the map data
- **Blender 5.2** for the 3D scenes

Property of The Boeing Company; see [LICENSE](LICENSE).
