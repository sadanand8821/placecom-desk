import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from sqlalchemy import select

from placecom.db import companies, engine
from placecom.tools.crustdata import Crustdata

with engine.connect() as conn:
    ids = [int(r[0]) for r in conn.execute(select(companies.c.company_id)).all()]
print(f"{len(ids)} companies")

data = Crustdata()._post("/job/search", {
    "filters": {"op": "and", "conditions": [
        {"field": "company.basic_info.crustdata_company_id", "type": "in", "value": ids},
        {"field": "location.country", "type": "=", "value": "India"},
        {"field": "job_details.title", "type": "(.)", "value": "Product Manager"},
        {"field": "metadata.date_added", "type": "=>", "value": "2026-10-25"},
    ]},
    "aggregations": [
        {"type": "count"},
        {"type": "group_by", "field": "company.basic_info.crustdata_company_id",
         "agg": "count", "size": 200},
    ],
    "limit": 0,
})
print(json.dumps(data, indent=2)[:3000])