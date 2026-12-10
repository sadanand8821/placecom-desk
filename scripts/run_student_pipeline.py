"""Runs the student pipeline for one student or the whole cohort, under a hard budget."""
import argparse
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

MODE = os.environ.get("RUN_MODE")
if MODE not in ("mock", "cheap", "full"):
    sys.exit("Set the mode explicitly, e.g.: RUN_MODE=mock python scripts/run_student_pipeline.py all")
if MODE == "mock" and not (ROOT / "data" / "placecom_mock.db").exists():
    sys.exit("No mock database. Run: python scripts/reset_mock_db.py")

import pandas as pd

from placecom import students
from placecom.activity import Run, feed
from placecom.budget import BudgetExceeded
from placecom.clients import get_crustdata, get_llm
from placecom.config import DATABASE_URL
from placecom.graphs.student import build_student_graph

pd.set_option("display.width", 220)
pd.set_option("display.max_colwidth", 80)

ap = argparse.ArgumentParser()
ap.add_argument("student", help="a student id, or 'all'")
ap.add_argument("--refresh-profile", action="store_true", help="rebuild from documents")
ap.add_argument("--suggest-roles", action="store_true", help="add suggested roles")
ap.add_argument("--fetch", action="store_true",
                help="fetch listings for top companies that have none")
ap.add_argument("--top", type=int, default=30)
ap.add_argument("--max-tokens", type=int, help="override the mode's token cap")
ap.add_argument("--max-credits", type=float, help="override the mode's credit cap")
ap.add_argument("--max-calls", type=int, help="override the mode's model-call cap")
ap.add_argument("--max-steps", type=int, help="override the mode's step cap")
args = ap.parse_args()

overrides = {k: v for k, v in {"tokens": args.max_tokens, "credits": args.max_credits,
                               "steps": args.max_steps,
                               "llm_calls": args.max_calls}.items() if v is not None}

print(f"Mode: {MODE}   Database: {DATABASE_URL.split('/')[-1]}")
roster = students.listing()
ids = list(roster["student_id"]) if args.student == "all" else [args.student]

run = Run("student", mode=MODE, **overrides)
print("Limits:", run.budget.limits)
llm, cd = get_llm(run.budget), get_crustdata(run.budget)
graph = build_student_graph(run, llm, cd)

for sid in ids:
    print(f"\n{sid}")
    try:
        final = graph.invoke({
            "student_id": sid, "refresh_profile": args.refresh_profile,
            "suggest_roles": args.suggest_roles, "allow_fetch": args.fetch,
            "top_n": args.top})
    except BudgetExceeded as e:
        print(f"  stopped: {e}")
        break
    except Exception as e:
        print(f"  failed: {type(e).__name__}: {e}")
        continue
    print(f"  roles: {', '.join(final.get('roles', []))}")
    print(f"  top companies: {len(final.get('top_companies', []))}, "
          f"without listings: {len(final.get('gaps', []))}")
    for j in final.get("top_jobs", [])[:3]:
        print(f"  {float(j['score']):>5.1f}  {j['title']} at {j['company']}")

print("\nStatus:", run.finish())
print("Budget:", run.budget.summary())
print()
print(feed(run_id=run.run_id)[["agent", "event", "subject_id", "message", "tokens"]]
      .to_string(index=False))
