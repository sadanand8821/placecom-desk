"""Reads open business and case competitions from Unstop. Free: no model, no credits."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pandas as pd

from placecom import casecomps
from placecom.activity import Run, feed
from placecom.agents import unstop_reader

run = Run("unstop", mode="cheap", llm_calls=0, tokens=0, credits=0.0, steps=10)
try:
    print("Reading Unstop (about a minute, with polite pauses)...", flush=True)
    print("Summary:", unstop_reader.run(run))
except Exception as e:
    print(f"Failed: {type(e).__name__}: {e}")
print("Status:", run.finish())
print(feed(run_id=run.run_id)[["agent", "event", "message"]].to_string(index=False))

df = casecomps.listing()
df = df[(df["status"] == "open") & df["url"].str.contains("unstop.com")].sort_values("deadline")
print(f"\nOpen competitions from Unstop: {len(df)}. The next 12 to close:")
for r in df.head(12).itertuples():
    ppo = {"ppo": "PPO", "ppi": "PPI", "ppo_or_ppi": "PPO/PPI"}.get(r.ppo_status, "")
    print(f"  {r.deadline}  {ppo:<8} {r.name}  ({r.organiser})")
