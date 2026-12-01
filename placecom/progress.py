"""Which study-plan topics a student has finished, per brief."""
from datetime import datetime

from sqlalchemy import (BigInteger, Column, DateTime, Integer, String, Table, Text,
                        UniqueConstraint, delete, insert, select)

from .db import engine, meta

brief_progress = Table(
    "brief_progress", meta,
    Column("id", Integer, primary_key=True),
    Column("student_id", String(30), nullable=False),
    Column("job_id", BigInteger, nullable=False),
    Column("topic", Text, nullable=False),
    Column("done_at", DateTime, nullable=False),
    UniqueConstraint("student_id", "job_id", "topic"),
    extend_existing=True,
)
brief_progress.create(engine, checkfirst=True)


def done_topics(student_id: str, job_id: int) -> set[str]:
    with engine.connect() as conn:
        return {t for (t,) in conn.execute(select(brief_progress.c.topic).where(
            brief_progress.c.student_id == student_id,
            brief_progress.c.job_id == job_id)).all()}


def set_done(student_id: str, job_id: int, topic: str, done: bool) -> None:
    with engine.begin() as conn:
        conn.execute(delete(brief_progress).where(
            brief_progress.c.student_id == student_id,
            brief_progress.c.job_id == job_id, brief_progress.c.topic == topic))
        if done:
            conn.execute(insert(brief_progress).values(
                student_id=student_id, job_id=job_id, topic=topic, done_at=datetime.now()))
