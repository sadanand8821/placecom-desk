"""Jobs from other platforms (Adzuna for now), kept apart from Crustdata's listings.
They carry negative ids in rankings so the two never clash."""
import re
import zlib
from datetime import datetime, timedelta

import pandas as pd
from sqlalchemy import (Column, DateTime, Integer, String, Table, Text, UniqueConstraint,
                        insert, select, update)

from .db import engine, meta

external_jobs = Table(
    "external_jobs", meta,
    Column("id", Integer, primary_key=True),
    Column("source", String(20), nullable=False),
    Column("ext_id", String(80), nullable=False),
    Column("title", String(300), nullable=False),
    Column("company_name", String(200)),
    Column("company_id", Integer),
    Column("city", String(120)),
    Column("url", String(1000), nullable=False),
    Column("snippet", Text),
    Column("salary_min", Integer),
    Column("salary_max", Integer),
    Column("posted", DateTime),
    Column("role_family", String(50)),
    Column("status", String(10), nullable=False, default="open"),
    Column("first_seen", DateTime, nullable=False),
    Column("last_seen", DateTime, nullable=False),
    UniqueConstraint("source", "ext_id"),
    extend_existing=True,
)
external_jobs.create(engine, checkfirst=True)
STALE_DAYS = 7


def company_key(name: str | None) -> int:
    """A stable negative id for employers we don't track, so 'other roles here' still works."""
    return -(zlib.crc32(re.sub(r"[^a-z0-9]", "", (name or "").lower()).encode()) % 10**9 + 1)


def upsert(rows: list[dict]) -> tuple[int, int]:
    now, added, updated = datetime.now(), 0, 0
    with engine.begin() as conn:
        for r in rows:
            hit = conn.execute(select(external_jobs.c.id).where(
                external_jobs.c.source == r["source"], external_jobs.c.ext_id == r["ext_id"])).first()
            if hit:
                conn.execute(update(external_jobs).where(external_jobs.c.id == hit[0])
                             .values(**{k: v for k, v in r.items() if k not in ("source", "ext_id")},
                                     status="open", last_seen=now))
                updated += 1
            else:
                conn.execute(insert(external_jobs).values(**r, status="open",
                                                          first_seen=now, last_seen=now))
                added += 1
    return added, updated


def close_stale() -> int:
    with engine.begin() as conn:
        return conn.execute(update(external_jobs).where(
            external_jobs.c.status == "open",
            external_jobs.c.last_seen < datetime.now() - timedelta(days=STALE_DAYS))
            .values(status="closed")).rowcount


def open_frame() -> pd.DataFrame:
    """Open external jobs, shaped like the Crustdata listings the job scorer reads."""
    with engine.connect() as conn:
        df = pd.read_sql(select(external_jobs).where(external_jobs.c.status == "open"), conn)
    if df.empty:
        return df
    return pd.DataFrame({
        "job_id": -df["id"], "company_id": df["company_id"].astype(int),
        "company": df["company_name"].fillna("Unknown employer"), "title": df["title"],
        "role_family": df["role_family"], "city": df["city"], "url": df["url"],
        "description": df["snippet"].fillna(""), "status": "open",
        "first_seen": df["first_seen"], "source": df["source"],
    })


def get(job_id: int) -> dict:
    with engine.connect() as conn:
        row = conn.execute(select(external_jobs).where(external_jobs.c.id == -int(job_id))).mappings().first()
    if not row:
        raise KeyError(job_id)
    return {"title": row["title"], "company": row["company_name"], "url": row["url"],
            "city": row["city"], "description": row["snippet"] or "", "source": row["source"]}
