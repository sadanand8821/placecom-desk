"""Records token use per model per day, so the budget is visible before it runs out."""
from datetime import date

import pandas as pd
from sqlalchemy import (Column, Date, Integer, String, Table, UniqueConstraint,
                        insert, select, update)

from .db import engine, meta

DAILY_BUDGET = 200_000   # Groq free tier, per model

llm_usage = Table(
    "llm_usage", meta,
    Column("id", Integer, primary_key=True),
    Column("day", Date, nullable=False),
    Column("model", String(80), nullable=False),
    Column("tokens_in", Integer, nullable=False, default=0),
    Column("tokens_out", Integer, nullable=False, default=0),
    Column("calls", Integer, nullable=False, default=0),
    Column("rate_limited", Integer, nullable=False, default=0),
    UniqueConstraint("day", "model"),
    extend_existing=True,
)


def record(model: str, tokens_in: int = 0, tokens_out: int = 0,
           limited: bool = False) -> None:
    today = date.today()
    with engine.begin() as conn:
        row = conn.execute(select(llm_usage).where(
            llm_usage.c.day == today, llm_usage.c.model == model)).mappings().first()
        if row:
            conn.execute(update(llm_usage).where(llm_usage.c.id == row["id"]).values(
                tokens_in=row["tokens_in"] + tokens_in,
                tokens_out=row["tokens_out"] + tokens_out,
                calls=row["calls"] + 1,
                rate_limited=row["rate_limited"] + int(limited)))
        else:
            conn.execute(insert(llm_usage).values(
                day=today, model=model, tokens_in=tokens_in, tokens_out=tokens_out,
                calls=1, rate_limited=int(limited)))


def today_usage() -> pd.DataFrame:
    with engine.connect() as conn:
        df = pd.read_sql(select(llm_usage).where(llm_usage.c.day == date.today()), conn)
    if df.empty:
        return df
    df["total"] = df["tokens_in"] + df["tokens_out"]
    df["used_pct"] = (df["total"] / DAILY_BUDGET * 100).round(1)
    df["remaining"] = (DAILY_BUDGET - df["total"]).clip(lower=0)
    return df[["model", "calls", "total", "used_pct", "remaining", "rate_limited"]]


def headroom(model: str) -> int:
    df = today_usage()
    if df.empty or model not in set(df["model"]):
        return DAILY_BUDGET
    return int(df.loc[df["model"] == model, "remaining"].iloc[0])
