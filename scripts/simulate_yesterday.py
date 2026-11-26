"""Mock only: writes a fake 'yesterday' snapshot with lower counts at a few companies,
so the company pipeline has hiring changes to detect."""
import os
import sys
from datetime import timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
if os.environ.get("RUN_MODE") != "mock":
    sys.exit("Mock only. Run as: RUN_MODE=mock python scripts/simulate_yesterday.py")

from sqlalchemy import delete, func, insert, select

from placecom.config import DATABASE_URL
from placecom.db import companies, engine, hiring_snapshots

if "mock" not in DATABASE_URL:
    sys.exit("Not on the mock database. Stopping.")

with engine.connect() as conn:
    today = conn.execute(select(func.max(hiring_snapshots.c.checked_on))).scalar()
    rows = conn.execute(select(hiring_snapshots).where(
        hiring_snapshots.c.checked_on == today,
        hiring_snapshots.c.role_family != "all_roles")).mappings().all()
    names = dict(conn.execute(select(companies.c.company_id, companies.c.name)).all())
yesterday = today - timedelta(days=1)

# Three busy (company, term) pairs "surge" from a third of today's count, one smaller
# pair "starts hiring" from zero. Everything else is unchanged.
ranked = sorted(rows, key=lambda r: r["postings"], reverse=True)
changed = {(r["company_id"], r["role_family"]): r["postings"] // 3
           for r in [r for r in ranked if r["postings"] >= 6][:3]}
changed.update({(r["company_id"], r["role_family"]): 0
                for r in [r for r in ranked if 2 <= r["postings"] < 6][:1]})

families = {r["role_family"] for r in rows}
with engine.begin() as conn:
    conn.execute(delete(hiring_snapshots).where(
        hiring_snapshots.c.checked_on == yesterday,
        hiring_snapshots.c.role_family.in_(families)))
    conn.execute(insert(hiring_snapshots), [
        {"company_id": r["company_id"], "role_family": r["role_family"],
         "window_days": r["window_days"], "checked_on": yesterday,
         "postings": changed.get((r["company_id"], r["role_family"]), r["postings"])}
        for r in rows])

print(f"Wrote a simulated snapshot for {yesterday}. Planted changes:")
for (cid, fam), prev in changed.items():
    cur = next(r["postings"] for r in rows
               if r["company_id"] == cid and r["role_family"] == fam)
    print(f"  {names.get(cid, cid)} [{fam}]: {prev} -> {cur}")
