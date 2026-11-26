"""Fetches listings for each student's top companies, using their own role terms."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import pandas as pd

from placecom import students
from placecom.agents import job_lister, matcher
from placecom.db import init_db
from placecom.roles import cohort_terms, student_families
from placecom.tools.crustdata import Crustdata

pd.set_option("display.width", 200)

TOP_N = int(sys.argv[1]) if len(sys.argv) > 1 else 30
CREDIT_CAP = float(sys.argv[2]) if len(sys.argv) > 2 else 25.0

init_db()
roster = students.listing()
terms = cohort_terms()

targets: dict[int, set] = {}
for row in roster.itertuples():
    profile = students.get(row.student_id)["profile"]
    ranked = matcher.rank(profile, student_id=row.student_id).head(TOP_N)
    fams = [f for f in student_families(row.student_id) if f in terms]
    print(f"{row.full_name}: top {len(ranked)} companies, {len(fams)} role terms")
    for cid in ranked["company_id"]:
        targets.setdefault(int(cid), set()).update(fams)

families = sorted({f for fams in targets.values() for f in fams})
print(f"\n{len(targets)} companies across the cohort, {len(families)} role terms.")
print(f"Hard cap: {CREDIT_CAP} credits, at 0.03 per listing.")
if input("\nProceed? [y/N] ").strip().lower() != "y":
    sys.exit("Cancelled. Nothing spent.")

client = Crustdata()
result = job_lister.run(list(targets), families=families,
                        client=client, credit_cap=CREDIT_CAP)
print(f"\nAdded {result['added']}, updated {result['updated']}, "
      f"closed {result['closed']}. Credits: {result['credits']}.")
for e in result["errors"]:
    print("  error:", e)
if result["stopped_early"]:
    print("  stopped at the cap, so nothing was marked closed")

df = job_lister.report()
print(f"\n{len(df)} open listings across {df['company'].nunique()} companies."
      if not df.empty else "\nNo listings stored.")
