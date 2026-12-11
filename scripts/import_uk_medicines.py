import json
import xml.etree.ElementTree as ET
from pathlib import Path

SOURCE = Path("data/uk_medicines")
OUTPUT = Path("data/uk_medicines.json")

FILES = {
    "VMP": SOURCE / "f_vmp2_3051126.xml",
    "AMP": SOURCE / "f_amp2_3051126.xml",
}


def import_records(path, record_type):
    medicines = []
    seen = set()

    for event, element in ET.iterparse(path, events=("end",)):
        if element.tag != record_type:
            continue

        name = element.findtext("NM")
        identifier = element.findtext(
            "VPID" if record_type == "VMP" else "APID"
        )

        if name and identifier and identifier not in seen:
            medicines.append({
                "record_id": identifier,
                "name": name.strip(),
                "record_type": record_type,
                "source": "NHS dm+d",
                "source_region": "United Kingdom",
            })
            seen.add(identifier)

        element.clear()

    return medicines


def main():
    all_medicines = []

    for record_type, path in FILES.items():
        if not path.exists():
            print("Missing file:", path)
            continue

        records = import_records(path, record_type)
        all_medicines.extend(records)
        print(f"{record_type}: {len(records)} records")

    OUTPUT.write_text(
        json.dumps(all_medicines, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )

    print(f"\nTotal records: {len(all_medicines)}")
    print("Saved to:", OUTPUT)

    for medicine in all_medicines[:5]:
        print(medicine["name"])


if __name__ == "__main__":
    main()
