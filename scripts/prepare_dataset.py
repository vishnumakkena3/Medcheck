import csv
import hashlib
import random
import shutil
from pathlib import Path
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
RAW = ROOT / "data/raw_images"
OUTPUT = ROOT / "data/medicine_dataset/images"
MANIFEST = ROOT / "data/medicine_dataset/metadata/image_manifest.csv"

random.seed(42)
extensions = {".jpg", ".jpeg", ".png", ".webp"}
seen = set()
manifest = []
counts = {"train": 0, "validation": 0, "test": 0}


def file_hash(path):
    digest = hashlib.sha256()
    with path.open("rb") as file:
        for chunk in iter(lambda: file.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


for country_dir in sorted(RAW.iterdir()):
    if not country_dir.is_dir():
        continue

    country = country_dir.name.upper()

    for class_dir in sorted(country_dir.iterdir()):
        if not class_dir.is_dir():
            continue

        images = []

        for path in class_dir.rglob("*"):
            if path.suffix.lower() not in extensions:
                continue

            try:
                with Image.open(path) as image:
                    image.verify()

                digest = file_hash(path)

                if digest in seen:
                    print("Duplicate skipped:", path.name)
                    continue

                seen.add(digest)
                images.append(path)

            except Exception as error:
                print("Invalid image skipped:", path, error)

        random.shuffle(images)
        total = len(images)

        if total < 3:
            print(
                f"Skipping {class_dir.name}: "
                f"only {total} valid images; need at least 3."
            )
            continue

        train_end = int(total * 0.70)
        val_end = train_end + int(total * 0.15)

        splits = {
            "train": images[:train_end],
            "validation": images[train_end:val_end],
            "test": images[val_end:],
        }

        for split, paths in splits.items():
            for index, source in enumerate(paths):
                destination_dir = (
                    OUTPUT / split / country / class_dir.name
                )
                destination_dir.mkdir(parents=True, exist_ok=True)

                destination = (
                    destination_dir /
                    f"{index:05d}{source.suffix.lower()}"
                )

                shutil.copy2(source, destination)
                counts[split] += 1

                manifest.append({
                    "image_path": str(destination.relative_to(ROOT)),
                    "country": country,
                    "class_name": class_dir.name,
                    "split": split,
                    "source_file": str(source.relative_to(ROOT)),
                })

MANIFEST.parent.mkdir(parents=True, exist_ok=True)

with MANIFEST.open("w", newline="", encoding="utf-8") as file:
    writer = csv.DictWriter(
        file,
        fieldnames=[
            "image_path",
            "country",
            "class_name",
            "split",
            "source_file",
        ],
    )
    writer.writeheader()
    writer.writerows(manifest)

print("\n=== MEDCHECK DATASET REPORT ===")
print("Training images:", counts["train"])
print("Validation images:", counts["validation"])
print("Testing images:", counts["test"])
print("Total:", sum(counts.values()))
print("Manifest:", MANIFEST)
print("\nDataset preparation complete.")
