"""Thin Apollo client for finding the people who run hiring at a company. Searching is free;
revealing a person's work email costs Apollo credits, so reveal() is only called after a member
confirms. Personal emails and phone numbers are never requested."""
import os
import time

import httpx
from dotenv import load_dotenv

load_dotenv()
BASE_URL = "https://api.apollo.io/api/v1"


class ApolloError(RuntimeError):
    pass


class Apollo:
    def __init__(self, api_key=None, timeout=30.0, min_interval=1.5):
        key = api_key or os.environ.get("APOLLO_API_KEY")
        if not key:
            raise ApolloError("Set APOLLO_API_KEY in the .env file.")
        self._http = httpx.Client(base_url=BASE_URL, timeout=timeout, headers={
            "x-api-key": key, "Content-Type": "application/json",
            "Cache-Control": "no-cache", "accept": "application/json"})
        self._min_interval = min_interval
        self._last = 0.0
        self.calls = []

    def _post(self, path, params=None, body=None, retries=3):
        r = None
        for attempt in range(retries):
            wait = self._min_interval - (time.monotonic() - self._last)
            if wait > 0:
                time.sleep(wait)
            self._last = time.monotonic()
            try:
                r = self._http.post(path, params=params, json=body)
            except httpx.HTTPError as e:
                if attempt == retries - 1:
                    raise ApolloError(f"{path} -> network error: {e}") from e
                time.sleep(5 * (attempt + 1))
                continue
            if r.status_code == 429:
                time.sleep(float(r.headers.get("retry-after") or 30 * (attempt + 1)))
                continue
            if r.status_code >= 500:
                time.sleep(5 * (attempt + 1))
                continue
            break
        self.calls.append({"path": path, "status": r.status_code})
        if r.status_code >= 400:
            raise ApolloError(f"{path} -> {r.status_code}: {r.text[:300]}")
        return r.json()

    def search_people(self, domain, titles, seniorities=None, locations=None, per_page=25):
        """People currently at the company with matching titles. Free. Last names come back
        partly hidden until revealed."""
        params = {"q_organization_domains_list[]": [domain], "person_titles[]": titles,
                  "include_similar_titles": "true", "per_page": per_page, "page": 1}
        if seniorities:
            params["person_seniorities[]"] = seniorities
        if locations:
            params["person_locations[]"] = locations
        return self._post("/mixed_people/api_search", params=params).get("people") or []

    def reveal(self, person_ids):
        """Full name, title, LinkedIn link and work email for up to ten people per call.
        Costs credits only when data is returned."""
        out = []
        for i in range(0, len(person_ids), 10):
            data = self._post("/people/bulk_match",
                              params={"reveal_personal_emails": "false",
                                      "reveal_phone_number": "false"},
                              body={"details": [{"id": p} for p in person_ids[i:i + 10]]})
            out += [m for m in (data.get("matches") or []) if m]
        return out