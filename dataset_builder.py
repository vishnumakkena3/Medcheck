
import json
import re
import time
from datetime import datetime, timezone
from pathlib import Path

import requests

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
OUTPUT_FILE = DATA_DIR / "medicines.json"

SEARCH_TERMS = [
    "paracetamol",
    "acetaminophen",
    "ibuprofen",
    "amoxicillin",
    "aspirin",
    "cetirizine",
    "metformin",
    "omeprazole",
]

OPENFDA_URL = "https://api.fda.gov/drug/label.json"
DAILYMED_URL = (
    "https://dailymed.nlm.nih.gov/dailymed/services/v2/drugnames.json"
)

session = requests.Session()
session.headers.update({"User-Agent": "MedCheck-Research-Prototype/0.1"})


def normalise(value):
    value = str(value or "").lower()
    value = re.sub(r"[^a-z0-9]+", " ", value)
    return re.sub(r"\s+", " ", value).strip()


def text_value(value):
    if isinstance(value, list):
        return "\n".join(str(item) for item in value if item)
    return str(value or "").strip()


def get_first(data, *keys):
    for key in keys:
        value = data.get(key)
        if value:
            return text_value(value)
    return ""


def get_openfda_records(term):
    records = []

    for field in ("openfda.brand_name", "openfda.generic_name"):
        params = {
            "search": f'{field}:"{term}"',
            "limit": 10,
        }

        try:
            response = session.get(
                OPENFDA_URL, params=params, timeout=20
            )

            if response.status_code == 404:
                continue

            response.raise_for_status()

            for label in response.json().get("results", []):
                info = label.get("openfda") or {}
                product_id = get_first(
                    info, "product_ndc", "spl_set_id", "spl_id"
                )

                brand = get_first(info, "brand_name")
                generic = get_first(info, "generic_name")

                records.append({
                    "record_id": (
                        f"openfda:{product_id}"
                        if product_id
                        else "openfda:"
                        + normalise(brand or generic or term)
                    ),
                    "brand_name": brand,
                    "generic_name": generic,
                    "manufacturer": get_first(
                        info, "manufacturer_name"
                    ),
                    "strength": "",
                    "dosage_form": get_first(info, "dosage_form"),
                    "ingredients": info.get("substance_name", []),
                    "product_identifiers": {
                        "product_ndc": get_first(info, "product_ndc"),
                        "rxcui": get_first(info, "rxcui"),
                        "spl_set_id": get_first(info, "spl_set_id"),
                    },
                    "indications": text_value(
                        label.get("indications_and_usage")
                    ),
                    "warnings": text_value(label.get("warnings")),
                    "contraindications": text_value(
                        label.get("contraindications")
                    ),
                    "adverse_reactions": text_value(
                        label.get("adverse_reactions")
                    ),
                    "source": "openFDA",
                    "source_url": (
                        "https://open.fda.gov/apis/drug/label/"
                    ),
                    "source_region": "United States",
                    "search_term": term,
                    "retrieved_at": datetime.now(
                        timezone.utc
                    ).isoformat(),
                })

        except (requests.RequestException, ValueError) as exc:
            print(f"openFDA error for {term}: {exc}")

        time.sleep(0.2)

    return records


def get_dailymed_names(term):
    records = []

    try:
        response = session.get(
            DAILYMED_URL,
            params={
                "drug_name": term,
                "name_type": "both",
                "pagesize": 100,
                "page": 1,
            },
            timeout=20,
        )
        response.raise_for_status()
        payload = response.json()

        columns = payload.get("COLUMNS", [])
        rows = payload.get("DATA", [])

        for row in rows:
            if isinstance(row, dict):
                item = row
            elif isinstance(row, list):
                item = dict(zip(columns, row))
            else:
                continue

            name = get_first(
                item, "drug_name", "DRUG_NAME", "name", "NAME"
            )

            if not name:
                continue

            records.append({
                "record_id": "dailymed:" + normalise(name),
                "brand_name": name,
                "generic_name": "",
                "manufacturer": "",
                "strength": "",
                "dosage_form": "",
                "ingredients": [],
                "product_identifiers": {},
                "indications": "",
                "warnings": "",
                "contraindications": "",
                "adverse_reactions": "",
                "source": "DailyMed",
                "source_url": response.url,
                "source_region": "United States",
                "search_term": term,
                "retrieved_at": datetime.now(
                    timezone.utc
                ).isoformat(),
                "record_type": "drug_name_only",
            })

    except (requests.RequestException, ValueError) as exc:
        print(f"DailyMed error for {term}: {exc}")

    return records


def main():
    DATA_DIR.mkdir(parents=True, exist_ok=True)

    existing = []

    if OUTPUT_FILE.exists():
        try:
            existing = json.loads(
                OUTPUT_FILE.read_text(encoding="utf-8")
            )
        except (OSError, json.JSONDecodeError):
            print("Existing dataset could not be read; starting fresh.")

    merged = {
        item["record_id"]: item
        for item in existing
        if isinstance(item, dict) and item.get("record_id")
    }

    for term in SEARCH_TERMS:
        print(f"\nSearching: {term}")

        results = (
            get_openfda_records(term)
            + get_dailymed_names(term)
        )

        print(f"Records retrieved: {len(results)}")

        for record in results:
            key = record["record_id"]

            if key not in merged:
                merged[key] = record
            else:
                # Keep existing populated fields and fill blanks.
                for field, value in record.items():
                    if merged[key].get(field) in ("", None, [], {}):
                        if value not in ("", None, [], {}):
                            merged[key][field] = value

    OUTPUT_FILE.write_text(
        json.dumps(
            list(merged.values()),
            indent=2,
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    print("\nDataset import complete.")
    print(f"Total records: {len(merged)}")
    print(f"Saved to: {OUTPUT_FILE}")
    print("Coverage: initial US-focused source layer only.")


if __name__ == "__main__":
    main()
