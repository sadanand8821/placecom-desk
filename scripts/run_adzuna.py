"""Reads matching jobs from Adzuna for the cohort's search terms. Free (developer key)."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import placecom.config  # noqa: F401  (loads .env)
from placecom.activity import Run, feed
from placecom.agents import adzuna_reader

run = Run("adzuna", mode="cheap", llm_calls=0, tokens=0, credits=0.0, steps=10)
try:
    print("Searching Adzuna for each search term...", flush=True)
    print("Summary:", adzuna_reader.run(run))
except Exception as e:
    print(f"Failed: {type(e).__name__}: {e}")
print("Status:", run.finish())
print(feed(run_id=run.run_id)[["agent", "event", "message"]].to_string(index=False))
