
import sqlite3
import xml.etree.ElementTree as ET
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
XML_DIR = BASE_DIR / "data" / "uk_medicines"
DB_FILE = BASE_DIR / "data" / "uk_medicines.db"

VMP_FILE = XML_DIR / "f_vmp2_3051126.xml"
INGREDIENT_FILE = XML_DIR / "f_ingredient2_3051126.xml"


def tag_name(element):
    return element.tag.split("}")[-1]


def get_fields(element):
    return {
        tag_name(child): (child.text or "").strip()
        for child in element
    }


def main():
    connection = sqlite3.connect(DB_FILE)

    try:
        connection.execute("""
            CREATE TABLE IF NOT EXISTS ingredients (
                isid TEXT PRIMARY KEY,
                name TEXT NOT NULL
            )
        """)

        connection.execute("""
            CREATE TABLE IF NOT EXISTS medicine_ingredients (
                id INTEGER PRIMARY KEY,
                vpid TEXT NOT NULL,
                isid TEXT NOT NULL,
                basis_strength_code TEXT,
                strength_numerator_value TEXT,
                strength_numerator_unit_code TEXT,
                strength_denominator_value TEXT,
                strength_denominator_unit_code TEXT,
                UNIQUE (
                    vpid, isid, strength_numerator_value,
                    strength_numerator_unit_code
                )
            )
        """)

        print("Reading ingredient records...")

        ingredient_root = ET.parse(INGREDIENT_FILE).getroot()
        ingredients = {}

        for element in ingredient_root.iter():
            if tag_name(element) == "ING":
                fields = get_fields(element)

                if fields.get("ISID") and fields.get("NM"):
                    ingredients[fields["ISID"]] = fields["NM"]

        connection.executemany("""
            INSERT OR REPLACE INTO ingredients (isid, name)
            VALUES (?, ?)
        """, ingredients.items())

        print(f"Ingredients loaded: {len(ingredients)}")

        print("Reading VPI relationships...")

        vmp_root = ET.parse(VMP_FILE).getroot()
        relationships = []

        for element in vmp_root.iter():
            if tag_name(element) != "VPI":
                continue

            fields = get_fields(element)

            vpid = fields.get("VPID")
            isid = fields.get("ISID")

            if not vpid or not isid:
                continue

            relationships.append((
                vpid,
                isid,
                fields.get("BASIS_STRNTCD"),
                fields.get("STRNT_NMRTR_VAL"),
                fields.get("STRNT_NMRTR_UOMCD"),
                fields.get("STRNT_DNMTR_VAL"),
                fields.get("STRNT_DNMTR_UOMCD")
            ))

        connection.executemany("""
            INSERT OR IGNORE INTO medicine_ingredients (
                vpid,
                isid,
                basis_strength_code,
                strength_numerator_value,
                strength_numerator_unit_code,
                strength_denominator_value,
                strength_denominator_unit_code
            )
            VALUES (?, ?, ?, ?, ?, ?, ?)
        """, relationships)

        connection.commit()

        print(f"Relationships found: {len(relationships)}")

        print("\nChecking Paracetamol 500mg tablets:")

        results = connection.execute("""
            SELECT
                m.name,
                m.record_id,
                i.name,
                mi.strength_numerator_value,
                mi.strength_numerator_unit_code
            FROM medicines m
            JOIN medicine_ingredients mi
                ON m.record_id = mi.vpid
            JOIN ingredients i
                ON mi.isid = i.isid
            WHERE m.record_id = ?
        """, ("42109611000001109",)).fetchall()

        for result in results:
            print(result)

        if not results:
            print("No matching ingredient relationship found.")

    finally:
        connection.close()


if __name__ == "__main__":
    main()
