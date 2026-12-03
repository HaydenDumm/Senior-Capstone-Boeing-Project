"""Our own window decal for the OSM buildings on Andrew's tiler system (apply_tiler_materials_blender.py).

Run: python make_building_decals.py blender/textures/decals
house_window.png: a double-hung window as the walls' Openings map places it (1.0 m wide, 1.3 m tall): white frame and
centre rail, dark glass lighter toward the top with one soft reflection streak. Opaque over the whole image: the
material stamps it once per bay (clip extension) and lets the wall show between stamps. 256 x 336 px.
"""
import sys
from pathlib import Path

import matplotlib.image as mpimg
import numpy as np

out = Path(sys.argv[1])
out.mkdir(parents=True, exist_ok=True)
H, W = 336, 256
yy, xx = np.mgrid[0:H, 0:W] + 0.5
img = np.ones((H, W, 4))
img[..., :3] = (0.90, 0.90, 0.88)                                  # frame
t = yy/H
glass = np.stack([0.06+0.10*(1-t), 0.08+0.11*(1-t), 0.11+0.13*(1-t)], axis=-1)
inner = (xx > 22) & (xx < W-22) & (yy > 22) & (yy < H-22)
rail = np.abs(yy-H*0.52) < 9                                       # the sashes meet here
img[inner & ~rail, :3] = glass[inner & ~rail]
streak = inner & ~rail & (np.abs(xx-0.75*yy-20) < 18)
img[streak, :3] = np.minimum(img[streak, :3]+0.10, 1)
img[H-14:, :, :3] = (0.80, 0.80, 0.78)                             # sill
mpimg.imsave(out/"house_window.png", np.clip(img, 0, 1))
print("house_window.png", W, "x", H)
