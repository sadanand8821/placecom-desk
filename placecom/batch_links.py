"""Batch 39 students who used to work at a company: the warmest way in. Each link records
whether the student agreed to be named. Links without agreement are shown to the committee
only, never on a student's own page."""
import csv
from datetime import datetime

import pandas as pd
from sqlalchemy import (Column, DateTime, Integer, String, Table, UniqueConstraint, delete,
                        insert, select, update)

from . import students as student_store
from .db import companies, engine, meta

batch_links = Table(
    "batch_links", meta,
    Column("id", Integer, primary_key=True),
    Column("company_id", Integer, nullable=False),
    Column("student_id", String(30)),
    Column("student_name", String(200), nullable=False),
    Column("link", String(300)),
    Column("consent", Integer, nullable=False, default=0),
    Column("added_by", String(120)),
    Column("added_at", DateTime, nullable=False),
    Column("updated_at", DateTime, nullable=False),
    UniqueConstraint("company_id", "student_name"),
    extend_existing=True,
)
batch_links.create(engine, checkfirst=True)

YES = {"yes", "y", "true", "1", "agreed"}


def _student_id(name: str) -> str | None:
    """The Placecom student with exactly this name, if there is one."""
    roster = student_store.listing()
    if roster.empty:
        return None
    hit = roster[roster["full_name"].str.strip().str.lower() == name.strip().lower()]
    return str(hit.iloc[0]["student_id"]) if len(hit) == 1 else None


def add(company_id: int, student_name: str, link: str | None = None, consent: bool = False,
        added_by: str | None = None) -> str:
    """Adds or updates one link. Returns 'added' or 'updated'."""
    name, now = " ".join(student_name.split())[:200], datetime.now()
    values = {"link": (link or "").strip()[:300] or None, "consent": int(bool(consent)),
              "student_id": _student_id(name), "updated_at": now}
    with engine.begin() as conn:
        row = conn.execute(select(batch_links.c.id).where(
            batch_links.c.company_id == int(company_id),
            batch_links.c.student_name == name)).first()
        if row:
            conn.execute(update(batch_links).where(batch_links.c.id == row[0]).values(**values))
            return "updated"
        conn.execute(insert(batch_links).values(
            company_id=int(company_id), student_name=name,
            added_by=(added_by or "")[:120] or None, added_at=now, **values))
    return "added"


def set_consent(link_id: int, consent: bool) -> None:
    with engine.begin() as conn:
        conn.execute(update(batch_links).where(batch_links.c.id == int(link_id))
                     .values(consent=int(bool(consent)), updated_at=datetime.now()))


def remove(link_id: int) -> None:
    with engine.begin() as conn:
        conn.execute(delete(batch_links).where(batch_links.c.id == int(link_id)))


def listing(company_ids: list[int] | None = None) -> pd.DataFrame:
    stmt = (select(batch_links, companies.c.name.label("company"))
            .select_from(batch_links.join(companies,
                                          batch_links.c.company_id == companies.c.company_id)))
    if company_ids:
        stmt = stmt.where(batch_links.c.company_id.in_([int(c) for c in company_ids]))
    with engine.connect() as conn:
        return pd.read_sql(stmt.order_by(companies.c.name, batch_links.c.student_name), conn)


def import_csv(path: str, added_by: str) -> tuple[dict, list[str]]:
    """Reads company_domain, student, link, consent. Returns (counts, problems)."""
    with engine.connect() as conn:
        by_domain = {(d or "").lower(): int(c) for c, d in conn.execute(
            select(companies.c.company_id, companies.c.domain)).all()}
    counts, problems = {"added": 0, "updated": 0}, []
    with open(path, newline="", encoding="utf-8-sig") as f:
        for i, r in enumerate(csv.DictReader(f), start=2):
            domain = (r.get("company_domain") or "").strip().lower()
            name = (r.get("student") or "").strip()
            if not name or domain not in by_domain:
                problems.append(f"row {i}: " + ("no student name" if not name
                                                else f"{domain or 'blank domain'} is not tracked"))
                continue
            consent = (r.get("consent") or "").strip().lower() in YES
            counts[add(by_domain[domain], name, r.get("link"), consent, added_by)] += 1
    return counts, problems