"""Searches for case competitions under a hard budget.
  RUN_MODE=full python scripts/run_casecomps.py
  RUN_MODE=full python scripts/run_casecomps.py --query "marketing competitions with a PPO"
"""
import argparse
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

MODE = os.environ.get("RUN_MODE")
if MODE not in ("mock", "cheap", "full"):
    sys.exit("Set the mode, e.g.: RUN_MODE=full python scripts/run_casecomps.py")
if MODE == "cheap":
    print("Note: web search is off in cheap mode, so nothing will be found. Use full or mock.")

import pandas as pd

from placecom.activity import Run, feed
from placecom.budget import BudgetExceeded
from placecom.clients import get_llm
from placecom.config import DATABASE_URL
from placecom.graphs.casecomps import build_casecomp_graph

pd.set_option("display.width", 220)
pd.set_option("display.max_colwidth", 110)

ap = argparse.ArgumentParser()
ap.add_argument("--query", help="your own search, e.g. 'marketing competitions with a PPO'")
ap.add_argument("--queries", type=int, default=1, help="routine searches to run")
ap.add_argument("--verify", type=int, default=2, help="PPO claims to check on their pages")
ap.add_argument("--max-tokens", type=int, default=75000)
args = ap.parse_args()

n = 1 if args.query else args.queries
run = Run("casecomps", mode=MODE, tokens=args.max_tokens, llm_calls=n + args.verify + 3)
print(f"Mode: {MODE}   Database: {DATABASE_URL.split('@')[-1].split('/')[0]}")
print("Limits:", run.budget.limits)
try:
    final = build_casecomp_graph(run, get_llm(run.budget)).invoke(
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
