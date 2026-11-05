# St. Louis Gaming Area – Team Boeing

GIS data and 3D scenes for three St. Louis airports: **Lambert (KSTL)**, **Spirit of St. Louis (KSUS)** and **Creve Coeur (1H0)**.

## How to look at it

- **Map data:** open `Team_Boeing_STL.qgz` in QGIS. Everything is already loaded, grouped by airport.
- **3D scenes:** open `blender/KSTL/KSTL.blend` (or KSUS, 1H0) in Blender.

## What's where

- **`St_Louis/`**: the finished data for Boeing. Each airport's own layers (runways, taxiways, lighting, markings, navaids, detailed building models) are in `St_Louis/Airports/<airport>/`; elevation, aerial imagery and OpenStreetMap buildings, roads and water each have one folder for the whole area. See `St_Louis/README.md`.
- **`_build/`**: the scripts that create everything, grouped by job: `gis_layers`, `terrain`, `scene`, `buildings`, `hero_buildings` and `region` (the rest of the 15 NM gaming area and its trees).
- **`_working/`**: raw downloads and in-between files. Not part of the delivery.

## Where the data comes from

- **FAA:** runways, navaids and airport points, surveyed.
- **FAA design standards:** runway lights, markings and approach lights, laid out to the official rules.
- **OpenStreetMap:** taxiways, aprons and buildings, checked against aerial photos.
- **USGS:** ground elevation and lidar (for building heights).

