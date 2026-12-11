import sqlite3
import xml.etree.ElementTree as ET
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
XML = BASE / "data/uk_medicines/f_amp2_3051126.xml"
DB = BASE / "data/uk_medicines.db"

con = sqlite3.connect(DB)

con.execute("""
CREATE TABLE IF NOT EXISTS amp_vmp_links (
    apid TEXT PRIMARY KEY,
    vpid TEXT NOT NULL
)
""")

count = 0

for event, elem in ET.iterparse(XML, events=("end",)):
    if elem.tag == "AMP":
        fields = {
            child.tag: (child.text or "").strip()
            for child in elem
        }

        apid = fields.get("APID")
        vpid = fields.get("VPID")

        if apid and vpid:
            con.execute(
                "INSERT OR REPLACE INTO amp_vmp_links VALUES (?, ?)",
                (apid, vpid)
            )
            count += 1

        elem.clear()

con.commit()
con.close()

print(f"AMP-to-VMP links imported: {count}")