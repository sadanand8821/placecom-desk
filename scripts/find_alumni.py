import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import pandas as pd

from placecom.agents import alumni_finder, matcher
from placecom.db import init_db
from placecom.tools.crustdata import Crustdata

pd.set_option("display.width", 220)
pd.set_option("display.max_colwidth", 60)

TOP_N = int(sys.argv[1]) if len(sys.argv) > 1 else 5
PER_COMPANY = 25
CREDIT_CAP = 20.0

init_db()
profile = matcher.load_profile()["profile"]
ranked = matcher.rank(profile).head(TOP_N)

print(f"Searching MDI alumni at your top {TOP_N} companies:")
for _, r in ranked.iterrows():
    print(f"  {r['company']}")
worst = TOP_N * PER_COMPANY * 0.13
print(f"\nWorst case: {TOP_N} x {PER_COMPANY} results x ~0.13 = ~{worst:.1f} credits.")
print(f"Hard cap: {CREDIT_CAP} credits. Usually far less, since few firms have 25.")

if input("\nProceed? [y/N] ").strip().lower() != "y":
    sys.exit("Cancelled. Nothing spent.")

client = Crustdata()
result = alumni_finder.run(
    [int(c) for c in ranked["company_id"]], profile["primary_function"],
    client=client, per_company=PER_COMPANY, credit_cap=CREDIT_CAP)

print(f"\nAlumni saved: {result['found']}. Credits used: {result['credits']}.")
for e in result["errors"]:
    print("  error:", e)
if result["skipped"]:
    print("  skipped (cap reached):", ", ".join(result["skipped"]))

df = alumni_finder.report([int(c) for c in ranked["company_id"]])
if df.empty:
    print("\nNo alumni found. If every company returned zero, the response shape "
          "may differ from what the parser expects.")
else:
    print("\nAlumni by company, warmest first:")
    print(df.to_string(index=False))
    out = ROOT / "data" / "me" / "alumni.csv"
    df.to_csv(out, index=False)
    print(f"\nSaved to {out}")