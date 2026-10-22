# St. Louis Gaming Area – Team Boeing

GIS data and 3D scenes for three St. Louis airports: **Lambert (KSTL)**, **Spirit of St. Louis (KSUS)** and **Creve Coeur (1H0)**.

## How to look at it

- **Map data:** open `Team_Boeing_STL.qgz` in QGIS. Everything is already loaded, grouped by airport.
- **3D scenes:** open `blender/KSTL/KSTL.blend` (or KSUS, 1H0) in Blender.

## What's where

- **`St_Louis/`**: the finished data for Boeing (runways, taxiways, lighting, navaids, the 15 NM gaming areas, elevation, and OpenStreetMap building footprints with heights).
- **`St_Louis_Imagery/`**: aerial photos of each airport.
- **`_build/`**: the scripts that create everything.
- **`_working/`**: raw downloads and in-between files. Not part of the delivery.

## Where the data comes from

- **FAA:** runways, navaids and airport points, surveyed.
- **FAA design standards:** runway lights, markings and approach lights, laid out to the official rules.
- **OpenStreetMap:** taxiways, aprons and buildings, checked against aerial photos.
- **USGS:** ground elevation and lidar (for building heights).

