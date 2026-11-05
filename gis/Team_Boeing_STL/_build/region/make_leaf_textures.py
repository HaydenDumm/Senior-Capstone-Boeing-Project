"""Draw the leaf-cluster textures for the native tree models (alpha-cutout leaf cards, as in console-era games).

Run with QGIS Python (needs Pillow and NumPy):  python-qgis make_leaf_textures.py
Writes blender/textures/vegetation/<species>_leaves.png, 1024 x 1024 RGBA: a sprig of twigs fanning up from the
bottom middle, covered in that species' leaves, transparent between them. Leaves are drawn larger than life (a card
is a few metres across) so they read from the air. Shapes:
  white oak          rounded lobes along the leaf        sugar maple        five pointed palmate lobes
  eastern red cedar  scaly blue-green sprays             American sycamore  broad, shallow three-to-five lobes
  flowering dogwood  smooth oval with a drawn-out tip
Each leaf gets its own shade (lighter to the top of the card, darker midrib and edge) and a fine grain. Drawn at 2048 px and scaled down for clean
edges; the colour is bled into the transparent pixels so alpha edges never fringe dark. Seeded: reruns agree.
"""
import math
import sys
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from airfield import PROJECT  # noqa: E402

OUT = PROJECT / "blender/textures/vegetation"
SIZE, SS = 1024, 2
# species -> (leaf shape, base sRGB, leaf length px at 1024, leaves per card)
SPECIES = {"white_oak": ("oak", (62, 88, 38), 125, 150), "sugar_maple": ("maple", (70, 104, 40), 125, 150),
           "eastern_red_cedar": ("cedar", (40, 66, 50), 0, 0), "american_sycamore": ("sycamore", (92, 122, 52), 150, 100),
           "flowering_dogwood": ("dogwood", (72, 106, 46), 110, 150)}


def outline(shape, length):
    """Leaf outline in leaf coordinates: stem at (0, 0), tip up the +y axis."""
    t = np.linspace(0, 1, 60)
    if shape in ("oak", "dogwood"):
        width = 0.32 if shape == "oak" else 0.36
        half = width*length*np.sin(np.pi*t)**0.8*(1-0.25*t)
        if shape == "oak":
            half *= 0.55+0.45*np.abs(np.sin(3.5*np.pi*t))
        else:
            half *= 1-np.clip((t-0.8)/0.2, 0, 1)**0.7*0.6
        right = np.column_stack((half, t*length))
        return np.vstack((right, right[::-1]*(-1, 1)))
    theta = np.linspace(0, 2*np.pi, 240)
    lobes, depth, power = (5, 0.55, 3.0) if shape == "maple" else (5, 0.28, 1.6)
    r = length*0.5*((1-depth)+depth*np.abs(np.cos(lobes/2*(theta-np.pi/2)))**power)
    r *= np.where(np.abs(np.sin((theta-np.pi/2)/2)) > 0.97, 0.3, 1.0)   # the notch where the stem joins
    return np.column_stack((r*np.cos(theta), length*0.45+r*np.sin(theta)))


def shade(rgb, rng, light):
    jitter = rng.uniform(0.82, 1.15)
    warm = rng.uniform(-8, 8)
    return tuple(int(np.clip(c*jitter*light+d, 0, 255)) for c, d in zip(rgb, (warm, warm*0.5, -warm*0.5)))


def twigs(draw, rng, s, count, colour):
    """Curved twigs from the bottom middle, fanning up; returns their sample points (for leaves)."""
    points = []
    for k in range(count):
        a = math.radians(-70+140*(k+0.5)/count+rng.uniform(-8, 8))
        x, y = SIZE*s/2, SIZE*s*0.98
        length = SIZE*s*rng.uniform(0.75, 0.95)
        steps = 30
        prev = (x, y)
        for i in range(steps):
            f = i/steps
            a += rng.uniform(-0.05, 0.05)
            x += math.sin(a)*length/steps
            y -= math.cos(a)*length/steps*(1-0.3*f)
            draw.line([prev, (x, y)], fill=colour, width=max(2, int((1-f)*10*s/2)))
            prev = (x, y)
            if i > 3:
                points.append((x, y, a, f))
    return points


