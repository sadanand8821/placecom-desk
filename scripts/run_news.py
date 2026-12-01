"""Collects and sorts hiring news. Uses the small model (cheap mode) unless RUN_MODE=mock."""
import argparse
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pandas as pd

from placecom import news
from placecom.activity import Run, feed
from placecom.budget import BudgetExceeded
from placecom.clients import get_llm
from placecom.graphs.news import build_news_graph

pd.set_option("display.width", 220)
pd.set_option("display.max_colwidth", 90)

ap = argparse.ArgumentParser()
ap.add_argument("--batches", type=int, default=4)
args = ap.parse_args()

mode = "mock" if os.environ.get("RUN_MODE") == "mock" else "cheap"
run = Run("news", mode=mode, llm_calls=args.batches + 2, tokens=30000)
llm = get_llm(run.budget)
try:
    final = build_news_graph(run, llm).invoke({"max_batches": args.batches})
    print("Summary:", {k: final.get(k) for k in ("fetched", "new", "scored")})
except BudgetExceeded as e:
    print(f"Stopped at a cap: {e}")
except Exception as e:
    print(f"Failed: {type(e).__name__}: {e}")
print("Status:", run.finish())
print("Budget:", run.budget.summary())
print("Models used:", sorted({c["model"] for c in getattr(llm, "calls", [])}) or "none")
print()
print(feed(run_id=run.run_id)[["agent", "event", "message", "tokens"]].to_string(index=False))
top = news.top(hours=36, limit=10)
print("\nTop hiring news:")
for r in top.itertuples():
    print(f"  {news.when_label(r.when):>10}  [{r.kind}] {r.title}  ({r.source})")
    if isinstance(r.summary, str) and r.summary:
        print(f"              {r.summary}")
