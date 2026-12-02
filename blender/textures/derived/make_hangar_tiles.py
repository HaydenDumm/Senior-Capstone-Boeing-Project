"""512 px repeating tiles for the low-poly flight-line hangars (lowpoly_standardize_blender.py, mode "tiled").

Run: python make_hangar_tiles.py   (from anywhere; writes next to this file)
Our own textures only (CC0 Poly Haven sources and our decals), coloured into the image so a plain exported material
(glTF) shows them:
  hangar_cladding_512.png  box-profile steel sheet (Poly Haven box_profile_metal_sheet, CC0), its red paint taken to
                           light grey cladding; one tile spans 6 m of wall and its full height, so the weathering
                           (darker toward the foot, faint streaks down) sits at the bottom of every wall
  hangar_roof_512.png      weathered white roof membrane (Poly Haven polystyrene, CC0) with seams every 1.5 m
  hangar_door_512.png      our hangar_door.png frame over blue-grey box-profile sheeting (one door bay, 2:1)
  hangar_glass_512.png     our curtain_wall.png over dark glass (a window band, one 3 m bay)
"""
from pathlib import Path

import numpy as np
from PIL import Image, ImageFilter

HERE = Path(__file__).resolve().parent
TEX = HERE.parent
S = 512
rng = np.random.default_rng(7)


def load(rel, size=(S, S)):
    return np.asarray(Image.open(TEX / rel).convert("RGBA").resize(size, Image.LANCZOS)).astype(np.float32)/255


def save(a, name):
    Image.fromarray((np.clip(a, 0, 1)*255).astype(np.uint8)).save(HERE / name, optimize=True)
    print(name, a.shape[1], "x", a.shape[0])


def regrey(rgb, lo, hi, tint):
    """The sheet's brightness (its paint colour dropped) remapped to lo..hi and tinted."""
    lum = rgb[..., :3] @ np.array([0.299, 0.587, 0.114])
    lum = (lum-np.percentile(lum, 2))/max(1e-6, np.percentile(lum, 98)-np.percentile(lum, 2))
    return np.clip(lo+(hi-lo)*lum, 0, 1)[..., None]*np.array(tint)[None, None, :]


sheet = load("polyhaven/box_profile_metal_sheet/box_profile_metal_sheet_diff_1k.jpg")
yy = np.linspace(0, 1, S)[:, None]                                   # 0 at the top of the wall, 1 at the foot

# cladding: light grey ribs with clear shadows, weathering toward the foot, faint streaks; a dark slate fascia band
# along the top of every wall and a concrete kerb along the foot (the tile spans the wall's full height)
clad = regrey(sheet, 0.32, 0.92, (0.96, 0.96, 0.93))
foot = 1-0.25*np.clip((yy-0.72)/0.22, 0, 1)**1.5                     # grime toward the foot
streaks = np.repeat(np.convolve(rng.normal(0, 1, S), np.ones(9)/9, "same")[None, :], S, 0)
streaks = 1-0.05*np.clip(streaks, 0, None)*(0.4+0.6*yy)                # thin rain streaks, stronger lower down
clad = clad*foot[..., None]*streaks[..., None]
fascia = (yy[:, 0] < 0.045)
clad[fascia] = np.array((0.20, 0.25, 0.31))*(0.9+0.1*clad[fascia]/clad[fascia].max())
clad[np.abs(yy[:, 0]-0.045) < 0.004] = (0.80, 0.81, 0.80)            # light drip edge under the fascia
kerb = (yy[:, 0] > 0.955)
clad[kerb] = np.array((0.52, 0.51, 0.48))*(0.92+0.08*rng.random((kerb.sum(), S, 1)))
save(np.dstack([clad, np.ones((S, S))]), "hangar_cladding_512.png")

# roof: white membrane with grime and seams
mem = load("polyhaven/polystyrene/polystyrene_diff_1k.jpg")
roof = regrey(mem, 0.78, 0.93, (0.98, 0.98, 0.97))
blot = np.asarray(Image.fromarray((rng.random((S, S))*255).astype(np.uint8)).filter(ImageFilter.GaussianBlur(28))).astype(np.float32)/255
roof = roof*(0.95+0.07*(blot[..., None]-0.5))
for k in range(1, 4):                                                # seams every 1.5 m on a 6 m tile
    roof[:, k*S//4-1:k*S//4+1] *= 0.86
save(np.dstack([roof, np.ones((S, S))]), "hangar_roof_512.png")

# hangar door: blue-grey sheeting under our door frame decal (2:1, one door bay)
door_sheet = regrey(load("polyhaven/box_profile_metal_sheet/box_profile_metal_sheet_diff_1k.jpg", (S, S//2)), 0.45, 0.80, (0.80, 0.85, 0.92))
frame = load("decals/hangar_door.png", (S, S//2))
door = door_sheet*(1-frame[..., 3:4])+frame[..., :3]*frame[..., 3:4]
save(np.dstack([door, np.ones((S//2, S))]), "hangar_door_512.png")

# glass band: our curtain wall over dark glass
cw = load("decals/curtain_wall.png")
glass = np.stack([0.08+0.08*(1-yy), 0.10+0.09*(1-yy), 0.14+0.10*(1-yy)], axis=-1)*np.ones((S, S, 3))
band = glass*(1-cw[..., 3:4])+cw[..., :3]*cw[..., 3:4]
save(np.dstack([band, np.ones((S, S))]), "hangar_glass_512.png")
