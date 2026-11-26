"""Thin Crustdata client. Every call is recorded so spend can be audited."""
import os
import time

import httpx
from dotenv import load_dotenv

from ..config import REQUEST_SPACING

load_dotenv()
BASE_URL = "https://api.crustdata.com"
API_VERSION = "2025-11-01"
MDI_SCHOOL_NAMES = [
    "Management Development Institute, Gurgaon",
    "Management Development Institute",
    "Management Development Institute (MDI)",
]


class CrustdataError(RuntimeError):
    pass


class Crustdata:
    def __init__(self, api_key=None, timeout=30.0, min_interval=None, budget=None):
        key = api_key or os.environ.get("CRUSTDATA_API_KEY")
        if not key or key.startswith("paste_"):
            raise CrustdataError("Set CRUSTDATA_API_KEY in the .env file.")
        self._http = httpx.Client(base_url=BASE_URL, timeout=timeout, headers={
            "authorization": f"Bearer {key}",
            "x-api-version": API_VERSION,
            "content-type": "application/json",
        })
        self._min_interval = REQUEST_SPACING if min_interval is None else min_interval
        self._last_call = 0.0
        self.calls = []
        self.rate_limited = 0
        self.budget = budget

    def _post(self, path, body, retries=3):
        if self.budget:
            self.budget.before_credits(self._estimate(path, body))
        r = None
        for attempt in range(retries):
            wait = self._min_interval - (time.monotonic() - self._last_call)
            if wait > 0:
                time.sleep(wait)
            self._last_call = time.monotonic()
            try:
                r = self._http.post(path, json=body)
            except httpx.HTTPError as e:
                if attempt == retries - 1:
                    raise CrustdataError(f"{path} -> network error: {e}") from e
                time.sleep(5 * (attempt + 1))
                continue
            if r.status_code == 429:
                self.rate_limited += 1
                retry_after = r.headers.get("retry-after")
                pause = float(retry_after) if retry_after else 30 * (attempt + 1)
                time.sleep(pause)
                continue
            if r.status_code >= 500:
                time.sleep(5 * (attempt + 1))
                continue
            break
        try:
            used = float(r.headers.get("x-credits-used", 0))
        except (ValueError, TypeError):
            used = 0.0
        self.calls.append({"path": path, "status": r.status_code, "credits": used})
        if self.budget:
            self.budget.after_credits(used)
        if r.status_code >= 400:
            raise CrustdataError(f"{path} -> {r.status_code}: {r.text[:300]}")
        return r.json()

    def _estimate(self, path, body):
        """Rough cost before sending, from the rates observed on this account."""
        if path == "/company/identify":
            return 0.2 * len(body.get("domains") or [1])
        if body.get("aggregations") and not body.get("limit"):
            return 0.0
        rate = {"/job/search": 0.03, "/person/search": 0.33}.get(path, 1.0)
        return rate * int(body.get("limit", 20))

    def credits_used(self):
        return round(sum(c["credits"] for c in self.calls), 2)

    def identify(self, domains):
        """Costs credits. Run once per company and store the ID."""
        out = {}
        for item in self._post("/company/identify", {"domains": domains}):
            out[item["matched_on"]] = [{
                "crustdata_company_id": m["company_data"]["crustdata_company_id"],
                "name": m["company_data"]["basic_info"]["name"],
                "headcount_range": m["company_data"]["basic_info"].get("employee_count_range"),
                "industries": m["company_data"]["basic_info"].get("industries"),
            } for m in item.get("matches", [])]
        return out

    def _job_filters(self, conditions, country, since, title, description=None):
        conditions.append({"field": "location.country", "type": "=", "value": country})
        if title:
            conditions.append({"field": "job_details.title", "type": "[.]", "value": title})
        if since:
            conditions.append({"field": "metadata.date_added", "type": "=>", "value": since})
        if description:
            conditions.append({"field": "content.description", "type": "[.]",
                               "value": description})
        return {"op": "and", "conditions": conditions}

    def job_count(self, company_id, title=None, country="India", since=None):
        """Count for one company. Observed cost: 0 credits."""
        filters = self._job_filters(
            [{"field": "company.basic_info.crustdata_company_id",
              "type": "=", "value": company_id}], country, since, title)
        data = self._post("/job/search", {
            "filters": filters,
            "aggregations": [{"type": "count"}],
            "limit": 0,
        })
        return int(data["total_count"])

    def job_counts_by_company(self, company_ids, title=None, country="India", since=None,
                              description=None):
        """One request for every company. Returns {company_id: count}, zeros included."""
        ids = [int(c) for c in company_ids]
        filters = self._job_filters(
            [{"field": "company.basic_info.crustdata_company_id",
              "type": "in", "value": ids}], country, since, title, description)
        data = self._post("/job/search", {
            "filters": filters,
            "aggregations": [{
                "type": "group_by",
                "field": "company.basic_info.crustdata_company_id",
                "agg": "count",
                "size": max(200, len(ids) * 2),
            }],
            "limit": 0,
        })
        counts = dict.fromkeys(ids, 0)
        for agg in data.get("aggregations", []):
            for bucket in agg.get("buckets", []):
                key = int(bucket["key"])
                if key in counts:
                    counts[key] = int(bucket["count"])
        return counts

    def mdi_alumni(self, company_id, limit=25):
        """MDI alumni currently at a company. Paid per result."""
        return self._post("/person/search", {
            "filters": {"op": "and", "conditions": [
                {"field": "education.schools.school", "type": "in", "value": MDI_SCHOOL_NAMES},
                {"field": "experience.employment_details.current.company_id",
                 "type": "=", "value": company_id},
            ]},
            "fields": ["basic_profile.name", "basic_profile.headline",
                       "experience.employment_details.current.title"],
            "limit": limit,
        })