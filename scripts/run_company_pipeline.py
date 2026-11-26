"""Runs the company pipeline under a hard budget."""
import argparse
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

MODE = os.environ.get("RUN_MODE")
if MODE not in ("mock", "cheap", "full"):
    sys.exit("Set the mode explicitly, e.g.: RUN_MODE=mock python scripts/run_company_pipeline.py")
if MODE == "mock" and not (ROOT / "data" / "placecom_mock.db").exists():
    sys.exit("No mock database. Run: python scripts/reset_mock_db.py")

import pandas as pd

from placecom.activity import Run, feed
from placecom.budget import BudgetExceeded
from placecom.clients import get_crustdata, get_llm
from placecom.config import DATABASE_URL, SIGNALS_BASELINE
from placecom.graphs.company import build_company_graph

pd.set_option("display.width", 220)
pd.set_option("display.max_colwidth", 100)

ap = argparse.ArgumentParser()
ap.add_argument("--discover", action="store_true",
                help="find companies for thinly covered role terms")
ap.add_argument("--fetch", action="store_true", help="fetch listings where hiring rose")
ap.add_argument("--baseline", default=SIGNALS_BASELINE,
                help="only compare snapshots from this date")
ap.add_argument("--max-students", type=int, default=5)
ap.add_argument("--max-tokens", type=int)
ap.add_argument("--max-credits", type=float)
args = ap.parse_args()

overrides = {k: v for k, v in {"tokens": args.max_tokens,
                               "credits": args.max_credits}.items() if v is not None}
print(f"Mode: {MODE}   Database: {DATABASE_URL.split('/')[-1]}   Baseline: {args.baseline}")

run = Run("company", mode=MODE, **overrides)
llm, cd = get_llm(run.budget), get_crustdata(run.budget)
graph = build_company_graph(run, llm, cd)

try:
    final = graph.invoke({"baseline": args.baseline, "allow_fetch": args.fetch,
                          "allow_discovery": args.discover,
                          "max_students": args.max_students})
    for d in final.get("discovered", []):
        names = ", ".join(n for n in d.get("names", []) if n) or "none new"
        print(f"  discovery [{d['term']}]: {d['found']} companies post it; added: {names}")
    rising = [s for s in final.get("signals", []) if s["kind"] in ("surge", "started_hiring")]
    print(f"\nSignals: {len(final.get('signals', []))} ({len(rising)} rising)")
    for s in rising[:10]:
        print(f"  {s['kind']:<15} {s['company']} [{s['role_family']}] "
              f"{s['previous']} -> {s['current']}")
    print("Re-ranked:", ", ".join(final.get("reranked", [])) or "nobody")
except BudgetExceeded as e:
    print(f"\nStopped: {e}")
except Exception as e:
    print(f"\nFailed: {type(e).__name__}: {e}")

print("\nStatus:", run.finish())
print("Budget:", run.budget.summary())
print()
print(feed(run_id=run.run_id)[["agent", "event", "subject_id", "message"]]
      .to_string(index=False))
