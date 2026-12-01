"""The research brief for one contact: the ask, who to put forward, the company now, the shared
connection and the history. Worked out from data already stored; no model, no credits."""
import json
from datetime import date

import pandas as pd
from sqlalchemy import func, select

from .. import news, pipeline, programmes, signals
from .. import shortlist as sl
from .. import students as student_store
from ..db import companies, engine, hiring_snapshots, job_listings
from ..rankings import student_rankings
from ..roles import cohort_entries, domain_matches, student_terms, title_matches

CAMPUS_THRESHOLD = 3     # this many fitting students, and the ask becomes the campus list
FIT_RANK = 30            # the company must be in a student's top 30


def _label(key: str, entries: dict) -> str:
    if key in entries:
        term, domain = entries[key]
        return f"{term} in {domain}" if domain else term
    return key.replace("_", " ")


def build(contact: dict) -> dict:
    cid = int(contact["company_id"])
    entries = cohort_entries()
    with engine.connect() as conn:
        company = conn.execute(select(companies.c.name).where(companies.c.company_id == cid)).scalar() or contact.get("company")
        day = conn.execute(select(func.max(hiring_snapshots.c.checked_on))).scalar()
        hiring = conn.execute(select(hiring_snapshots.c.role_family, hiring_snapshots.c.postings).where(
            hiring_snapshots.c.company_id == cid, hiring_snapshots.c.checked_on == day,
            hiring_snapshots.c.postings > 0, hiring_snapshots.c.role_family != "all_roles")).all() if day else []
        ranks = pd.read_sql(select(student_rankings.c.student_id, student_rankings.c.item_id,
                                   student_rankings.c.rank, student_rankings.c.ranked_on)
                            .where(student_rankings.c.kind == "company"), conn)
        listed = conn.execute(select(job_listings.c.title, job_listings.c.description).where(
            job_listings.c.company_id == cid, job_listings.c.status == "open")).all()
    from ..external_jobs import external_jobs
    with engine.connect() as conn:
        listed += conn.execute(select(external_jobs.c.title, external_jobs.c.snippet).where(
            external_jobs.c.company_id == cid, external_jobs.c.status == "open")).all()

    # ---- students for whom this company is in their latest top 30 ----
    fit = []
    if not ranks.empty:
        latest = ranks.groupby("student_id")["ranked_on"].transform("max")
        here = ranks[(ranks["ranked_on"] == latest) & (ranks["item_id"] == cid) & (ranks["rank"] <= FIT_RANK)]
        roster = student_store.listing()
        names = dict(zip(roster["student_id"], roster["full_name"])) if not roster.empty else {}
        for r in here.sort_values("rank").itertuples():
            rec = student_store.get(r.student_id)
            pairs = student_terms(json.dumps(rec["role_detail"]), json.dumps(rec["profile"]))
            roles = sorted({t for t, d in listed for term, dom in pairs
                            if title_matches(t or "", term) and domain_matches(d or "", dom)})
            fit.append({"student_id": r.student_id, "name": names.get(r.student_id, r.student_id),
                        "rank": int(r.rank), "roles": roles[:3],
                        "industries": rec["profile"].get("industries", [])})

    # ---- the ask ----
    first = (contact.get("full_name") or "them").split()[0]
    hr = contact.get("contact_type") in ("recruiter", "hr_leader")
    with engine.connect() as conn:
        shortlisters = {str(s) for (s,) in conn.execute(
            select(sl.shortlist.c.student_id).where(sl.shortlist.c.company_id == cid)).all()}
    extra = len(shortlisters - {str(f["student_id"]) for f in fit})
    total = len(fit) + extra
    if fit and extra:
        why = (f"{total} students want {company}: {len(fit)} have it in their top {FIT_RANK} "
               f"and {extra} more shortlisted it.")
    elif extra:
        why = f"{extra} {'student' if extra == 1 else 'students'} shortlisted {company}."
    else:
        why = f"{len(fit)} students in the batch fit {company}."
    if total >= CAMPUS_THRESHOLD:
        kind = "campus"
        ask = (f"{why} Ask {first} "
               + ("to help get MDI onto its campus hiring list." if hr else
                  "for an introduction to its campus or HR team, to get MDI onto its campus hiring list."))
    elif fit:
        kind = "placement"
        who = " and ".join(f["name"].split()[0] for f in fit[:2])
        roles = fit[0]["roles"] or ["roles in their areas"]
        ask = (f"Put forward {who} for {roles[0]}"
               + (", and ask whether they would pass the profiles to the hiring manager." if hr else
                  ", and ask for a referral or an introduction to the hiring manager."))
    elif extra:
        kind = "relationship"
        ask = (f"{why} No student ranks it near the top yet, so build the relationship: ask "
               f"{first} about upcoming hiring and whether they would look at profiles from the batch.")
    else:
        kind = "relationship"
        ask = (f"No student fits {company} strongly yet. Build the relationship: ask {first} about "
               "upcoming hiring and keep them in touch with the batch.")

    # ---- the shared connection ----
    shared = []
    if contact.get("is_alumnus") == 1:
        detail = ", ".join(x for x in (contact.get("programme"), contact.get("batch")) if isinstance(x, str) and x)
        shared.append(f"{first} is an MDI alumnus" + (f" ({detail})." if detail else "."))
    theirs = " ".join([*(r.get("title", "") + " " + r.get("company", "") for r in contact.get("roles") or []),
                       *(contact.get("expertise") or [])]).lower()
    for f in fit[:3]:
        common = [i for i in f["industries"] if i and i.split()[0].lower() in theirs]
        if common:
            shared.append(f"{f['name'].split()[0]} and {first} have both worked in {common[0].lower()}.")

    # ---- the company now ----
    recent = signals.recent(14)
    rising = recent[(recent["company"] == company) & recent["kind"].isin(["surge", "started_hiring"])] if not recent.empty else recent
    progs = programmes.listing()
    progs_here = (progs[(progs["company"].fillna("").str.lower() == str(company).lower())
                        & (progs["status"] != "closed")] if not progs.empty else progs)
    outreach = pipeline.outreach_list()
    history = outreach[outreach["company_id"] == cid] if not outreach.empty else outreach
    return {
        "company": company, "kind": kind, "ask": ask, "fit": fit, "shared": shared,
        "shortlisted": len(shortlisters),
        "hiring": sorted(((_label(k, entries), int(p)) for k, p in hiring), key=lambda x: -x[1]),
        "rising": [(_label(r.role_family, entries), int(r.previous), int(r.current)) for r in rising.itertuples()],
        "open_roles": len(listed),
        "programmes": list(progs_here["name"])[:4] if not progs_here.empty else [],
        "news": news.for_company(cid, limit=3),
        "owner": pipeline.ownership_map().get(cid),
        "history": history.head(5),
    }
