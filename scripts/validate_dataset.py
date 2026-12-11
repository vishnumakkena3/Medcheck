
import csv
from pathlib import Path
from collections import Counter

ROOT = Path(__file__).resolve().parents[1]
DATASET = ROOT / "data" / "medicine_dataset"
CSV_FILE = DATASET / "metadata" / "medicines.csv"

REQUIRED_COLUMNS = [
    "medicine_id",
    "brand",
    "active_ingredient",
    "strength",
    "dosage_form",
    "country",
    "manufacturer",
    "source",
    "image_path",
    "verified",
]

SPLITS = ["train", "validation", "test"]


def main():
    print("\n=== MEDCHECK DATASET VALIDATION ===\n")

    if not CSV_FILE.exists():
        print("ERROR: medicines.csv not found")
        return

    with CSV_FILE.open("r", encoding="utf-8-sig", newline="") as file:
        reader = csv.DictReader(file)

        columns = reader.fieldnames or []
        missing = set(REQUIRED_COLUMNS) - set(columns)

        if missing:
            print("ERROR: Missing columns:", sorted(missing))
            return

        records = list(reader)

    print("Metadata file:", CSV_FILE)
    print("Medicine records:", len(records))

    if not records:
        print("\nNo medicine records yet.")
        print("Next: add verified medicine metadata and labelled images.")
        return

    ids = set()
    classes = Counter()
    countries = Counter()
    errors = []

    for line, record in enumerate(records, start=2):
        medicine_id = record["medicine_id"].strip()
        brand = record["brand"].strip()
        country = record["country"].strip().upper()
        image_path = record["image_path"].strip()

        if not medicine_id:
            errors.append(f"Row {line}: missing medicine_id")
        elif medicine_id in ids:
            errors.append(f"Row {line}: duplicate medicine_id {medicine_id}")
        else:
            ids.add(medicine_id)

        if not brand:
            errors.append(f"Row {line}: missing brand")
        else:
            classes[brand] += 1

        if country not in {"UK", "INDIA"}:
            errors.append(
                f"Row {line}: country must be UK or INDIA"
            )
        else:
            countries[country] += 1

        if image_path:
            image_file = (ROOT / image_path).resolve()

            if not image_file.is_relative_to(ROOT.resolve()):
                errors.append(
                    f"Row {line}: image path escapes project directory"
                )
            elif not image_file.is_file():
                errors.append(
                    f"Row {line}: image not found: {image_path}"
                )

    print("\nCountry distribution:")
    for country, count in sorted(countries.items()):
        print(f"  {country}: {count}")

    print("\nMedicine classes:")
    for brand, count in sorted(classes.items()):
        print(f"  {brand}: {count} image records")

    print("\nImage folders:")
    for split in SPLITS:
        folder = DATASET / "images" / split
        count = sum(
            1 for p in folder.rglob("*")
            if p.suffix.lower() in {".jpg", ".jpeg", ".png", ".webp"}
        ) if folder.exists() else 0

        print(f"  {split}: {count} images")

    if errors:
        print("\nValidation errors:")
        for error in errors:
            print("  -", error)
    else:
        print("\nMetadata validation passed.")

    print("\nNote: Passing metadata validation does not establish")
    print("medicine authenticity or image classification accuracy.")


if __name__ == "__main__":
    main()
