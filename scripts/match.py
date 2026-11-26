import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import pandas as pd

from placecom.agents import matcher

pd.set_option("display.width", 200)

saved = matcher.load_profile()
profile = saved["profile"]
print(f"Profile: {profile['full_name']} — {profile['primary_function']}")

ranked = matcher.rank(profile)
print(f"Hiring data from {ranked.attrs['day']}, {len(ranked)} companies.\n")

cols = ["company", "group", "score", "role_demand_pts", "role_focus_pts",
        "industry_fit_pts", "activity_pts", "relevant", "total_postings"]
print(ranked[cols].head(15).to_string(index=False))

print("\nWriting explanations for the top 10.")
explained = matcher.explain(ranked, profile, top=10)
for _, r in explained.iterrows():
    print(f"\n{r['score']:>5}  {r['company']}")
    print(f"       {r['why']}")

out = ROOT / "data" / "me" / "company_ranking.csv"
ranked.to_csv(out, index=False)
print(f"\nFull ranking saved to {out}")