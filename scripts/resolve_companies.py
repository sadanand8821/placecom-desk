import csv
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from sqlalchemy import insert, select

from placecom.db import companies, engine, init_db
from placecom.tools.crustdata import Crustdata, CrustdataError

SRC = ROOT / "data" / "companies_mdi.csv"
REVIEW = ROOT / "data" / "needs_review.csv"
BATCH = 25
CREDIT_CAP = float(sys.argv[1]) if len(sys.argv) > 1 else 10.0

init_db()
rows = list(csv.DictReader(open(SRC, newline="")))
with engine.connect() as conn:
    known = {d for (d,) in conn.execute(
        select(companies.c.domain).where(companies.c.domain.isnot(None))).all()}

todo = [r for r in rows if r["domain"].strip().lower() not in known]
print(f"{len(rows)} in the file, {len(known)} already tracked, {len(todo)} to resolve.")
print(f"Roughly 0.2 credits each, so about {len(todo) * 0.2:.0f} credits in total.")
print(f"This run stops at {CREDIT_CAP} credits. Pass a number to raise it.")
if not todo:
    sys.exit("Nothing to do.")
if input("\nProceed? [y/N] ").strip().lower() != "y":
    sys.exit("Cancelled. Nothing spent.")

client = Crustdata()
added, review, missing = 0, [], []

for i in range(0, len(todo), BATCH):
    if client.credits_used() >= CREDIT_CAP:
        print(f"\nStopped at the {CREDIT_CAP} credit cap. "
              f"{len(todo) - i} companies left for next time.")
        break
    chunk = todo[i:i + BATCH]
    by_domain = {r["domain"].strip().lower(): r for r in chunk}
    try:
        found = client.identify(list(by_domain))
    except CrustdataError as e:
        print(f"  batch failed: {str(e)[:150]}")
        continue

    for domain, row in by_domain.items():
        matches = found.get(domain, [])
        if not matches:
            missing.append(row)
            continue
        if len(matches) > 1:
            review.append({**row, "candidates": len(matches),
                           "top_match": matches[0]["name"]})
            continue
        m = matches[0]
        with engine.begin() as conn:
            exists = conn.execute(select(companies.c.company_id).where(
                companies.c.company_id == m["crustdata_company_id"])).first()
            if exists:
                continue
            conn.execute(insert(companies).values(
                company_id=m["crustdata_company_id"], name=row["name"],
                domain=domain, grp=row["group"]))
            added += 1
    print(f"  {i + len(chunk)}/{len(todo)} checked, {added} added, "
          f"{client.credits_used()} credits")

print(f"\nAdded {added}. Needs review: {len(review)}. No match: {len(missing)}.")
if review or missing:
    with open(REVIEW, "w", newline="") as f:
        w = csv.DictWriter(f, ["group", "name", "domain", "candidates", "top_match"])
        w.writeheader()
        for r in review:
            w.writerow(r)
        for r in missing:
            w.writerow({**r, "candidates": 0, "top_match": ""})
    print(f"Written to {REVIEW} for manual checking.")

with engine.connect() as conn:
    total = conn.execute(select(companies.c.company_id)).all()
print(f"{len(total)} companies now tracked.")
