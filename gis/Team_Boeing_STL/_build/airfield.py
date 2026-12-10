"""Airfield list, paths and command-line handling shared by the per-airfield build scripts.

Every script takes the airfield as its first argument, e.g. `prepare_terrain.py KSUS`.
Blender scripts take it after `--`:
    blender --background blender/KSUS/KSUS.blend --python build_airfield_blender.py -- KSUS
Pure standard library, so Blender's Python can import it too.
"""
import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PROJECT = ROOT.parent.parent
# The delivery: one folder per airport for its own data, one folder for each kind of area-wide data.
DELIVERY = ROOT / "St_Louis"
# The team's airfield data (the one current copy): <ICAO>/Vectors/*.gpkg layers, <ICAO>/Models exported .glb models.
TEAM_DATA = DELIVERY / "Data/Culture/Airfields_Boeing"
ELEVATION = DELIVERY / "Elevation"    # USGS tile and the 10 m DEM of each airport's area
IMAGERY = DELIVERY / "Imagery"        # NAIP mosaics
OSM_DELIVERY = DELIVERY / "OSM"       # Buildings, Roads, Waterbodies
ADIP_KEYS = {"KSTL": "STL", "KSUS": "SUS", "1H0": "1H0"}
UNPAVED = ("TURF", "GRAVEL", "DIRT", "WATER")
# Land-cover class codes written by classify_landcover.py and textured by apply_ground_textures_blender.py.
LANDCOVER = {1:"water", 2:"trees", 3:"grass", 4:"field", 5:"soil", 6:"asphalt", 7:"concrete", 8:"gravel"}
# Typical paved width in metres of each OSM highway class (one carriageway for dual roads).
ROAD_WIDTH = {"motorway":11, "trunk":10, "primary":9, "secondary":8, "tertiary":7, "unclassified":6, "residential":6,
              "motorway_link":6, "trunk_link":6, "primary_link":6, "secondary_link":6, "tertiary_link":6,
              "living_street":5, "service":4}


class Airfield:
    def __init__(self, icao, work=None):
        self.icao = icao
        self.vectors = TEAM_DATA / icao / "Vectors"
        self.models = TEAM_DATA / icao / "Models"
        self.osm = ROOT / "_working/OSM" / icao
        self.work = Path(work).resolve() if work else ROOT / "_working/terrain" / icao

    def working(self, suffix):
        return self.work / f"{self.icao}_{suffix}"

    def adip(self):
        return json.loads((ROOT / "_build/adip.json").read_text(encoding="utf-8"))[ADIP_KEYS[self.icao]]


def parse_args(description, extra=None):
    argv = sys.argv[sys.argv.index("--")+1:] if "--" in sys.argv else sys.argv[1:]
    parser = argparse.ArgumentParser(description=description, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("icao", choices=list(ADIP_KEYS))
    parser.add_argument("--work", help="Working folder to use instead of _working/terrain/<ICAO> (for test builds)")
    if extra:
        extra(parser)
    args = parser.parse_args(argv)
    return args, Airfield(args.icao, args.work)


def runway_order(attrs):
    """Paved runways first, then longest; earlier runways keep the pavement where runways cross."""
    return (attrs["surface"] in UNPAVED, -attrs["length_ft"])


def building_height(tags):
    """Height in metres from OSM tags, else a placeholder by building type. Returns (height, source, placeholder)."""
    raw_height = tags.get("height") or ""
    match = re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*(m|metres?|meters?|ft|feet|')?\s*", raw_height)
    if match:
        value = float(match[1])*(0.3048 if match[2] in ("ft","feet","'") else 1)
        if 1 <= value <= 250:
            return value, "OSM height tag", False
    levels = tags.get("building:levels") or ""
    if re.fullmatch(r"\d+(?:\.\d+)?", levels) and 0 < float(levels) <= 60:
        return max(3, float(levels)*3), "OSM levels x 3 m (estimate)", True
    kind = tags.get("building") or "yes"
    height = 6 if kind in ("house","detached","semidetached_house","terrace","residential","bungalow") else 8
    if kind in ("garage","garages","shed","hut","carport"):
        height = 3
    elif kind in ("apartments","office","hotel"):
        height = 12
    elif kind in ("industrial","warehouse","retail","commercial"):
        height = 10
    if tags.get("aeroway") == "hangar":
        height = 12
    elif tags.get("aeroway") == "terminal":
        height = 15
    elif tags.get("aeroway") == "tower":
        height = 25
    return height, "Placeholder by building type", True
