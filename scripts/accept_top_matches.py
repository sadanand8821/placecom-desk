"""Adds the top match for companies flagged as ambiguous, with a confirmation each."""
import csv
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from sqlalchemy import insert, select

from placecom.db import companies, engine, init_db
from placecom.tools.crustdata import Crustdata, CrustdataError

REVIEW = ROOT / "data" / "needs_review.csv"
SKIP = {"meesho.com"}          # genuinely ambiguous, handle by hand

init_db()
rows = [r for r in csv.DictReader(open(REVIEW, newline=""))
        if int(r["candidates"] or 0) > 1 and r["domain"] not in SKIP]
print(f"{len(rows)} to confirm. The lookup is repeated, so about "
      f"{len(rows) * 0.2:.0f} credits.")
if input("Proceed? [y/N] ").strip().lower() != "y":
    sys.exit("Cancelled.")

client = Crustdata()
added = 0
for row in rows:
    domain = row["domain"]
    try:
        matches = client.identify([domain]).get(domain, [])
    except CrustdataError as e:
        print(f"  {row['name']}: {str(e)[:120]}")
        continue
    if not matches:
        continue
    print(f"\n{row['name']} ({domain}):")
    for i, m in enumerate(matches[:5]):
        print(f"   {i}: {m['name']}  ·  {m.get('headcount_range') or 'size unknown'}")
    choice = input("   Which one? [0 = first, s = skip] ").strip().lower() or "0"
    if choice == "s" or not choice.isdigit() or int(choice) >= len(matches):
        continue
    m = matches[int(choice)]
    with engine.begin() as conn:
        if conn.execute(select(companies.c.company_id).where(
                companies.c.company_id == m["crustdata_company_id"])).first():
            print("   already tracked")
            continue
        conn.execute(insert(companies).values(
            company_id=m["crustdata_company_id"], name=row["name"],
            domain=domain, grp=row["group"]))
        added += 1
        print(f"   added {m['name']}")

print(f"\nAdded {added}. Credits used: {client.credits_used()}.")