def broadleaf(shape, rgb, length, count, seed):
    rng = np.random.default_rng(seed)
    img = Image.new("RGBA", (SIZE*SS, SIZE*SS), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    spots = twigs(draw, rng, SS, 7, (70, 52, 36, 255))
    base = outline(shape, length*SS)
    for i in rng.permutation(len(spots))[:count]:
        x, y, a, f = spots[i]
        side = rng.choice((-1, 1))
        ang = a+side*rng.uniform(0.5, 1.2)+math.pi   # leaf points away from the twig, mostly upward
        size = rng.uniform(0.8, 1.2)
        ca, sa = math.cos(ang), math.sin(ang)
        pts = [(x+(px*ca-py*sa)*size, y+(px*sa+py*ca)*size) for px, py in base]
        light = 0.85+0.3*(1-y/(SIZE*SS))
        fill = shade(rgb, rng, light)
        edge = tuple(int(c*0.7) for c in fill)
        draw.polygon(pts, fill=fill+(255,), outline=edge+(255,))
        tip = (x+(-length*SS*0.85*sa)*size, y+(length*SS*0.85*ca)*size)
        draw.line([(x, y), tip], fill=tuple(int(c*0.75) for c in fill)+(255,), width=max(1, SS))
        lighter = tuple(int(min(255, c*1.12)) for c in fill)
        mid = [(x+(px*0.45*ca-(py*0.9+length*SS*0.08)*sa)*size, y+(px*0.45*sa+(py*0.9+length*SS*0.08)*ca)*size)
               for px, py in base[::3]]
        draw.polygon(mid, fill=lighter+(255,))
    return img


def cedar(rgb, seed):
    """Scale-leaf sprays: many short, thick, tapering sprigs branching off curved stems."""
    rng = np.random.default_rng(seed)
    img = Image.new("RGBA", (SIZE*SS, SIZE*SS), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    spots = twigs(draw, rng, SS, 15, (78, 58, 44, 255))
    for x, y, a, f in spots:
        for side in (-1, 1):
            if rng.random() < 0.05:
                continue
            ang = a+side*rng.uniform(0.6, 1.1)
            L = SIZE*SS*rng.uniform(0.08, 0.14)*(1.1-f*0.5)
            fill = shade(rgb, rng, 0.85+0.3*(1-y/(SIZE*SS)))
            px, py = x, y
            for k in range(6):
                nx, ny = px+math.sin(ang)*L/6, py-math.cos(ang)*L/6
                draw.line([(px, py), (nx, ny)], fill=fill+(255,), width=int(SS*(9-k)))
                for b in (-1, 1):   # little scale bumps
                    bx, by = nx+math.cos(ang)*b*SS*3, ny+math.sin(ang)*b*SS*3
                    draw.ellipse([bx-SS*2.5, by-SS*2.5, bx+SS*2.5, by+SS*2.5], fill=tuple(int(c*1.08) for c in fill)+(255,))
                px, py = nx, ny
                ang += rng.uniform(-0.12, 0.12)
    return img


def finish(img, seed):
    img = img.resize((SIZE, SIZE), Image.LANCZOS)
    a = np.asarray(img).astype(np.float32)/255
    grain = np.random.default_rng(seed).normal(1.0, 0.06, (SIZE//2, SIZE//2)).astype(np.float32)   # leaf surface grain
    a[..., :3] *= np.kron(grain, np.ones((2, 2), np.float32))[..., None]
    alpha = a[..., 3:4]
    premult = Image.fromarray((np.concatenate((a[..., :3]*alpha, alpha), axis=2)*255).astype(np.uint8), "RGBA")
    blur = np.asarray(premult.filter(ImageFilter.GaussianBlur(12))).astype(np.float32)/255
    bleed = blur[..., :3]/np.maximum(blur[..., 3:4], 1e-4)
    rgb = np.where(alpha > 0.02, a[..., :3], np.clip(bleed, 0, 1))
    alpha = np.where(alpha > 0.5, 1.0, alpha*1.6).clip(0, 1)   # firmer edges for alpha clipping
    return Image.fromarray((np.concatenate((rgb, alpha), axis=2)*255).astype(np.uint8), "RGBA")


OUT.mkdir(parents=True, exist_ok=True)
for k, (species, (shape, rgb, length, count)) in enumerate(SPECIES.items()):
    img = cedar(rgb, 50+k) if shape == "cedar" else broadleaf(shape, rgb, length, count, 50+k)
    img = finish(img, 90+k)
    path = OUT / f"{species}_leaves.png"
    img.save(path, optimize=True)
    cover = float(np.mean(np.asarray(img)[..., 3] > 127))
    print(f"{path.name}: {cover:.0%} leaf cover", flush=True)
