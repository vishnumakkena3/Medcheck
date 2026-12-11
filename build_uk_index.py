
import json
import sqlite3
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
JSON_FILE = BASE_DIR / "data" / "uk_medicines.json"
DB_FILE = BASE_DIR / "data" / "uk_medicines.db"


def build_index():
    if not JSON_FILE.exists():
        raise FileNotFoundError(f"Dataset not found: {JSON_FILE}")

    print("Loading NHS medicine dataset...")

    with JSON_FILE.open("r", encoding="utf-8") as file:
        records = json.load(file)

    print(f"Records loaded: {len(records):,}")

    if not records:
        raise ValueError("The NHS medicine dataset is empty.")

    connection = sqlite3.connect(DB_FILE)

    try:
        cursor = connection.cursor()

        cursor.execute("DROP TABLE IF EXISTS medicines_fts")
        cursor.execute("DROP TABLE IF EXISTS medicines")

        cursor.execute("""
            CREATE TABLE medicines (
                id INTEGER PRIMARY KEY,
                record_id TEXT UNIQUE,
                name TEXT NOT NULL,
                record_type TEXT,
                source TEXT,
                source_region TEXT
            )
        """)

        cursor.execute("""
            CREATE VIRTUAL TABLE medicines_fts
            USING fts5(
                name,
                content='medicines',
                content_rowid='id'
            )
        """)

        print("Creating medicine records...")

        batch = []

        for record in records:
            name = str(record.get("name") or "").strip()

            if not name:
                continue

            batch.append((
                str(record.get("record_id") or ""),
                name,
                record.get("record_type"),
                record.get("source"),
                record.get("source_region")
            ))

            if len(batch) >= 5000:
                cursor.executemany("""
                    INSERT OR REPLACE INTO medicines
                    (record_id, name, record_type, source, source_region)
                    VALUES (?, ?, ?, ?, ?)
                """, batch)

                batch.clear()

        if batch:
            cursor.executemany("""
                INSERT OR REPLACE INTO medicines
                (record_id, name, record_type, source, source_region)
                VALUES (?, ?, ?, ?, ?)
            """, batch)

        connection.commit()

        print("Building full-text search index...")

        cursor.execute("""
            INSERT INTO medicines_fts(rowid, name)
            SELECT id, name FROM medicines
        """)

        connection.commit()

        count = cursor.execute(
            "SELECT COUNT(*) FROM medicines"
        ).fetchone()[0]

        print("\nUK medicine index created successfully!")
        print(f"Indexed records: {count:,}")
        print(f"Database location: {DB_FILE}")

        print("\nSample records:")

        samples = cursor.execute("""
            SELECT record_id, name, record_type
            FROM medicines
            LIMIT 5
        """).fetchall()

        for sample in samples:
            print(sample)

    finally:
        connection.close()


if __name__ == "__main__":
    build_index()
