
import json
from pathlib import Path
from collections import Counter

print("Starting VASI inspection...")

# Load our active KSUS lighting placement data.
path = Path(
    "gis/Team_Boeing_STL/_working/terrain/KSUS/"
    "KSUS_lighting_blender.json"
)

with path.open("r", encoding="utf-8") as file:
    data = json.load(file)

# Extract all visual approach slope indicator records.
records = [
    record for record in data["records"]
    if record["attributes"].get("light_group") == "PAPI_VASI"
]

# Separate PAPI records from VASI records.
vasi_records = [
    record for record in records
    if str(
        record["attributes"].get("vgsi") or ""
    ).upper().startswith("V")
]

print("\n" + "=" * 75)
print("KSUS - VASI LIGHTING INSPECTION")
print("=" * 75)

# Display the source attributes for each installation.
for record in vasi_records:

    attrs = record["attributes"]

    print(f"\nRUNWAY {attrs.get('end_id')}")
    print("-" * 50)

    print(f"Source ID: {record['source_id']}")
    print(f"Runway: {attrs.get('ref')}")
    print(f"VGSI type: {attrs.get('vgsi')}")
    print(f"Glide path angle: {attrs.get('angle_deg')} degrees")
    print(f"Threshold crossing height: {attrs.get('tch_ft')} ft")
    print(f"Station: {attrs.get('station_ft')} ft")
    print(f"Longitude: {record['longitude']}")
    print(f"Latitude: {record['latitude']}")
    print(f"Local position: {record['anchor_local_m']}")
    print(f"Facing direction: {record['facing_grid_deg']}")
    print(f"Status: {record['placement_status']}")
    print(f"Reason: {record.get('reason')}")

    print("\nComplete source attributes:")

    for key, value in attrs.items():
        print(f"  {key}: {value}")

# Summarize the installation types.
counts = Counter(
    record["attributes"].get("vgsi")
    for record in vasi_records
)

print("\n" + "=" * 75)
print("OVERALL VASI SUMMARY")
print("=" * 75)

print(f"VASI installations: {len(vasi_records)}")

for kind, count in counts.items():
    print(f"{kind}: {count}")

print(f"Current airport fixtures: {len(data['fixtures'])}")
print(f"Deferred records: {len(data['deferred'])}")

print("\nVASI inspection complete.")
