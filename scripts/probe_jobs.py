import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from placecom.tools.crustdata import Crustdata

c = Crustdata()
data = c._post("/job/search", {
    "filters": {"op": "and", "conditions": [
        {"field": "company.basic_info.crustdata_company_id", "type": "=", "value": 897127},
        {"field": "location.country", "type": "=", "value": "India"},
        {"field": "job_details.title", "type": "(.)", "value": "Product Manager"},
    ]},
    "limit": 2,
})
print("TOP-LEVEL KEYS:", list(data.keys()))
listings = data.get("job_listings") or []
print("LISTINGS RETURNED:", len(listings))
if listings:
    print("\nFIRST LISTING:")
    print(json.dumps(listings[0], indent=2)[:4000])
print("\nCREDITS:", c.credits_used())