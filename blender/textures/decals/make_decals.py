import sys
from pathlib import Path
import numpy as np
import matplotlib.image as mpimg
out = Path(sys.argv[1]); out.mkdir(parents=True, exist_ok=True)

def rounded_rect(h, w, x0, y0, x1, y1, r):
    yy, xx = np.mgrid[0:h, 0:w] + 0.5
    cx = np.clip(xx, x0 + r, x1 - r); cy = np.clip(yy, y0 + r, y1 - r)
    return np.hypot(xx - cx, yy - cy) <= r

# Jet-bridge window: tinted glass in a light frame, transparent margin (one pane per repeat)
H, W = 256, 512
img = np.zeros((H, W, 4))
frame = rounded_rect(H, W, 40, 30, W - 40, H - 30, 40)
glass = rounded_rect(H, W, 58, 48, W - 58, H - 48, 28)
yy = np.mgrid[0:H, 0:W][0] / H
img[frame] = (0.86, 0.87, 0.86, 1)
g = np.stack([0.09 + 0.10 * (1 - yy), 0.13 + 0.12 * (1 - yy), 0.19 + 0.14 * (1 - yy)], axis=-1)
img[glass, :3] = g[glass]
streak = glass & (np.abs((np.mgrid[0:H, 0:W][1] - 1.2 * np.mgrid[0:H, 0:W][0]) - 160) < 22)
img[streak, :3] = np.minimum(img[streak, :3] + 0.12, 1)
mpimg.imsave(out / "jet_bridge_window.png", img)

# HVAC fan grille: rim, dark grille with concentric rings and four spokes, hub
N = 512
yy, xx = np.mgrid[0:N, 0:N] + 0.5
r = np.hypot(xx - N / 2, yy - N / 2); a = np.arctan2(yy - N / 2, xx - N / 2)
img = np.zeros((N, N, 4))
img[r <= 248] = (0.70, 0.71, 0.70, 1)                                   # rim
inner = r <= 222
img[inner] = (0.07, 0.07, 0.08, 1)                                      # dark well
rings = inner & ((r % 20) < 3)
img[rings, :3] = 0.42
spokes = inner & (np.minimum(np.abs(np.sin(a)), np.abs(np.cos(a))) * r < 5)   # four spokes, a cross
img[spokes, :3] = 0.50
img[r <= 46] = (0.58, 0.59, 0.58, 1)                                    # hub
img[(r > 44) & (r <= 48)] = (0.30, 0.30, 0.30, 1)
mpimg.imsave(out / "hvac_fan.png", img)
print("decals:", sorted(p.name for p in out.glob("*.png")))

