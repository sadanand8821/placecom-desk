import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import pandas as pd

from placecom.agents import job_lister, matcher
from placecom.db import init_db
from placecom.tools.crustdata import Crustdata

pd.set_option("display.width", 220)
pd.set_option("display.max_colwidth", 45)

TOP_N = int(sys.argv[1]) if len(sys.argv) > 1 else 10
CREDIT_CAP = 15.0

init_db()
profile = matcher.load_profile()["profile"]
ranked = matcher.rank(profile).head(TOP_N)
ids = [int(c) for c in ranked["company_id"]]
expected = int(ranked["relevant"].sum())

print(f"Fetching listings for your top {TOP_N} companies:")
for _, r in ranked.iterrows():
    print(f"  {r['company']}  ({r['relevant']} relevant)")
print(f"\nAbout {expected} listings at 0.03 each = ~{expected * 0.03:.1f} credits.")
print(f"Hard cap: {CREDIT_CAP} credits.")

if input("\nProceed? [y/N] ").strip().lower() != "y":
    sys.exit("Cancelled. Nothing spent.")

client = Crustdata()
result = job_lister.run(ids, client=client, credit_cap=CREDIT_CAP)

print(f"\nAdded {result['added']}, updated {result['updated']}, "
      f"closed {result['closed']}. Credits: {result['credits']}.")
for e in result["errors"]:
    print("  error:", e)
if result["stopped_early"]:
    print("  stopped early, so nothing was marked closed this run")

df = job_lister.report(ids)
if df.empty:
    print("\nNo listings stored.")
else:
    print(f"\n{len(df)} open listings:")
    print(df[["company", "title", "role_family", "city"]].to_string(index=False))
    out = ROOT / "data" / "me" / "job_listings.csv"
    df.to_csv(out, index=False)
    print(f"\nSaved to {out}")