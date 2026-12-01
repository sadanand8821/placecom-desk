"""Each student's shortlist: up to 15 companies, in the student's own order."""
from datetime import datetime

from sqlalchemy import (BigInteger, Column, DateTime, Integer, MetaData, String, Table,
                        delete, func, insert, select, update)

from .db import engine

LIMIT = 15
_meta = MetaData()
shortlist = Table(
    "student_shortlist", _meta,
    Column("student_id", String(64), primary_key=True),
    Column("company_id", BigInteger, primary_key=True),
    Column("position", Integer, nullable=False),
    Column("added_at", DateTime, nullable=False),
)
_meta.create_all(engine, checkfirst=True)


class ShortlistFull(Exception):
    pass


def get(sid) -> list[int]:
    with engine.connect() as conn:
        return [int(c) for (c,) in conn.execute(
            select(shortlist.c.company_id).where(shortlist.c.student_id == str(sid))
            .order_by(shortlist.c.position)).all()]


def add(sid, cid) -> None:
    ids = get(sid)
    if int(cid) in ids:
        return
    if len(ids) >= LIMIT:
        raise ShortlistFull(f"The shortlist already has {LIMIT} companies.")
    with engine.begin() as conn:
        conn.execute(insert(shortlist).values(student_id=str(sid), company_id=int(cid),
                                              position=len(ids), added_at=datetime.now()))


def reorder(sid, ordered: list[int]) -> None:
    with engine.begin() as conn:
        for i, cid in enumerate(ordered):
            conn.execute(update(shortlist).where(shortlist.c.student_id == str(sid),
                                                 shortlist.c.company_id == int(cid))
                         .values(position=i))


def remove(sid, cid) -> None:
    with engine.begin() as conn:
        conn.execute(delete(shortlist).where(shortlist.c.student_id == str(sid),
                                             shortlist.c.company_id == int(cid)))
    reorder(sid, get(sid))


def totals() -> dict[int, int]:
    """How many students shortlisted each company. Counts only, never names."""
    with engine.connect() as conn:
        return {int(c): int(n) for c, n in conn.execute(
            select(shortlist.c.company_id, func.count()).group_by(shortlist.c.company_id)).all()}