# Jet-bridge panels: a repeating tile of white painted sheet, a vertical seam every 1.2 m (tile = 2.4 m, two panels),
# weathered with the CC0 concrete's grain at low strength so it isn't flat plastic white.
N = 1024
grain = mpimg.imread(str(Path(sys.argv[1]).parent / "ambientcg/Concrete034/Concrete034_2K-JPG_Color.jpg"))[:N, :N, :3].astype(float)
grain = grain / 255.0 if grain.max() > 1 else grain
g = grain.mean(axis=2); g = (g - g.mean()) / (g.std() + 1e-6)
img = np.ones((N, N, 4))
base = 0.91 + 0.007 * g
img[..., 0], img[..., 1], img[..., 2] = base, base * 0.995, base * 0.985
xx = np.arange(N)
for x0 in (0, N // 2):                                   # panel seams: dark line with a light edge beside it
    for dx, shade in ((-2, 0.62), (-1, 0.55), (0, 0.55), (1, 0.62), (2, 0.97)):
        col = (x0 + dx) % N
        img[:, col, :3] *= shade if shade < 0.9 else 1.0
        if shade >= 0.9:
            img[:, col, :3] = np.minimum(img[:, col, :3] * 1.04, 1)
for x0 in (N // 4, 3 * N // 4):                          # rivet lines midway on each panel, faint
    img[::32, x0, :3] *= 0.8
mpimg.imsave(Path(sys.argv[1]) / "jet_bridge_panels.png", np.clip(img, 0, 1))
print("panels: jet_bridge_panels.png")

# Terminal 1 vault shells: charcoal standing-seam metal (reference photos: dark grey seamed roofs on the vaults), a
# 2.4 m tile with a raised seam every 0.6 m running down the image (the bake lays it down the slope), with the
# concrete's grain at low strength and faint streaks along the seams.
N = 1024
img = np.ones((N, N, 4))
base = 0.20 + 0.012 * g + 0.010 * np.sin(np.arange(N)[None, :] * 0.37)
img[..., 0], img[..., 1], img[..., 2] = base * 0.97, base * 0.99, base * 1.03
for x0 in range(0, N, N // 4):                           # seams: lit edge, ridge, shadow
    for dx, value in ((-3, 0.30), (-2, 0.34), (-1, 0.30), (0, 0.24), (1, 0.13), (2, 0.15)):
        img[:, (x0 + dx) % N, :3] = value * np.array([0.97, 0.99, 1.03])
mpimg.imsave(Path(sys.argv[1]) / "standing_seam.png", np.clip(img, 0, 1))

# Terminal 1 lunettes: glass curtain wall, a 3 m tile: light mullions every 1.5 m (vertical) and a transom every 3 m,
# blue-grey glass darkening downwards with a soft sky reflection.
N = 512
img = np.ones((N, N, 4))
yy = np.mgrid[0:N, 0:N][0] / N                           # 0 at the top of the image
img[..., 0], img[..., 1], img[..., 2] = 0.30 - 0.12 * yy, 0.37 - 0.13 * yy, 0.43 - 0.13 * yy
for x0 in (0, N // 2):
    img[:, [(x0 + d) % N for d in range(-5, 6)], :3] = (0.78, 0.79, 0.78)
img[[d % N for d in range(-5, 6)], :, :3] = (0.78, 0.79, 0.78)
mpimg.imsave(Path(sys.argv[1]) / "curtain_wall.png", np.clip(img, 0, 1))
print("terminal 1: standing_seam.png, curtain_wall.png")

# Parking garage deck opening (Super Park Terminal 1 Garage): a dark open bay between a concrete spandrel and the
# deck above, a column at the right edge, the far side of the deck faintly lit; 4:1, one structural bay.
H, W = 256, 1024
img = np.zeros((H, W, 4))
yy, xx = np.mgrid[0:H, 0:W]
img[..., 0], img[..., 1], img[..., 2] = 0.10 + 0.05 * (yy / H), 0.10 + 0.05 * (yy / H), 0.11 + 0.05 * (yy / H)
img[..., 3] = 1
far = (yy > H * 0.35) & (yy < H * 0.62)                       # far wall openings: a lighter strip
img[far, :3] += 0.10
for x0 in range(60, W - 120, 170):                             # cars seen through the bay, roof lines only
    car = (xx > x0) & (xx < x0 + 120) & (yy > H * 0.58) & (yy < H * 0.82)
    shade = 0.18 + 0.12 * ((x0 // 170) % 3)
    img[car, :3] = (shade, shade * 0.95, shade * 0.9)
img[:, W - 48:, :3] = (0.70, 0.69, 0.66)                       # column
mpimg.imsave(Path(sys.argv[1]) / "garage_opening.png", np.clip(img, 0, 1))

# Parking deck: weathered concrete with white stall lines, a 36 m tile: two 18 m modules (5.4 m stalls each side of a
# 7.2 m aisle), stalls 2.57 m wide. CAR_SHARE of the stalls hold a car seen from above (0: an empty, flat deck, the
# team's choice for the Terminal 1 garage).
CAR_SHARE = 0.0
N, M = 2048, 36.0
px_m = N / M
rng = np.random.default_rng(7)
grain = mpimg.imread(str(Path(sys.argv[1]).parent / "ambientcg/Concrete034/Concrete034_2K-JPG_Color.jpg"))[:, :, :3].astype(float)
grain = grain / 255.0 if grain.max() > 1 else grain
g = grain.mean(axis=2)[:N // 2, :N // 2]
g = np.kron((g - g.mean()) / (g.std() + 1e-6), np.ones((2, 2)))[:N, :N]
img = np.ones((N, N, 4))
base = 0.50 + 0.035 * g
img[..., 0], img[..., 1], img[..., 2] = base * 0.98, base * 0.98, base
yy, xx = np.mgrid[0:N, 0:N] / px_m                              # metres; rows of stalls run along x
stall_w = M / 14
for m0 in (0.0, 18.0):
    for r0, r1 in ((m0, m0 + 5.4), (m0 + 12.6, m0 + 18.0)):
        rows = (yy >= r0) & (yy < r1)
        lines = rows & ((xx % stall_w) < 0.10)
        img[lines, :3] = 0.86
        img[(np.abs(yy - (r1 if r0 == m0 else r0)) < 0.05), :3] = 0.86   # stall ends along the aisle
        for k in range(14):
            if rng.random() < CAR_SHARE:
                cx = k * stall_w + stall_w / 2
                cy = (r0 + r1) / 2
                car = (np.abs(xx - cx) < 0.9) & (np.abs(yy - cy) < 2.25) & rows
                palette = [(0.82, 0.82, 0.81), (0.68, 0.69, 0.70), (0.45, 0.46, 0.47), (0.13, 0.13, 0.14),
                           (0.30, 0.10, 0.10), (0.14, 0.18, 0.28)]   # white, silver, grey, black, dark red, dark blue
                body = palette[rng.choice(6, p=[0.27, 0.22, 0.18, 0.20, 0.06, 0.07])]
                img[car, :3] = body
                glass = car & (np.abs(yy - cy) > 0.75) & (np.abs(yy - cy) < 1.15)
                img[glass, :3] = (0.08, 0.09, 0.11)
    wear = (yy > m0 + 7.4) & (yy < m0 + 10.6) & (np.abs(((yy - m0 - 9.0) % 1.6) - 0.8) < 0.25)
    img[wear, :3] *= 0.93                                       # tyre wear down the aisle
mpimg.imsave(Path(sys.argv[1]) / "parking_deck.png", np.clip(img, 0, 1))
print("garage: garage_opening.png, parking_deck.png")

# Fabric hangar door frame (Andrew-style decal): the top track, bottom rail, seams between the four sliding leaves and a
# stiffener rail, opaque; the leaves themselves faintly tinted (alpha 0.2) so the tiled box-profile steel under the
# decal shows through as the door sheeting; 2:1, stretched over the door opening.
H, W = 512, 1024
img = np.zeros((H, W, 4))
img[..., :3] = 0.80
img[..., 3] = 0.2
img[:28, :, :3], img[:28, :, 3] = 0.34, 1.0                      # top track
img[H - 22:, :, :3], img[H - 22:, :, 3] = 0.28, 1.0              # bottom rail
for k in range(1, 4):                                            # leaf seams
    x0 = k * W // 4
    img[28:H - 22, x0 - 4:x0 + 4, :3], img[28:H - 22, x0 - 4:x0 + 4, 3] = 0.42, 1.0
img[:, :6, :3], img[:, :6, 3] = 0.40, 1.0                         # jambs
img[:, W - 6:, :3], img[:, W - 6:, 3] = 0.40, 1.0
img[H // 2 - 5:H // 2 + 5, :, :3], img[H // 2 - 5:H // 2 + 5, :, 3] = 0.62, 1.0   # stiffener rail
mpimg.imsave(Path(sys.argv[1]) / "hangar_door.png", np.clip(img, 0, 1))

# Fabric hangar rib cover (Andrew-style decal with alpha): a light rounded cover strip with shaded edges, constant
# along its length so one stamp runs right over the arch.
H, W = 64, 128
img = np.zeros((H, W, 4))
x = (np.arange(W) + 0.5) / W
profile = np.clip(1 - np.abs(x - 0.5) / 0.32, 0, 1)
shade = 0.70 + 0.24 * np.sqrt(profile)
img[..., 0], img[..., 1], img[..., 2] = shade, shade, shade * 1.01
img[..., 3] = (profile > 0).astype(float)
mpimg.imsave(Path(sys.argv[1]) / "fabric_rib.png", np.clip(img, 0, 1))
# Fabric hangar membrane seam (Andrew-style decal): the welded lap between two PVC panels, stamped every panel width
# across the arch: a slightly brighter lap band with a thin shadow line along one edge, constant along its length.
H, W = 32, 64
img = np.zeros((H, W, 4))
img[:, 20:44, :3], img[:, 20:44, 3] = 0.93, 0.45                   # lap band
img[:, 44:48, :3], img[:, 44:48, 3] = 0.55, 0.55                   # shadow under the lap
img[:, 18:20, :3], img[:, 18:20, 3] = 0.80, 0.35                   # weld line
mpimg.imsave(Path(sys.argv[1]) / "membrane_seam.png", np.clip(img, 0, 1))
print("fabric hangars: hangar_door.png, fabric_rib.png, membrane_seam.png")

# Fire station apparatus door (Andrew-style decal): a white sectional overhead door, six horizontal sections with a
# row of windows in the fourth, inside a red-painted steel frame (jambs and header) with yellow bollard-height bands;
# the decal covers the door plus its frame (frame 6 % of the width each side, 7 % on top).
H, W = 512, 560
img = np.ones((H, W, 4))
fx, fy = int(W * 0.06), int(H * 0.07)
img[..., :3] = (0.72, 0.10, 0.08)                                  # red frame
door = (slice(fy, H), slice(fx, W - fx))
img[door[0], door[1], :3] = 0.90
for k in range(1, 6):                                              # section joints
    y = fy + k * (H - fy) // 6
    img[y - 2:y + 2, fx:W - fx, :3] = 0.62
yw0 = fy + 2 * (H - fy) // 6 + 14                                  # window row (third section from the top)
for k in range(5):
    x0 = fx + 20 + k * (W - 2 * fx - 40) // 5
    img[yw0:yw0 + 34, x0:x0 + (W - 2 * fx - 40) // 5 - 16, :3] = (0.16, 0.20, 0.25)
img[H - 60:H, :fx, :3] = (0.92, 0.75, 0.10)                        # yellow guard bands on the jambs
img[H - 60:H, W - fx:, :3] = (0.92, 0.75, 0.10)
mpimg.imsave(Path(sys.argv[1]) / "sectional_door.png", np.clip(img, 0, 1))

print("fire station: sectional_door.png")

# 1H0 terminal signs (Andrew-style decals with alpha), drawn with matplotlib's text: the brushed-metal
# "CREVE COEUR / AIRPORT" letters on the east gable (with a soft shadow, as in references/K1H0/main_building.png) and
# the small green office sign.
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import matplotlib.patheffects as pe


def text_decal(lines, path, size=(8.0, 2.4), colour=(0.78, 0.79, 0.80), weight="bold", bg=None, fg_lines=None):
    fig = plt.figure(figsize=size, dpi=200)
    fig.patch.set_alpha(0.0)
    ax = fig.add_axes([0, 0, 1, 1])
    ax.set_axis_off()
    ax.set_xlim(0, 1)
    ax.set_ylim(0, 1)
    if bg is not None:
        ax.add_patch(plt.Rectangle((0.02, 0.04), 0.96, 0.92, color=bg))
    n = len(lines)
    for i, line in enumerate(lines):
        y = 1-(i+0.5)/n
        ax.text(0.5, y, line, ha="center", va="center", fontsize=size[1]*72*0.62/n, fontweight=weight,
                color=colour, fontfamily="DejaVu Sans",
                path_effects=[pe.withSimplePatchShadow(offset=(2, -2), shadow_rgbFace=(0.15, 0.15, 0.15), alpha=0.5)])
    fig.savefig(path, transparent=True, bbox_inches="tight", pad_inches=0.03)   # tight: the decal spans the lettering
    plt.close(fig)


text_decal(["CREVE COEUR", "AIRPORT"], Path(sys.argv[1]) / "sign_1h0_letters.png", colour=(0.40, 0.41, 0.43))
text_decal(["Creve Coeur Airport", "OFFICE"], Path(sys.argv[1]) / "sign_1h0_office.png", size=(3.0, 2.0),
           colour=(0.96, 0.96, 0.94), weight="normal", bg=(0.10, 0.38, 0.22))
print("1H0 terminal: sign_1h0_letters.png, sign_1h0_office.png")


def panel_sign(path, width_m, height_m, lines, px_per_m=260, field=(0.09, 0.36, 0.20), border=(0.97, 0.97, 0.95)):
    """A framed sign drawn at its real proportions (260 px per metre: readable up close, near the walls' texel
    density): white border, coloured field, white lines of text each scaled to
    fit (lines: (text, share of the height, weight)). Opaque; for a panel of its own, not a decal."""
    w, h = width_m*px_per_m/100, height_m*px_per_m/100
    fig = plt.figure(figsize=(w, h), dpi=100)
    ax = fig.add_axes([0, 0, 1, 1])
    ax.set_axis_off()
    ax.set_xlim(0, 1)
    ax.set_ylim(0, 1)
    ax.add_patch(plt.Rectangle((0, 0), 1, 1, color=border))
    bx, by = 0.045, 0.045*w/h
    ax.add_patch(plt.Rectangle((bx, by), 1-2*bx, 1-2*by, color=field))
    renderer = fig.canvas.get_renderer()
    y = 1-by-0.04
    for text, share, weight in lines:
        band = (1-2*by-0.08)*share
        t = ax.text(0.5, y-band/2, text, ha="center", va="center", color=border, fontweight=weight,
                    fontfamily="DejaVu Sans", fontsize=band*h*72*0.8)
        bb = t.get_window_extent(renderer=renderer)
        limit = (1-2*bx-0.06)*w*100
        if bb.width > limit:                          # shrink to fit the field's width
            t.set_fontsize(t.get_fontsize()*limit/bb.width)
        y -= band
    fig.savefig(path, dpi=100)
    plt.close(fig)


# 1H0 office sign (references/K1H0/main_building.png): green, white-framed, "Creve Coeur Airport / OFFICE" and an
# arrow, at the sign's measured 0.98 x 0.63 m
panel_sign(Path(sys.argv[1]) / "sign_1h0_office.png", 0.98, 0.63,
           [("Creve Coeur Airport", 0.28, "bold"), ("OFFICE", 0.44, "bold"), ("\u2190", 0.28, "bold")])
print("1H0 office sign redrawn as a framed panel: sign_1h0_office.png")
