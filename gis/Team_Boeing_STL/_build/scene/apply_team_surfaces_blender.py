"""Put the team's final taxiways, aprons, shoulders and taxiway paint into an airfield scene, in place.

Run after prepare_team_surfaces.py:
    blender --background blender/<ICAO>/<ICAO>.blend --python apply_team_surfaces_blender.py -- <ICAO>
then apply_pavement_textures_blender.py -- <ICAO> (it textures the new pavement, asphalt included).
Replaces the OSM draft pavement and guides (03_TAXIWAYS "Taxiway pavement (OSM draft)", "Apron pavement (OSM draft)",
"Taxiway centerlines (OSM reference)"; 04_MARKINGS "Taxiway centerline guides (unverified)") with, from
_working/terrain/<ICAO>/<ICAO>_team_surfaces_blender.json (the team's St_Louis/Data/... layers):
  03_TAXIWAYS / "Taxiways (team GIS)", "Aprons (team GIS)", "Shoulders and stopways (team GIS)": one object per
      surface, concrete ("Taxiway - draft concrete" / "Apron - draft concrete") or asphalt ("Taxiway - asphalt"),
      UV "Pavement metres", the team's attributes kept on the object;
  04_MARKINGS / "Taxiway markings (team GIS)": the yellow and white taxiway paint (FAA-style strips).
Re-runnable (replaces its own collections). Backs the .blend up first and saves it.
"""
import json
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path

import bpy
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from airfield import parse_args  # noqa: E402

args, field = parse_args(__doc__)
path = Path(bpy.data.filepath)
assert path.name == f"{field.icao}.blend", f"Open blender/{field.icao}/{field.icao}.blend, not {path.name}"
data = json.loads(field.working("team_surfaces_blender.json").read_text(encoding="utf-8"))
backup = path.parent / "backups" / f"{field.icao}_before_team_gis_{datetime.now(timezone.utc):%Y%m%dT%H%M%SZ}.blend"
backup.parent.mkdir(exist_ok=True)
shutil.copy2(path, backup)


def collection(name, parent_name):
    parent = next(c for c in bpy.data.collections if c.name == parent_name and not c.library)
    old = bpy.data.collections.get(name)
    if old is not None:
        drop(old)
    c = bpy.data.collections.new(name)
    parent.children.link(c)
    return c


def drop(coll):
    for o in list(coll.all_objects):
        me = o.data if o.type in ("MESH", "CURVE") else None
        bpy.data.objects.remove(o, do_unlink=True)
        if me is not None and me.users == 0:
            (bpy.data.meshes if isinstance(me, bpy.types.Mesh) else bpy.data.curves).remove(me)
    for child in list(coll.children):
        drop(child)
    bpy.data.collections.remove(coll)


removed = []
for name in ("Taxiway pavement (OSM draft)", "Apron pavement (OSM draft)", "Taxiway centerlines (OSM reference)",
             "Taxiway centerline guides (unverified)"):
    c = bpy.data.collections.get(name)
    if c is not None and not c.library:
        removed.append(f"{name} ({len(c.all_objects)})")
        drop(c)

concrete_taxi = bpy.data.materials["Taxiway - draft concrete"]
concrete_apron = bpy.data.materials["Apron - draft concrete"]
asphalt = bpy.data.materials.get("Taxiway - asphalt")
if asphalt is None:                                   # textured by apply_pavement_textures_blender.py
    asphalt = concrete_taxi.copy()
    asphalt.name = "Taxiway - asphalt"
yellow = bpy.data.materials["Taxiway - yellow centerline guide paint"]
white = bpy.data.materials["Runway - white pavement paint"]


def surface(name, record, target, mat, lift_key=None):
    coords = np.asarray(record["vertices"], dtype=np.float32)
    tris = np.asarray(record["faces"], dtype=np.int32)
    pts = coords[tris, :2].astype(np.float64)
    ab, ac = pts[:, 1]-pts[:, 0], pts[:, 2]-pts[:, 0]
    valid = (ab[:, 0]*ac[:, 1]-ab[:, 1]*ac[:, 0]) > 0.0001
    if not valid.any():
        return None
    me = bpy.data.meshes.new(name+" mesh")
    me.from_pydata(coords.tolist(), [], tris[valid].tolist())
    me.update()
    obj = bpy.data.objects.new(name, me)
    target.objects.link(obj)
    me.materials.append(mat)
    layer = me.uv_layers.new(name="Pavement metres")
    idx = np.empty(len(me.loops), dtype=np.int32)
    me.loops.foreach_get("vertex_index", idx)
    layer.data.foreach_set("uv", coords[:, :2][idx].ravel())
    obj["source_file"] = record.get("source_file", data["source"])
    if "source_fid" in record:
        obj["source_fid"] = record["source_fid"]
    for k, v in record.get("attributes", {}).items():
        if v is not None:
            obj[k] = v
    obj["verified"] = 1
    return obj


groups = {"TAXIWAY": collection("Taxiways (team GIS)", "03_TAXIWAYS"),
          "APRON": collection("Aprons (team GIS)", "03_TAXIWAYS")}
groups["STOPWAY"] = groups["TAXIWAY_SHOULDER"] = groups["RUNWAY_SHOULDER"] = \
    collection("Shoulders and stopways (team GIS)", "03_TAXIWAYS")
made = {}
for rec in data["pavement"]:
    cls = rec["surface_class"]
    mat = asphalt if rec["pavement"] == "asphalt" else concrete_apron if cls == "APRON" else concrete_taxi
    label = rec["attributes"].get("ref") or rec["attributes"].get("name") or ""
    obj = surface(f"{field.icao} {cls.title().replace('_', ' ')} {label} {rec['source_fid']:03d}".replace("  ", " "),
                  rec, groups[cls], mat)
    if obj is not None:
        obj["pavement"], obj["pavement_from"] = rec["pavement"], rec["pavement_from"]
        made[cls] = made.get(cls, 0)+1
paint_coll = collection("Taxiway markings (team GIS)", "04_MARKINGS")
for colour, rec in data["paint"].items():
    obj = surface(f"{field.icao} taxiway {colour} paint (team GIS)", rec, paint_coll, yellow if colour == "yellow" else white)
    if obj is not None:
        obj["paint_lift"] = rec.get("lift", 0.115)
        made[f"{colour} paint m2"] = round(rec["area_m2"])
bpy.ops.wm.save_mainfile()
print("TEAM GIS", field.icao, "removed", removed, "made", made, f"(backup {backup.name})")
