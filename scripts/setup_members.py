import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from placecom import pipeline
from placecom.db import init_db

init_db()

if len(sys.argv) > 1:
    for name in sys.argv[1:]:
        pipeline.add_member(name)
        print(f"Added {name}")
else:
    print("Usage: python scripts/setup_members.py \"Name One\" \"Name Two\"")

moved = pipeline.import_alumni_as_contacts()
if moved:
    print(f"Imported {moved} alumni as contacts.")

df = pipeline.member_list()
print(f"\n{len(df)} members:")
print(df[["member_id", "name", "role"]].to_string(index=False) if not df.empty else "none")