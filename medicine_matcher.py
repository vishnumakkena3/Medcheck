
import json
import re
import sys
from difflib import SequenceMatcher
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent

DATASET_FILES = [
    BASE_DIR / "data" / "medicines.json",
    BASE_DIR / "data" / "uk_medicines.json",
]

MIN_MATCH_SCORE = 0.80
MAX_RESULTS = 5


def normalise(text):
    text = str(text or "").lower()
    text = text.replace("®", " ").replace("™", " ")
    text = re.sub(r"[^a-z0-9]+", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def tokens(text):
    return normalise(text).split()


def load_dataset():
    records = []

    for dataset_file in DATASET_FILES:
        if not dataset_file.exists():
            print(f"Dataset not found, skipping: {dataset_file.name}")
            continue

        with dataset_file.open("r", encoding="utf-8") as file:
            data = json.load(file)

        if not isinstance(data, list):
            raise ValueError(
                f"{dataset_file.name} must contain a JSON list."
            )

        records.extend(data)
        print(
            f"Loaded {len(data):,} records from "
            f"{dataset_file.name}"
        )

    if not records:
        raise FileNotFoundError("No medicine datasets were found.")

    return records


def get_candidate_names(record):
    """Extract medicine names from both dataset formats."""
    names = []

    fields = (
        "brand_name",
        "generic_name",
        "name",
        "NM",
        "medicine_name",
        "product_name",
    )

    for field in fields:
        value = record.get(field)

        if isinstance(value, str) and value.strip():
            names.append((field, value.strip()))

    ingredients = record.get("ingredients", [])

    if isinstance(ingredients, list):
        for ingredient in ingredients:
            if isinstance(ingredient, str) and ingredient.strip():
                names.append(("ingredient", ingredient.strip()))

    elif isinstance(ingredients, str) and ingredients.strip():
        names.append(("ingredient", ingredients.strip()))

    unique = {}

    for field, name in names:
        key = normalise(name)

        if key:
            unique.setdefault(key, (field, name))

    return list(unique.values())


def compare_name(name, query_tokens):
    name_tokens = tokens(name)

    if not name_tokens or not query_tokens:
        return 0.0, "No name evidence"

    query = " ".join(query_tokens)
    candidate = " ".join(name_tokens)

    # Exact complete medicine name.
    if re.search(
        r"(?<![a-z0-9])"
        + re.escape(candidate)
        + r"(?![a-z0-9])",
        query,
    ):
        return 1.0, f'Exact name phrase: "{name}"'

    # Every medicine-name token must have supporting OCR evidence.
    for name_token in name_tokens:
        if name_token in query_tokens:
            continue

        if len(name_token) < 5:
            return 0.0, "Full name not supported by OCR"

        best_similarity = max(
            (
                SequenceMatcher(
                    None, name_token, query_token
                ).ratio()
                for query_token in query_tokens
            ),
            default=0.0,
        )

        if best_similarity < 0.88:
            return 0.0, "Full name not supported by OCR"

    return 0.88, f'Name tokens matched: "{name}"'


def match_medicines(ocr_text, limit=MAX_RESULTS):
    records = load_dataset()
    query_tokens = tokens(ocr_text)

    if not query_tokens:
        return {
            "status": "insufficient_text",
            "message": "No readable medicine text was provided.",
            "matches": [],
        }

    results = []

    for record in records:
        best_score = 0.0
        best_evidence = ""
        best_field = ""

        for field, name in get_candidate_names(record):
            score, evidence = compare_name(name, query_tokens)

            if score > best_score:
                best_score = score
                best_evidence = evidence
                best_field = field

            if best_score == 1.0:
                break

        if best_score < MIN_MATCH_SCORE:
            continue

        results.append({
            "record_id": record.get("record_id", ""),
            "brand_name": record.get("brand_name", ""),
            "generic_name": record.get("generic_name", ""),
            "name": record.get("name", record.get("NM", "")),
            "manufacturer": record.get("manufacturer", ""),
            "source": record.get("source", ""),
            "source_region": record.get("source_region", ""),
            "source_url": record.get("source_url", ""),
            "record_type": record.get("record_type", "label_record"),
            "matched_field": best_field,
            "score": round(best_score, 3),
            "evidence": [best_evidence],
        })

    results.sort(
        key=lambda item: (
            item["score"],
            item["matched_field"] in ("brand_name", "name", "NM"),
            bool(item["generic_name"]),
        ),
        reverse=True,
    )

    # Remove duplicate records with the same source and medicine name.
    unique_results = []
    seen = set()

    for item in results:
        identity = (
            item["source"],
            normalise(
                item["name"]
                or item["brand_name"]
                or item["generic_name"]
            ),
        )

        if identity not in seen:
            seen.add(identity)
            unique_results.append(item)

    unique_results = unique_results[:max(1, min(limit, 10))]

    if not unique_results:
        return {
            "status": "unconfirmed",
            "message": (
                "No medicine name in the available datasets matched "
                "the extracted text. This does not mean the medicine "
                "is unknown worldwide. Try a clearer photograph."
            ),
            "matches": [],
        }

    return {
        "status": "candidate_found",
        "message": (
            "Possible medicine name matches found. Verify the "
            "active ingredient, strength, formulation and country. "
            "This result is not proof of medicine authenticity."
        ),
        "matches": unique_results,
    }


def main():
    if len(sys.argv) > 1:
        ocr_text = " ".join(sys.argv[1:])
    else:
        print("Enter text extracted from the medicine package:")
        ocr_text = input("> ")

    try:
        result = match_medicines(ocr_text)
        print(json.dumps(result, indent=2, ensure_ascii=False))

    except (OSError, ValueError, json.JSONDecodeError) as error:
        print(f"Matching error: {error}")
        raise SystemExit(1)


if __name__ == "__main__":
    main()

