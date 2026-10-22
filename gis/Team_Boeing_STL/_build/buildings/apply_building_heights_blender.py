"""Replace placeholder building heights in an existing airfield scene with lidar measurements, in place.

Run: blender --background blender/<ICAO>/<ICAO>.blend --python apply_building_heights_blender.py -- <ICAO>
Reads _working/lidar/<ICAO>_building_heights.csv from measure_building_heights.py. Only buildings that still
have a placeholder (or an earlier lidar) height change: their roof vertices move to the measured height.
Everything else in the file is left alone. Backs the .blend up first; safe to re-run.
"""
import csv
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path

import bpy

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from airfield import ROOT, parse_args  # noqa: E402

args, field = parse_args(__doc__)
path = Path(bpy.data.filepath)
assert path.name == f"{field.icao}.blend", f"Open blender/{field.icao}/{field.icao}.blend, not {path.name}"
with (ROOT / "_working/lidar" / f"{field.icao}_building_heights.csv").open(encoding="utf-8") as f:
    measured = {row["osm_id"]:row for row in csv.DictReader(f) if row["status"] == "ok"}
original_time = path.stat().st_mtime_ns
backup = path.parent / "backups" / f"{field.icao}_before_heights_{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}.blend"
backup.parent.mkdir(exist_ok=True)
assert not backup.exists()
shutil.copy2(path, backup)

updated, kept, changes = 0, 0, []
for obj in bpy.data.objects:
    row = measured.get(obj.get("osm_id")) if obj.type == "MESH" else None
    if row is None:
        continue
    obj["is_tower"] = row["is_tower"] == "1"  # set even when an OSM-tagged height is kept below
    source = str(obj.get("height_source", ""))
    if not (obj.get("height_is_placeholder", True) or source.startswith(row["survey"])):
        kept += 1  # an OSM-tagged or hand-set height wins over the lidar estimate
        continue
    is_tower = row["is_tower"] == "1"
    new = float(row["top_m"] if is_tower else row["height_m"])
    old = float(obj["height_metres"])
    roof = [v for v in obj.data.vertices if abs(v.co.z-old) < 1e-3]
    assert roof, f"No roof vertices at {old} m in {obj.name}"
    for vertex in roof:
        vertex.co.z = new
    obj.data.update()
    obj["height_metres"] = new
    obj["height_source"] = f"{row['survey']} ({'top' if is_tower else '90th percentile roof'})"
    obj["height_is_placeholder"] = False
    obj.name = obj.name.replace("[estimated]", "[lidar]").replace("[placeholder]", "[lidar]")
    changes.append(new-old)
    updated += 1

bpy.context.scene["lidar_building_heights"] = updated
note = bpy.data.texts.get(f"{field.icao} building heights - lidar") or bpy.data.texts.new(f"{field.icao} building heights - lidar")
note.clear()
note.write(
    f"{updated} building heights come from the 2017 USGS St. Louis lidar (survey {next(iter(measured.values()))['survey'] if measured else '-'}).\n"
    "Height = 90th percentile of the lidar surface inside the footprint minus the surrounding ground; towers use the top.\n"
    "Buildings without a lidar measurement (newer than 2017, or outside the lidar grid) keep their placeholder height.\n"
    "Measurements: gis/Team_Boeing_STL/_working/lidar/" + f"{field.icao}_building_heights.csv\n"
    f"Backup of the previous file: {backup.name}\n"
)
if path.stat().st_mtime_ns != original_time:
    raise RuntimeError("The .blend changed while updating; refusing to overwrite another edit")
bpy.ops.wm.save_as_mainfile(filepath=str(path))
print(f"SAVED {path} BACKUP {backup}", flush=True)
print(f"UPDATED {updated} buildings from lidar; kept {kept} non-placeholder heights; "
      f"mean change {sum(changes)/max(1,len(changes)):+.1f} m", flush=True)
