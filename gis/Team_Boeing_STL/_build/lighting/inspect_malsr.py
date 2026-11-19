
import json
from pathlib import Path
from collections import Counter

print("Starting MALSR inspection...")
# Locate the prepared KSUS preview data.
path = Path(
    "gis/Team_Boeing_STL/_working/terrain/KSUS/"
    "KSUS_lighting_preview.json"
)

with path.open("r", encoding="utf-8") as file:
    data = json.load(file)

# Extract the original approach lighting records.
records = [
    record for record in data["records"]
    if record["attributes"].get("light_group") == "APPROACH"
]

# Extract the expanded individual approach lighting fixtures.
fixtures = [
    fixture for fixture in data["fixtures"]
    if fixture["light_group"] == "APPROACH"
]

# Inspect each runway's approach lighting system.
for end in ("08R", "26L"):

    end_records = [
        record for record in records
        if record["attributes"].get("end_id") == end
    ]

    end_fixtures = [
        fixture for fixture in fixtures
        if fixture["attributes"].get("end_id") == end
    ]

    print("\n" + "=" * 75)
    print(f"RUNWAY {end} - MALSR")
    print("=" * 75)

    print(f"Source records: {len(end_records)}")
    print(f"Individual fixtures: {len(end_fixtures)}")

    print("\nLIGHTING COMPONENTS:")

    counts = Counter(
        fixture["light_type"]
        for fixture in end_fixtures
    )

    for component, count in counts.items():
        print(f"  {component}: {count}")

    print("\nSTATION DETAILS:")

    for record in sorted(
        end_records,
        key=lambda r: float(
            r["attributes"].get("station_ft") or 0
        )
    ):
        attrs = record["attributes"]

        print(
            f"Type: {attrs.get('light_type')} | "
            f"Station: {attrs.get('station_ft')} ft | "
            f"Lateral: {attrs.get('lateral_ft')} ft | "
            f"Lamps: {record['nominal_lamp_count']} | "
            f"Status: {record['placement_status']}"
        )

print("\n" + "=" * 75)
print("OVERALL APPROACH LIGHTING SUMMARY")
print("=" * 75)

print(f"Source records: {len(records)}")
print(f"Individual fixtures: {len(fixtures)}")
print(f"Total airport fixtures: {len(data['fixtures'])}")
print(f"Remaining deferred records: {len(data['deferred'])}")
print("MALSR inspection complete.")
