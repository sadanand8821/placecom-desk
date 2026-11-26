import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pandas as pd

from placecom.activity import Run, feed
from placecom.budget import BudgetExceeded

pd.set_option("display.width", 200)
pd.set_option("display.max_colwidth", 60)

# A run with a deliberately tiny budget: 3 model calls, 1000 tokens.
run = Run("test", mode="cheap", llm_calls=3, tokens=1000)
print(f"Run {run.run_id} started in {run.budget.mode} mode")

try:
    with run.step("profile_agent", "student", "39BM38") as note:
        run.budget.before_llm(estimated_tokens=400)
        run.budget.after_llm(400)
        note["message"] = "Built the profile."

    with run.step("role_advisor", "student", "39BM38") as note:
        run.budget.before_llm(estimated_tokens=400)
        run.budget.after_llm(400)
        note["message"] = "Suggested 6 roles."

    with run.step("matcher", "student", "39BM38") as note:
        run.budget.before_llm(estimated_tokens=400)   # 1200 > 1000, must stop here
        run.budget.after_llm(400)
        note["message"] = "This line should never be logged."
except BudgetExceeded as e:
    print(f"Stopped cleanly: {e}")

print("Final status:", run.finish())
print("Budget:", run.budget.summary())
print()
print(feed(run_id=run.run_id)[["agent", "event", "message", "tokens"]].to_string(index=False))
