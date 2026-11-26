"""A stand-in for Crustdata that answers from data already in the database. Spends nothing."""
import pandas as pd
from sqlalchemy import func, select

from ..db import alumni, companies, engine, hiring_snapshots, job_listings
from ..roles import key_for, term_key


class MockCrustdata:
    def __init__(self, budget=None):
        self.budget = budget
        self.calls = []
        self.rate_limited = 0

    def _note(self, path):
        self.calls.append({"path": path, "status": 200, "credits": 0.0})

    def credits_used(self):
        return 0.0

    def identify(self, domains):
        self._note("/company/identify")
        out = {}
        with engine.connect() as conn:
            for d in domains:
                rows = conn.execute(select(companies.c.company_id, companies.c.name)
                                    .where(companies.c.domain == d.lower())).all()
                out[d] = [{"crustdata_company_id": int(cid), "name": name,
                           "headcount_range": None, "industries": None}
                          for cid, name in rows]
        return out

    def job_counts_by_company(self, company_ids, title=None, country="India", since=None,
                              description=None):
        """Latest stored snapshot for that role term, zeros included."""
        self._note("/job/search")
        family = term_key(title, description) if title else "all_roles"
        ids = [int(c) for c in company_ids]
        counts = dict.fromkeys(ids, 0)
        with engine.connect() as conn:
            day = conn.execute(select(func.max(hiring_snapshots.c.checked_on))
                               .where(hiring_snapshots.c.role_family == family)).scalar()
            if day is None:
                return counts
            rows = conn.execute(
                select(hiring_snapshots.c.company_id, hiring_snapshots.c.postings)
                .where(hiring_snapshots.c.role_family == family,
                       hiring_snapshots.c.checked_on == day,
                       hiring_snapshots.c.company_id.in_(ids))).all()
        for cid, n in rows:
            counts[int(cid)] = int(n)
        return counts

    def job_count(self, company_id, title=None, country="India", since=None):
        return self.job_counts_by_company([company_id], title, country, since)[int(company_id)]

    def mdi_alumni(self, company_id, limit=25):
        self._note("/person/search")
        with engine.connect() as conn:
            rows = conn.execute(
                select(alumni.c.full_name, alumni.c.headline, alumni.c.current_title)
                .where(alumni.c.company_id == int(company_id)).limit(limit)).all()
        return {"profiles": [
            {"basic_profile": {"name": n, "headline": h},
             "experience": {"employment_details": {"current": {"title": t}}}}
            for n, h, t in rows]}

    def _post(self, path, body, retries=3):
        self._note(path)
        if path == "/job/search" and not body.get("aggregations"):
            return self._listings(body)
        return {"job_listings": [], "next_cursor": None, "total_count": 0, "aggregations": []}

    def _listings(self, body):
        ids, term = [], None
        for c in body.get("filters", {}).get("conditions", []):
            if c.get("field") == "company.basic_info.crustdata_company_id":
                ids = c["value"] if isinstance(c["value"], list) else [c["value"]]
            elif c.get("field") == "job_details.title":
                term = c["value"]
        stmt = select(job_listings)
        if ids:
            stmt = stmt.where(job_listings.c.company_id.in_([int(i) for i in ids]))
        with engine.connect() as conn:
            df = pd.read_sql(stmt, conn)
        df = df.astype(object).where(df.notna(), None)
        if term and not df.empty:
            words = term.lower().split()
            df = df[df["title"].str.lower().apply(lambda t: all(w in t for w in words))]
        start, limit = int(body.get("cursor") or 0), int(body.get("limit", 20))
        page = df.iloc[start:start + limit]
        listings = [{
            "crustdata_job_id": int(r.job_id),
            "job_details": {"title": r.title, "category": r.category,
                            "employment_type": r.employment_type,
                            "workplace_type": r.workplace_type, "url": r.url},
            "location": {"city": r.city, "state": r.state, "raw": r.location_raw},
            "company": {"basic_info": {"crustdata_company_id": int(r.company_id)}},
            "content": {"description": r.description},
        } for r in page.itertuples()]
        more = start + limit < len(df)
        return {"job_listings": listings, "total_count": len(df),
                "next_cursor": str(start + limit) if more else None}
