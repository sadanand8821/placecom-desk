"""Keeps roles fresh at companies students have shortlisted. Costs 0.03 credits per role read."""
from datetime import datetime, timedelta

import pandas as pd
from sqlalchemy import (BigInteger, Column, DateTime, Integer, MetaData, Table, delete, func,
                        insert, select)

from .. import shortlist as sl
from ..budget import BudgetExceeded
from ..db import engine, hiring_snapshots, job_listings
from ..roles import cohort_terms, student_families
from . import job_lister

STALE_DAYS = 7
PER_COMPANY = 30
_meta = MetaData()
attempts = Table(
    "shortlist_fetches", _meta,
    Column("company_id", BigInteger, primary_key=True),
    Column("fetched_at", DateTime, nullable=False),
    Column("counted", Integer, nullable=False),
)
_meta.create_all(engine, checkfirst=True)


def plan() -> list[dict]:
    terms = cohort_terms()
    with engine.connect() as conn:
        picks = conn.execute(select(sl.shortlist.c.student_id, sl.shortlist.c.company_id)).all()
    wanted: dict[int, dict] = {}
    for sid, cid in picks:
        fams = [f for f in student_families(sid) if f in terms]
        if fams:
            w = wanted.setdefault(int(cid), {"families": set(), "students": 0})
            w["families"].update(fams)
            w["students"] += 1
    if not wanted:
        return []
    ids = list(wanted)
    with engine.connect() as conn:
        snaps = conn.execute(select(hiring_snapshots.c.company_id, hiring_snapshots.c.role_family,
                                    hiring_snapshots.c.postings, hiring_snapshots.c.checked_on)
                             .where(hiring_snapshots.c.company_id.in_(ids))).all()
        tried = {int(c): (pd.to_datetime(at), int(n)) for c, at, n in conn.execute(
            select(attempts.c.company_id, attempts.c.fetched_at, attempts.c.counted)
            .where(attempts.c.company_id.in_(ids))).all()}
    latest: dict[tuple, tuple] = {}
    for cid, fam, n, at in snaps:
        key, at = (int(cid), fam), pd.to_datetime(at)
        if key not in latest or at > latest[key][1]:
            latest[key] = (int(n or 0), at)
    cutoff = pd.Timestamp(datetime.now() - timedelta(days=STALE_DAYS))
    todo = []
    for cid, w in wanted.items():
        fams = sorted(f for f in w["families"] if latest.get((cid, f), (0, None))[0] > 0)
        if not fams:
            continue
        counted = sum(latest[(cid, f)][0] for f in fams)
        last = tried.get(cid)
        why = ("never fetched" if last is None else
               "more postings" if counted > last[1] else
               "a week since the last fetch" if last[0] < cutoff else None)
        if why:
            todo.append({"company_id": cid, "families": fams, "counted": counted,
                         "students": w["students"], "why": why})
    return sorted(todo, key=lambda t: (-t["students"], -t["counted"]))


def run(client, credit_cap: float = 1.5) -> dict:
    todo = plan()
    fetched = added = closed = 0
    errors: list[str] = []
    for item in todo:
        if client.credits_used() >= credit_cap:
            break
        try:
            r = job_lister.run([item["company_id"]], families=item["families"], client=client,
                               per_request=max(1, min(PER_COMPANY, item["counted"])),
                               credit_cap=credit_cap)
        except BudgetExceeded:
            break
        except Exception as e:
            errors.append(f"{item['company_id']}: {str(e)[:160]}")
            continue
        errors += r["errors"]
        with engine.begin() as conn:
            conn.execute(delete(attempts).where(attempts.c.company_id == item["company_id"]))
            conn.execute(insert(attempts).values(company_id=item["company_id"],
                                                 fetched_at=datetime.now(),
                                                 counted=item["counted"]))
        fetched += 1
        added += r["added"]
        closed += r["closed"]
        print(f"  {item['company_id']} ({item['why']}, {item['students']} students): "
              f"{r['added']} new, {r['updated']} known, {r['closed']} closed")
    return {"planned": len(todo), "fetched": fetched, "added": added, "closed": closed,
            "errors": errors}
