"""Hide the grey reference stand-ins of buildings that a hero model now covers, in a remodel file's reference scene.

Run on a remodel file (setup_remodel_scene_blender.py made its "Neighbours (grey blocks)"):
    blender --background blender/assets/<ICAO>/<slug>.blend --python hide_modelled_standins_blender.py -- <ICAO>
or inside the open file (Blarvis run_python: ICAO = "KSTL"; exec(open(<this file>).read()); it then does not save).
A stand-in is hidden when hero_buildings.json claims its OSM id (a spec's buildings or replaces); stand-ins are named
"<name> [<osm id>]". Files made before a hero was added keep showing its old stand-ins until this is run.
"""
import json
import sys
from pathlib import Path

import bpy

background = bpy.app.background
if "ICAO" not in globals():
    ICAO = sys.argv[sys.argv.index("--")+1]
P = Path(r"C:\Dev\Capstone\Senior-Capstone-Boeing-Project")
claimed = set()
for spec in json.loads((P / "gis/Team_Boeing_STL/_build/hero_buildings/hero_buildings.json").read_text(encoding="utf-8")).get(ICAO, []):
    claimed.update(b["osm_id"] for b in spec.get("buildings", []))
    claimed.update(spec.get("replaces", []))
blocks = next((c for c in bpy.data.collections if c.name == "Neighbours (grey blocks)" and c.library is None), None)
hidden = []
for o in (blocks.objects if blocks else []):
    osm_id = o.name.rsplit("[", 1)[-1].rstrip("]") if o.name.endswith("]") else None
    if osm_id in claimed:
        o.hide_set(True)
        o.hide_viewport = o.hide_render = True
        hidden.append(osm_id)
if background and hidden:
    bpy.ops.wm.save_mainfile()
print(f"HID {len(hidden)} stand-ins in {Path(bpy.data.filepath).name}: {sorted(hidden)}")
