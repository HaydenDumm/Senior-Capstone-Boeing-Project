# St. Louis Gaming Area – Data

Everything for the three airports: **Lambert (KSTL)**, **Spirit of St. Louis (KSUS)** and **Creve Coeur (1H0)**. Map layers are GeoPackages (`.gpkg`) in WGS 84; open them in QGIS, or open `../Team_Boeing_STL.qgz` to see them all styled.

## Folders

- **`Data/Culture/Airfields_Boeing/<airport>/`** (KSTL, KSUS, 1H0): each airport's current data.
  - **`Vectors/`**: the airport's own layers: runways, taxiways, aprons, shoulders, boundary, runway markings and numbers, taxiway lines, lighting, approach lights, PAPIs and navaids.
  - **`Models/`**: the detailed building models as `.glb` files (they open in Windows 3D Viewer or a web browser), plus `<airport>_models.csv` giving each model's location, elevation and heading.
- **`Airports/`**: an older copy of the airport layers, kept for reference; nothing reads it any more.
- **`Elevation/`**: ground elevation (metres) on a 10 m grid for each airport's 10 × 10 km area, from USGS.
- **`Imagery/`**: 1 m aerial photos (USDA NAIP 2022) of each airport's area.
- **`OSM/`**: OpenStreetMap data for each airport's area:
  - **`Buildings/`**: building footprints, with heights from lidar where measured
  - **`Roads/`**: roads, one file per class (major highways, arterials, minor highways, residential)
  - **`Waterbodies/`**: lakes, rivers and ponds
- **`Gaming_Area_15NM.gpkg`**: the 15 nautical-mile gaming area around each airport.

## Sources

- **FAA (surveyed):** runways and navaids.
- **FAA design standards:** lighting and markings, laid out to the official rules (positions are nominal).
- **OpenStreetMap:** taxiways, aprons and the `OSM/` layers, checked against aerial photos. © OpenStreetMap contributors, ODbL.
- **USGS:** elevation, and lidar for building heights.
- **USDA NAIP:** aerial imagery.

Every feature has `src`, `method` and `verified` fields saying where it came from.
