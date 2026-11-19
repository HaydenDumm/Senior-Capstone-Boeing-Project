
import geopandas as gpd
from pathlib import Path
from collections import Counter

ICAO = "KSUS"

ROOT = Path(__file__).resolve().parents[2]

VECTORS = (
    ROOT / "St_Louis" / "Data" / "Culture"
    / "Airfields_Boeing" / ICAO / "Vectors"
)

OSM = ROOT / "_working" / "OSM" / ICAO

print("Starting taxiway lighting inspection...")

files = {
    "Airport Surfaces":
        VECTORS / f"{ICAO}_Surfaces.gpkg",

    "Existing Lighting":
        VECTORS / f"{ICAO}_Lights.gpkg",

    "Taxiway Centerlines":
        OSM / f"{ICAO}_OSM_Taxiway_Centerlines.gpkg",

    "Draft Taxiway Polygons":
        OSM / f"{ICAO}_OSM_Taxiway_Draft_Polygons.gpkg",

    "OSM Navaid Points":
        OSM / f"{ICAO}_OSM_Navaid_Points.gpkg",

    "OSM Aprons":
        OSM / f"{ICAO}_OSM_Aprons.gpkg"
}

for name, path in files.items():

    print("\n" + "=" * 75)
    print(name.upper())
    print("=" * 75)

    print(f"Path: {path}")

    if not path.exists():
        print("FILE NOT FOUND")
        continue

    # Load the existing geographic dataset.
    data = gpd.read_file(path)

    print(f"Feature count: {len(data)}")
    print(f"CRS: {data.crs}")
    print(f"Columns: {list(data.columns)}")

    print("\nGeometry types:")

    for kind, count in Counter(data.geom_type).items():
        print(f"  {kind}: {count}")

    if data.empty:
        print("Dataset is empty.")
        continue

    # Convert to the projected CRS used by our Blender pipeline.
    projected = data.to_crs("EPSG:32615")

    invalid = (
        data.geometry.isna()
        | data.geometry.is_empty
        | ~data.geometry.is_valid
    )

    print(f"Invalid or empty geometries: {invalid.sum()}")

    # Inspect the different categories of airport pavement.
    if "surface_class" in data.columns:

        print("\nSURFACE CLASS SUMMARY:")

        for kind, group in projected.groupby("surface_class"):

            area = group.geometry.area.sum()

            print(
                f"  {kind}: {len(group)} features | "
                f"{area:,.2f} square metres"
            )

        taxiways = projected[
            projected["surface_class"] == "TAXIWAY"
        ]

        if not taxiways.empty:

            print("\nTAXIWAY GEOMETRY:")

            print(
                f"Taxiway polygon count: {len(taxiways)}"
            )

            print(
                f"Total taxiway area: "
                f"{taxiways.geometry.area.sum():,.2f} m²"
            )

            surface = taxiways.geometry.union_all()

            print(
                f"Dissolved taxiway perimeter: "
                f"{surface.length:,.2f} m"
            )

    # Inspect existing airport lighting records.
    if "light_group" in data.columns:

        print("\nLIGHTING GROUP SUMMARY:")

        print(data["light_group"].value_counts())

        taxiway_lights = data[
            data["light_group"] == "TAXIWAY"
        ]

        print(
            f"\nExisting taxiway lights: "
            f"{len(taxiway_lights)}"
        )

    # Inspect taxiway identifiers.
    if "aeroway" in data.columns:

        print("\nAEROWAY TYPES:")
        print(data["aeroway"].value_counts())

        if "ref" in data.columns:

            taxiways = projected[
                projected["aeroway"] == "taxiway"
            ]

            print("\nTAXIWAY IDENTIFIERS:")

            for ref, group in taxiways.groupby(
                "ref", dropna=False
            ):

                length = group.geometry.length.sum()

                print(
                    f"  {ref}: {len(group)} segments | "
                    f"{length:,.2f} m"
                )

    # Check for actual OSM-mapped lighting fixtures.
    if "navigationaid" in data.columns:

        print("\nNAVIGATION AID TYPES:")
        print(data["navigationaid"].value_counts())

        edge_lights = data[
            data["navigationaid"] == "txe"
        ]

        print(
            f"\nOSM-mapped taxiway edge lights: "
            f"{len(edge_lights)}"
        )

print("\n" + "=" * 75)
print("TAXIWAY INSPECTION COMPLETE")
print("=" * 75)
