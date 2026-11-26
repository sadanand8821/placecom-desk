"""Finds companies in India posting role terms the current pool barely covers.
Uses grouped job-search counts, which have cost 0 credits on this account."""
import re
from datetime import date, datetime, timedelta

from sqlalchemy import (Column, Date, DateTime, Integer, String, Table, UniqueConstraint,
                        func, insert, select)

from ..db import companies, engine, hiring_snapshots, meta
from ..roles import cohort_domains, cohort_terms

GROUP_HINTS = [
    ("pharma_health", r"hospital|health|care|medic|clinic|pharma|diagnost|life ?science|bio"),
    ("bfsi", r"bank|financ|capital|insur|credit|securities|asset"),
    ("consulting", r"consult|advisory|partners"),
    ("tech_media", r"tech|software|digital|systems|labs|\bai\b|data"),
    ("fmcg", r"foods|consumer|beverage|brands"),
]

discoveries = Table(
    "discoveries", meta,
    Column("id", Integer, primary_key=True),
    Column("company_id", Integer, nullable=False),
    Column("term_key", String(60), nullable=False),
    Column("term", String(120), nullable=False),
    Column("postings", Integer, nullable=False),
    Column("discovered_on", Date, nullable=False),
    Column("created_at", DateTime, nullable=False),
    UniqueConstraint("company_id", "term_key"),
    extend_existing=True,
)
discoveries.create(engine, checkfirst=True)


def guess_group(name, domain):
    text = f"{name or ''} {domain or ''}".lower()
    for group, pattern in GROUP_HINTS:
        if re.search(pattern, text):
            return group
    return "discovered"


def thin_terms(min_companies=3):
    """Role terms fewer than `min_companies` tracked companies are posting."""
    terms = {k: v for k, v in cohort_terms().items() if v}
    with engine.connect() as conn:
        day = conn.execute(select(func.max(hiring_snapshots.c.checked_on))).scalar()
        rows = [] if day is None else conn.execute(
            select(hiring_snapshots.c.role_family, func.count())
            .where(hiring_snapshots.c.checked_on == day, hiring_snapshots.c.postings > 0)
            .group_by(hiring_snapshots.c.role_family)).all()
    covered = dict(rows)
    return [(k, t, covered.get(k, 0)) for k, t in terms.items()
            if covered.get(k, 0) < min_companies]


def search_term(cd, term, days=90, size=25, min_headcount=1000, description=None):
    """Companies in India that recently posted this exact title, busiest first.
    A required domain must appear as a phrase in the description."""
    since = (date.today() - timedelta(days=days)).isoformat()
    conditions = [
        {"field": "location.country", "type": "=", "value": "India"},
        {"field": "job_details.title", "type": "[.]", "value": term},
        {"field": "metadata.date_added", "type": "=>", "value": since},
        {"field": "company.headcount.total", "type": "=>", "value": min_headcount},
    ]
    if description:
        conditions.append({"field": "content.description", "type": "[.]",
                           "value": description})
    data = cd._post("/job/search", {
        "filters": {"op": "and", "conditions": conditions},
        "aggregations": [{"type": "group_by",
                          "field": "company.basic_info.crustdata_company_id",
                          "agg": "count", "size": size}],
        "limit": 0,
    })
    out = []
    for agg in data.get("aggregations", []):
        for b in agg.get("buckets", []):
            meta_ = b.get("metadata") or {}
            out.append({"company_id": int(b["key"]), "count": int(b["count"]),
                        "name": meta_.get("company_name"),
                        "domain": meta_.get("company_website_domain")})
    return sorted(out, key=lambda b: -b["count"])


def run(cd, min_companies=3, per_term=8, max_new=30, days=90, min_headcount=1000):
    thin = thin_terms(min_companies)
    domains = cohort_domains()
    with engine.connect() as conn:
        tracked = {int(c) for (c,) in conn.execute(select(companies.c.company_id)).all()}

    results, added, nothing = [], 0, []
    now, today = datetime.now(), date.today()
    for key, term, _ in thin:
        if added >= max_new:
            break
        domain = domains.get(key)
        label = term + (f" [{domain}]" if domain else "")
        buckets = search_term(cd, term, days=days, min_headcount=min_headcount,
                              description=domain)
        if not buckets:
            nothing.append(label)
            results.append({"key": key, "term": label, "company_ids": [], "found": 0})
            continue
        new = [b for b in buckets if b["company_id"] not in tracked]
        new = new[:min(per_term, max_new - added)]
        ids = []
        with engine.begin() as conn:
            for b in new:
                conn.execute(insert(companies).values(
                    company_id=b["company_id"],
                    name=b["name"] or f"Company {b['company_id']}",
                    domain=b["domain"], grp=guess_group(b["name"], b["domain"])))
                conn.execute(insert(discoveries).values(
                    company_id=b["company_id"], term_key=key, term=label,
                    postings=b["count"], discovered_on=today, created_at=now))
                tracked.add(b["company_id"])
                ids.append(b["company_id"])
        added += len(ids)
        results.append({"key": key, "term": label, "company_ids": ids,
                        "found": len(buckets), "names": [b["name"] for b in new]})
    return {"thin": len(thin), "results": results, "added": added,
            "nothing_found": nothing}
