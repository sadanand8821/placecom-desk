"""Finds programmes from companies' job postings in India. Counts are free; reading one
posting per new programme costs about 0.03 credits, under a cap."""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from placecom import programmes
from placecom.activity import Run, feed
from placecom.agents import programme_finder
from placecom.clients import get_crustdata

ap = argparse.ArgumentParser()
ap.add_argument("--max-credits", type=float, default=3.0)
args = ap.parse_args()

run = Run("programme_finder", mode="full", llm_calls=0, tokens=0, credits=args.max_credits, steps=10)
cd = get_crustdata(run.budget)
try:
    print("Counting programme postings, then reading new ones (a few minutes)...", flush=True)
    print("Summary:", programme_finder.run(run, cd))
except Exception as e:
    print(f"Failed: {type(e).__name__}: {e}")
print("Status:", run.finish())
print("Budget:", run.budget.summary())
print(feed(run_id=run.run_id)[["agent", "event", "message"]].to_string(index=False))

df = programmes.listing()
df = df[df["source_query"] == "crustdata"].sort_values("window_open", ascending=False)
print(f"\nProgrammes from job postings: {len(df)}. The 15 most recent:")
for r in df.head(15).itertuples():
    lo, hi = r.experience_min, r.experience_max
    has_lo, has_hi = lo == lo and lo is not None, hi == hi and hi is not None
    exp = (f"{int(lo)}-{int(hi)} yrs" if has_lo and has_hi else f"{int(lo)}+ yrs" if has_lo
           else f"up to {int(hi)} yrs" if has_hi else "")
    print(f"  {r.window_open}  {r.company:<28} {r.name[:55]:<55} {exp}")
