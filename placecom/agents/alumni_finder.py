"""Finds MDI alumni at target companies through Crustdata. Costs credits per result."""
import re
from datetime import datetime

import pandas as pd
from sqlalchemy import delete, insert, select

from ..db import alumni, companies, engine
from ..tools.crustdata import Crustdata, CrustdataError

HIRING_WORDS = re.compile(
    r"\b(talent|recruit|hiring|people|human resources|hr\b|hrbp|campus)", re.I)
SENIOR_WORDS = re.compile(
    r"\b(head|director|vp|vice president|chief|president|partner|principal|"
    r"general manager|gm\b|lead)\b", re.I)
FUNCTION_WORDS = {
    "Product Management": re.compile(r"\b(product|program)\b", re.I),
    "Growth & Marketing": re.compile(r"\b(growth|marketing|brand|performance)\b", re.I),
    "Technology & Engineering": re.compile(r"\b(engineer|developer|technology|tech|cto)\b", re.I),
    "Consulting & Strategy": re.compile(r"\b(consult|strategy|strategic)\b", re.I),
    "Finance": re.compile(r"\b(finance|financial|treasur|audit)\b", re.I),
}
PATH_ORDER = {"hiring_contact": 0, "same_function": 1, "senior": 2, "alumnus": 3}


def classify(title: str, headline: str, function: str) -> str:
    text = f"{title or ''} {headline or ''}"
    if HIRING_WORDS.search(text):
        return "hiring_contact"
    pattern = FUNCTION_WORDS.get(function)
    if pattern and pattern.search(text):
        return "same_function"
    if SENIOR_WORDS.search(text):
        return "senior"
    return "alumnus"


def _flatten(person: dict) -> dict:
    basic = person.get("basic_profile") or {}
    current = ((person.get("experience") or {})
               .get("employment_details") or {}).get("current") or {}
    if isinstance(current, list):
        current = current[0] if current else {}
    handles = ((person.get("social_handles") or {})
               .get("professional_network_identifier") or {})
    return {
        "full_name": basic.get("name") or person.get("name") or "unknown",
        "headline": basic.get("headline"),
        "current_title": current.get("title"),
        "profile_url": handles.get("profile_url"),
    }


def run(company_ids: list[int], function: str, client: Crustdata | None = None,
        per_company: int = 25, credit_cap: float = 20.0) -> dict:
    client = client or Crustdata()
    with engine.connect() as conn:
        names = dict(conn.execute(
            select(companies.c.company_id, companies.c.name)
            .where(companies.c.company_id.in_(company_ids))).all())

    found, errors, skipped = 0, [], []
    for cid in company_ids:
        name = names.get(cid, str(cid))
        if client.credits_used() >= credit_cap:
            skipped.append(name)
            continue
        try:
            data = client.mdi_alumni(cid, limit=per_company)
        except CrustdataError as e:
            errors.append(f"{name}: {e}")
            continue

        people = data.get("profiles") or data.get("people") or data.get("results") or []
        if isinstance(data, list):
            people = data
        now = datetime.now()
        with engine.begin() as conn:
            conn.execute(delete(alumni).where(alumni.c.company_id == cid))
            seen = set()
            for person in people:
                flat = _flatten(person)
                key = flat["full_name"].strip().lower()
                if key in seen or key == "unknown":
                    continue
                seen.add(key)
                conn.execute(insert(alumni).values(
                    company_id=cid, source="crustdata", found_at=now,
                    path_type=classify(flat["current_title"], flat["headline"], function),
                    **flat))
                found += 1
        print(f"  {name}: {len(people)} alumni   "
              f"[{client.credits_used()} credits used so far]")

    return {"found": found, "errors": errors, "skipped": skipped,
            "credits": client.credits_used()}


def report(company_ids: list[int] | None = None) -> pd.DataFrame:
    stmt = select(companies.c.name.label("company"), alumni.c.full_name,
                  alumni.c.current_title, alumni.c.path_type,
                  alumni.c.profile_url).select_from(alumni.join(companies))
    if company_ids:
        stmt = stmt.where(alumni.c.company_id.in_(company_ids))
    with engine.connect() as conn:
        df = pd.read_sql(stmt, conn)
    if df.empty:
        return df
    df["rank"] = df["path_type"].map(PATH_ORDER).fillna(9)
    return (df.sort_values(["company", "rank", "full_name"])
            .drop(columns="rank").reset_index(drop=True))