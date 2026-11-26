"""Day-over-day hiring changes per company and role term."""
from datetime import date, datetime, timedelta

import pandas as pd
from sqlalchemy import (Column, Date, DateTime, Integer, String, Table, UniqueConstraint,
                        insert, select)

from .db import companies, engine, hiring_snapshots, meta

POSITIVE = {"surge", "started_hiring"}

signals = Table(
    "signals", meta,
    Column("id", Integer, primary_key=True),
    Column("company_id", Integer, nullable=False),
    Column("role_family", String(60), nullable=False),
    Column("kind", String(20), nullable=False),
    Column("previous", Integer, nullable=False),
    Column("current", Integer, nullable=False),
    Column("detected_on", Date, nullable=False),
    Column("created_at", DateTime, nullable=False),
    UniqueConstraint("company_id", "role_family", "detected_on"),
    extend_existing=True,
)
signals.create(engine, checkfirst=True)


def detect(baseline: str | None = None, min_jump: int = 3, ratio: float = 0.5):
    """Compares the latest snapshot day with the one before it. Returns (signals, d0, d1)."""
    stmt = (select(hiring_snapshots.c.company_id, companies.c.name,
                   hiring_snapshots.c.role_family, hiring_snapshots.c.postings,
                   hiring_snapshots.c.checked_on)
            .select_from(hiring_snapshots.join(companies))
            .where(hiring_snapshots.c.role_family != "all_roles"))
    if baseline:
        stmt = stmt.where(hiring_snapshots.c.checked_on >= date.fromisoformat(baseline))
    with engine.connect() as conn:
        df = pd.read_sql(stmt, conn)
    if df.empty:
        return [], None, None
    days = sorted(df["checked_on"].unique())
    if len(days) < 2:
        return [], None, str(days[-1])
    d0, d1 = days[-2], days[-1]
    prev = df[df["checked_on"] == d0].set_index(["company_id", "role_family"])["postings"]

    found = []
    for r in df[df["checked_on"] == d1].itertuples():
        key = (r.company_id, r.role_family)
        if key not in prev.index:
            continue   # new company or new term: no fair comparison yet
        p, c = int(prev.loc[key]), int(r.postings)
        threshold = max(min_jump, ratio * p)
        if p == 0 and c >= 2:
            kind = "started_hiring"
        elif c - p >= threshold:
            kind = "surge"
        elif p - c >= threshold:
            kind = "drop"
        else:
            continue
        found.append({"company_id": int(r.company_id), "company": r.name,
                      "role_family": r.role_family, "kind": kind,
                      "previous": p, "current": c})
    return found, str(d0), str(d1)


def save(found: list[dict], day: str) -> int:
    """Stores signals once per company, term and day. Returns how many were new."""
    if not found:
        return 0
    when, now, added = date.fromisoformat(day), datetime.now(), 0
    with engine.begin() as conn:
        for s in found:
            if conn.execute(select(signals.c.id).where(
                    signals.c.company_id == s["company_id"],
                    signals.c.role_family == s["role_family"],
                    signals.c.detected_on == when)).first():
                continue
            conn.execute(insert(signals).values(
                company_id=s["company_id"], role_family=s["role_family"], kind=s["kind"],
                previous=s["previous"], current=s["current"],
                detected_on=when, created_at=now))
            added += 1
    return added


def recent(days: int = 14) -> pd.DataFrame:
    since = date.today() - timedelta(days=days)
    stmt = (select(signals.c.detected_on, companies.c.name.label("company"),
                   signals.c.role_family, signals.c.kind, signals.c.previous,
                   signals.c.current)
            .select_from(signals.join(companies,
                                      signals.c.company_id == companies.c.company_id))
            .where(signals.c.detected_on >= since)
            .order_by(signals.c.detected_on.desc()))
    with engine.connect() as conn:
        return pd.read_sql(stmt, conn)
