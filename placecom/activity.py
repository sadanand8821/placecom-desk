"""One table recording what every agent did, and a Run that ties budget to logging."""
import json
import uuid
from contextlib import contextmanager
from datetime import datetime

import pandas as pd
from sqlalchemy import (Column, DateTime, Float, Integer, String, Table, Text,
                        desc, insert, select)

from .budget import Budget, BudgetExceeded
from .db import engine, meta

agent_events = Table(
    "agent_events", meta,
    Column("id", Integer, primary_key=True),
    Column("run_id", String(20), nullable=False),
    Column("pipeline", String(40), nullable=False),
    Column("agent", String(60), nullable=False),
    Column("event", String(30), nullable=False),
    Column("subject_type", String(30)),
    Column("subject_id", String(60)),
    Column("message", Text),
    Column("data_json", Text),
    Column("tokens", Integer, nullable=False, default=0),
    Column("credits", Float, nullable=False, default=0.0),
    Column("at", DateTime, nullable=False),
    extend_existing=True,
)
agent_events.create(engine, checkfirst=True)


def log(run_id: str, pipeline: str, agent: str, event: str, message: str | None = None,
        subject_type: str | None = None, subject_id=None, data: dict | None = None,
        tokens: int = 0, credits: float = 0.0) -> None:
    with engine.begin() as conn:
        conn.execute(insert(agent_events).values(
            run_id=run_id, pipeline=pipeline, agent=agent, event=event,
            subject_type=subject_type,
            subject_id=str(subject_id) if subject_id is not None else None,
            message=(message or "")[:1000] or None,
            data_json=json.dumps(data, default=str) if data else None,
            tokens=int(tokens), credits=float(credits), at=datetime.now()))


def feed(limit: int = 100, run_id: str | None = None) -> pd.DataFrame:
    stmt = select(agent_events).order_by(desc(agent_events.c.id)).limit(limit)
    if run_id:
        stmt = (select(agent_events).where(agent_events.c.run_id == run_id)
                .order_by(agent_events.c.id))
    with engine.connect() as conn:
        return pd.read_sql(stmt, conn)


class Run:
    """One pipeline run: a budget, an id, and a log of every step."""

    def __init__(self, pipeline: str, mode: str | None = None, **limit_overrides):
        self.run_id = uuid.uuid4().hex[:10]
        self.pipeline = pipeline
        self.budget = Budget(mode, **limit_overrides)
        self.status = "running"
        log(self.run_id, pipeline, "run", "started", f"mode={self.budget.mode}")

    @contextmanager
    def step(self, agent: str, subject_type: str | None = None, subject_id=None):
        note = {"message": None, "data": None}
        before = dict(self.budget.used)
        common = dict(subject_type=subject_type, subject_id=subject_id)
        try:
            self.budget.use_step()
            yield note
        except BudgetExceeded as e:
            self.status = "budget_reached"
            log(self.run_id, self.pipeline, agent, "budget_reached", str(e), **common)
            raise
        except Exception as e:
            self.status = "failed"
            log(self.run_id, self.pipeline, agent, "failed",
                f"{type(e).__name__}: {e}", **common)
            raise
        else:
            log(self.run_id, self.pipeline, agent, "finished", note["message"],
                data=note["data"],
                tokens=self.budget.used["tokens"] - before["tokens"],
                credits=self.budget.used["credits"] - before["credits"], **common)

    def finish(self) -> str:
        if self.status == "running":
            self.status = "ok"
        log(self.run_id, self.pipeline, "run", self.status, self.budget.summary())
        return self.status
