# Senior-Capstone-Boeing-Project

Blender scenes (`.blend`), elevation rasters (`.tif`, `.tiff`), and terrain
arrays (`.npz`) use [Git LFS](https://git-lfs.com/). Install Git LFS before
cloning or working with these assets. Blender recovery files stay local.

For an existing checkout, run:

```sh
git lfs install
git lfs pull
```

Commit and push normally; the Git LFS pre-push hook uploads the assets.
The full USGS elevation tile is included through LFS, along with the cropped
KSTL DEM. Files on disk remain ordinary Blender and GIS files.
