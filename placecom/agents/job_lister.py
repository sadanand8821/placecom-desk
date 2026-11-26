"""Pulls actual job listings for target role families. Costs 0.03 credits per listing."""
from datetime import date, datetime, timedelta

import pandas as pd
from sqlalchemy import insert, select, update

from ..config import COUNTRY, WINDOW_DAYS
from ..roles import cohort_domains, cohort_terms, domain_matches, title_matches
from ..db import companies, engine, job_listings
from ..tools.crustdata import Crustdata, CrustdataError

DESCRIPTION_CHARS = 20000


def _flatten(listing: dict, family: str) -> dict:
    details = listing.get("job_details") or {}
    loc = listing.get("location") or {}
    company = (listing.get("company") or {}).get("basic_info") or {}
    description = ((listing.get("content") or {}).get("description") or "")
    return {
        "job_id": int(listing["crustdata_job_id"]),
        "company_id": int(company.get("crustdata_company_id") or 0),
        "title": details.get("title") or "untitled",
        "category": details.get("category"),
        "employment_type": details.get("employment_type"),
        "workplace_type": details.get("workplace_type"),
        "url": details.get("url"),
        "city": loc.get("city"),
        "state": loc.get("state"),
        "location_raw": loc.get("raw"),
        "description": description[:DESCRIPTION_CHARS] or None,
        "role_family": family,
    }


def _page_size(client, wanted):
    """Shrinks a page so it can't exceed the run's remaining credits (0.03 each)."""
    budget = getattr(client, "budget", None)
    if not budget or budget.mode == "mock":
        return wanted
    return max(0, min(wanted, int(budget.remaining()["credits"] / 0.03)))


def _matching_ids(company_ids, families):
    """Open listings at these companies matching any searched term: the title,
    and the description where the term's domain is required."""
    terms, domains = cohort_terms(), cohort_domains()
    wanted = [(terms[f], domains.get(f)) for f in families if terms.get(f)]
    with engine.connect() as conn:
        rows = conn.execute(select(job_listings.c.job_id, job_listings.c.title,
                                   job_listings.c.description).where(
            job_listings.c.company_id.in_(company_ids),
            job_listings.c.status == "open")).all()
    return [jid for jid, t, d in rows
            if any(title_matches(t, ph) and domain_matches(d, dm) for ph, dm in wanted)]


def run(company_ids: list[int], families: list[str] | None = None,
        client: Crustdata | None = None, per_request: int = 100,
        credit_cap: float = 15.0, today: date | None = None) -> dict:
    client = client or Crustdata()
    today = today or date.today()
    since = (today - timedelta(days=WINDOW_DAYS)).isoformat()
    terms = cohort_terms()
    domains = cohort_domains()
    families = families or [f for f in terms if f != "all_roles"]
    ids = [int(c) for c in company_ids]
    now = datetime.now()

    seen_ids: set[int] = set()
    added = updated = 0
    errors: list[str] = []
    stopped = False

    for family in families:
        if client.credits_used() >= credit_cap:
            stopped = True
            break
        cursor, page = None, 0
        while True:
            body = {
                "filters": {"op": "and", "conditions": [
                    {"field": "company.basic_info.crustdata_company_id",
                     "type": "in", "value": ids},
                    {"field": "location.country", "type": "=", "value": COUNTRY},
                    {"field": "job_details.title", "type": "(.)",
                     "value": terms[family]},
                    {"field": "metadata.date_added", "type": "=>", "value": since},
                ]},
                "limit": _page_size(client, per_request),
            }
            if cursor:
                body["cursor"] = cursor
            if domains.get(family):
                body["filters"]["conditions"].append(
                    {"field": "content.description", "type": "[.]",
                     "value": domains[family]})
            if body["limit"] < 1:
                stopped = True      # not enough credits left for another page
                break
            try:
                data = client._post("/job/search", body)
            except CrustdataError as e:
                errors.append(f"{family}: {str(e)[:200]}")
                break

            listings = data.get("job_listings") or []
            for raw in listings:
                row = _flatten(raw, family)
                if not row["company_id"]:
                    continue
                if not (title_matches(row["title"], terms[family])
                        and domain_matches((raw.get("content") or {}).get("description"),
                                       domains.get(family))):
                    continue   # the search is typo-tolerant; keep only real matches
                seen_ids.add(row["job_id"])
                with engine.begin() as conn:
                    exists = conn.execute(select(job_listings.c.job_id).where(
                        job_listings.c.job_id == row["job_id"])).first()
                    if exists:
                        conn.execute(update(job_listings)
                                     .where(job_listings.c.job_id == row["job_id"])
                                     .values(last_seen=now, status="open", **row))
                        updated += 1
                    else:
                        conn.execute(insert(job_listings).values(
                            first_seen=now, last_seen=now, status="open", **row))
                        added += 1

            cursor, page = data.get("next_cursor"), page + 1
            if not cursor or not listings or client.credits_used() >= credit_cap:
                stopped = stopped or bool(cursor)
                break
        print(f"  {family}: {len(seen_ids)} listings so far, "
              f"{client.credits_used()} credits")

    # Anything previously open for these companies but absent now has closed.
    closed = 0
    if seen_ids and not stopped and not errors:
        with engine.begin() as conn:
            closed = conn.execute(
                update(job_listings)
                .where(job_listings.c.company_id.in_(ids),
                       job_listings.c.status == "open",
                       job_listings.c.job_id.in_(_matching_ids(ids, families)),
                       job_listings.c.job_id.notin_(seen_ids))
                .values(status="closed", closed_at=now)).rowcount

    return {"added": added, "updated": updated, "closed": closed,
            "errors": errors, "stopped_early": stopped,
            "credits": client.credits_used()}


def report(company_ids: list[int] | None = None, open_only: bool = True) -> pd.DataFrame:
    stmt = select(
        companies.c.name.label("company"), job_listings.c.title,
        job_listings.c.role_family, job_listings.c.city, job_listings.c.url,
        job_listings.c.status, job_listings.c.first_seen,
    ).select_from(job_listings.join(companies))
    if company_ids:
        stmt = stmt.where(job_listings.c.company_id.in_([int(c) for c in company_ids]))
    if open_only:
        stmt = stmt.where(job_listings.c.status == "open")
    with engine.connect() as conn:
        df = pd.read_sql(stmt, conn)
    return df.sort_values(["company", "first_seen"], ascending=[True, False]) \
             .reset_index(drop=True) if not df.empty else df