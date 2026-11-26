"""Mock only: copies today's saved rankings into a fake 'yesterday', shuffled and with a
few items removed, so the 'What changed' tab has changes to show."""
import os
import random
import sys
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
if os.environ.get("RUN_MODE") != "mock":
    sys.exit("Mock only. Run as: RUN_MODE=mock python scripts/simulate_ranking_history.py")

from sqlalchemy import delete, insert, select

from placecom.config import DATABASE_URL
from placecom.db import engine
from placecom.rankings import student_rankings

if "mock" not in DATABASE_URL:
    sys.exit("Not on the mock database. Stopping.")

today, yesterday = date.today(), date.today() - timedelta(days=1)
rng = random.Random(7)
with engine.begin() as conn:
    conn.execute(delete(student_rankings).where(student_rankings.c.ranked_on == yesterday))
    rows = conn.execute(select(student_rankings).where(
        student_rankings.c.ranked_on == today)).mappings().all()
    groups = {}
    for r in rows:
        groups.setdefault((r["student_id"], r["kind"]), []).append(dict(r))
    for (sid, kind), items in groups.items():
        rng.shuffle(items)
        kept = items[:-3] if len(items) > 5 else items
        conn.execute(insert(student_rankings), [
            {k: v for k, v in it.items() if k != "id"} | {"ranked_on": yesterday,
                                                          "rank": n + 1}
            for n, it in enumerate(kept)])
        print(f"  {sid} {kind}: fake yesterday with {len(kept)} of {len(items)} items")
