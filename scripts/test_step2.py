import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
if os.environ.get("RUN_MODE") != "mock":
    sys.exit("Run as: RUN_MODE=mock python scripts/test_step2.py")
if not (ROOT / "data" / "placecom_mock.db").exists():
    sys.exit("No mock database. Run: python scripts/reset_mock_db.py")

import pandas as pd
from sqlalchemy import select

from placecom.activity import Run, feed
from placecom.agents.prep_agent import PrepBrief
from placecom.agents.role_advisor import RoleSuggestions
from placecom.clients import get_crustdata, get_llm
from placecom.config import DATABASE_URL
from placecom.db import companies, engine
from placecom.models import Profile

pd.set_option("display.width", 200)
pd.set_option("display.max_colwidth", 70)

print("Database:", DATABASE_URL.split("/")[-1])
if "mock" not in DATABASE_URL:
    sys.exit("Not on the mock database. Stopping.")

run = Run("test_mock", mode="mock")
llm, cd = get_llm(run.budget), get_crustdata(run.budget)

with run.step("profile_agent", "student", "39BM38") as note:
    p = llm.structured("Extract a profile.", "resume text", Profile)
    note["message"] = f"{p.full_name}, {p.primary_function}"

with run.step("role_advisor", "student", "39BM38") as note:
    r = llm.structured("Suggest roles.", "profile", RoleSuggestions)
    note["message"] = ", ".join(x.title for x in r.roles)

with run.step("prep_agent", "student", "39BM38") as note:
    b = llm.structured("Write a brief.", "job and profile", PrepBrief)
    note["message"] = f"{len(b.requirements)} requirements, {len(b.study_plan)} study items"

with engine.connect() as conn:
    ids = [int(x[0]) for x in conn.execute(select(companies.c.company_id)).all()]

with run.step("hiring_monitor", "cohort", "all") as note:
    total = cd.job_counts_by_company(ids)
    pm = cd.job_counts_by_company(ids, "Product Manager")
    note["message"] = (f"{sum(total.values())} postings in total, {sum(pm.values())} "
                       f"product manager across {sum(1 for n in pm.values() if n)} companies")

with run.step("job_lister", "cohort", "all") as note:
    data = cd._post("/job/search", {"filters": {"op": "and", "conditions": [
        {"field": "company.basic_info.crustdata_company_id", "type": "in", "value": ids},
        {"field": "job_details.title", "type": "(.)", "value": "Product Manager"}]},
        "limit": 50})
    note["message"] = (f"{len(data['job_listings'])} listings returned, "
                       f"{data['total_count']} matching")

print("Status:", run.finish())
print("Estimated cost if run for real:", run.budget.summary())
print("Actually spent: 0 tokens, credits", cd.credits_used())
print()
print(feed(run_id=run.run_id)[["agent", "event", "message", "tokens"]].to_string(index=False))
