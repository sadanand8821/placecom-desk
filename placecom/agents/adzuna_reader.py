"""Reads jobs from Adzuna's official job search interface (free developer key), for each of
the cohort's search terms. Title-only search plus our exact title check; jobs are credited to
Adzuna and linked through Adzuna."""
import os
import time
from datetime import datetime

import httpx

from .. import external_jobs as store
from .. import news
from ..roles import cohort_domains, cohort_terms, title_matches

BASE = "https://api.adzuna.com/v1/api/jobs/in/search/{page}"
MAX_PAGES, PER_PAGE, DAYS, PAUSE = 2, 50, 30, 1.5


class RateLimited(Exception):
    pass


def _search(client, term: str, domain: str | None, page: int) -> list[dict]:
    params = {"app_id": os.environ["ADZUNA_APP_ID"], "app_key": os.environ["ADZUNA_APP_KEY"],
              "title_only": term, "max_days_old": DAYS, "results_per_page": PER_PAGE,
              "sort_by": "date"}
    if domain:
        params["what_phrase"] = domain
    r = client.get(BASE.format(page=page), params=params)
    if r.status_code == 429:
        raise RateLimited("Adzuna's free limit was reached")
    r.raise_for_status()
    return r.json().get("results", [])


def _row(job: dict, key: str, domain: str | None, index: dict) -> dict:
    company = (job.get("company") or {}).get("display_name")
    match = news.match_company(company, "", index)
    estimated = str(job.get("salary_is_predicted")) == "1"
    snippet = job.get("description") or ""
    if domain:   # Adzuna matched the domain in the full posting; keep that visible to our check
        snippet += f" [{domain}]"
    try:
        posted = datetime.fromisoformat(str(job.get("created")).replace("Z", "+00:00")).replace(tzinfo=None)
    except ValueError:
        posted = None
    return {
        "source": "adzuna", "ext_id": str(job.get("id")), "title": (job.get("title") or "")[:300],
        "company_name": (company or "")[:200] or None,
        "company_id": match[0] if match else store.company_key(company),
        "city": ((job.get("location") or {}).get("display_name") or "")[:120] or None,
        "url": (job.get("redirect_url") or "")[:1000], "snippet": snippet,
        "salary_min": None if estimated or not job.get("salary_min") else int(job["salary_min"]),
        "salary_max": None if estimated or not job.get("salary_max") else int(job["salary_max"]),
        "posted": posted, "role_family": key,
    }


def run(run_obj, only_keys=None) -> dict:
    if not (os.environ.get("ADZUNA_APP_ID") and os.environ.get("ADZUNA_APP_KEY")):
        raise RuntimeError("ADZUNA_APP_ID and ADZUNA_APP_KEY must be set in .env")
    terms, domains, index = cohort_terms(), cohort_domains(), news.company_index()
    rows, seen, requests, stopped, timeouts = [], set(), 0, None, 0
    with run_obj.step("adzuna_reader", "jobs", "india") as note:
        with httpx.Client(timeout=40, headers={"Accept": "application/json"}) as client:
            try:
                for key, term in terms.items():
                    if only_keys and key not in only_keys:
                        continue
                    if not term:
                        continue
                    print(f"  searching Adzuna: {term}" + (f" + '{domains[key]}'" if key in domains else ""),
                          flush=True)
                    for page in range(1, MAX_PAGES + 1):
                        try:
                            results = _search(client, term, domains.get(key), page)
                        except httpx.TimeoutException:
                            try:   # Adzuna is sometimes slow; one retry, then skip
                                time.sleep(5)
                                results = _search(client, term, domains.get(key), page)
                            except httpx.TimeoutException:
                                timeouts += 1
                                break
                        requests += 1
                        for job in results:
                            if title_matches(job.get("title") or "", term) and str(job.get("id")) not in seen:
                                seen.add(str(job.get("id")))
                                rows.append(_row(job, key, domains.get(key), index))
                        time.sleep(PAUSE)
                        if len(results) < PER_PAGE:
                            break
            except RateLimited as e:
                stopped = str(e)
        rows = [r for r in rows if r["url"]]
        added, updated = store.upsert(rows)
        closed = store.close_stale()
        tracked = sum(1 for r in rows if r["company_id"] > 0)
        note["message"] = (f"{len(rows)} matching jobs from {requests} Adzuna searches "
                           f"({tracked} at tracked companies): {added} new, {updated} seen before, "
                           f"{closed} closed after a week unseen."
                           + (f" Stopped early: {stopped}." if stopped else "")
                           + (f" {timeouts} searches timed out and were skipped."
                              if timeouts else ""))
    return {"jobs": len(rows), "tracked": tracked, "added": added, "updated": updated,
            "closed": closed, "requests": requests}
