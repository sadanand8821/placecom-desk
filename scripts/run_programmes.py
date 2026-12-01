"""Searches for off-campus programmes under a hard budget.
  RUN_MODE=full python scripts/run_programmes.py
  RUN_MODE=full python scripts/run_programmes.py --query "leadership programmes for experienced MBAs"
"""
import argparse
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

MODE = os.environ.get("RUN_MODE")
if MODE not in ("mock", "cheap", "full"):
    sys.exit("Set the mode, e.g.: RUN_MODE=full python scripts/run_programmes.py")

import pandas as pd

from placecom import programmes
from placecom.activity import Run, feed
from placecom.agents import programme_scout
from placecom.budget import BudgetExceeded
from placecom.clients import get_llm
from placecom.graphs.scout import build_scout_graph

pd.set_option("display.width", 220)
pd.set_option("display.max_colwidth", 110)

ap = argparse.ArgumentParser()
ap.add_argument("--query")
ap.add_argument("--queries", type=int, default=1)
ap.add_argument("--verify", type=int, default=2)
ap.add_argument("--max-tokens", type=int, default=75000)
args = ap.parse_args()

n = 1 if args.query else args.queries
run = Run("programmes", mode=MODE, tokens=args.max_tokens, llm_calls=n + args.verify + 3)
print("Limits:", run.budget.limits)
try:
    final = build_scout_graph(run, get_llm(run.budget), programme_scout, programmes,
                              "programme").invoke(
        {"user_query": args.query or "", "n_queries": n, "verify_limit": args.verify})
    print("\nSummary:", final.get("summary"))
except BudgetExceeded as e:
    print(f"\nStopped at a cap: {e}")
except Exception as e:
    print(f"\nFailed: {type(e).__name__}: {e}")
print("Status:", run.finish())
print("Budget:", run.budget.summary())
print()
print(feed(run_id=run.run_id)[["agent", "event", "message", "tokens"]].to_string(index=False))
