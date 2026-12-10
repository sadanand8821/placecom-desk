"""Records token use per model per day, so the budget is visible before it runs out. Gemini
is paid per token, so its spend in dollars is worked out here too and capped per day and in
total."""
from datetime import date

import pandas as pd
from sqlalchemy import (Column, Date, Integer, String, Table, UniqueConstraint,
                        insert, select, update)

from .config import (GEMINI_DAILY_CALLS, GEMINI_DAILY_TOKENS, GEMINI_DAILY_USD,
                     GEMINI_PRICES, GEMINI_TOTAL_USD)
from .db import engine, meta

DAILY_BUDGET = 200_000          # Groq free tier, per model
PRICE_CHANGE = date(2027, 1, 1)
UNKNOWN_PRICE = (2.0, 10.0)     # for a Gemini model missing from the price table; errs high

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


def is_gemini(model: str) -> bool:
    return model.startswith("gemini")


def daily_budget(model: str) -> int:
    return GEMINI_DAILY_TOKENS if is_gemini(model) else DAILY_BUDGET


def price(model: str, day: date) -> tuple[float, float]:
    p = GEMINI_PRICES.get(model)
    if not p:
        return UNKNOWN_PRICE
    return p["from_2027"] if day >= PRICE_CHANGE else p["until_2026"]


def cost(model: str, tokens_in: int, tokens_out: int, day: date | None = None) -> float:
    """Dollars for a Gemini call or day; Groq costs nothing here."""
    if not is_gemini(model):
        return 0.0
    pin, pout = price(model, day or date.today())
    return (tokens_in * pin + tokens_out * pout) / 1_000_000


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
    budget = df["model"].map(daily_budget)
    df["used_pct"] = (df["total"] / budget * 100).round(1)
    df["remaining"] = (budget - df["total"]).clip(lower=0)
    df["usd"] = [round(cost(m, i, o), 4)
                 for m, i, o in zip(df["model"], df["tokens_in"], df["tokens_out"])]
    return df[["model", "calls", "total", "used_pct", "remaining", "rate_limited", "usd"]]


def headroom(model: str) -> int:
    df = today_usage()
    if df.empty or model not in set(df["model"]):
        return daily_budget(model)
    return int(df.loc[df["model"] == model, "remaining"].iloc[0])


def gemini_spend() -> dict:
    """Gemini dollars and calls today, and dollars across every day recorded."""
    with engine.connect() as conn:
        rows = conn.execute(select(llm_usage.c.day, llm_usage.c.model, llm_usage.c.tokens_in,
                                   llm_usage.c.tokens_out, llm_usage.c.calls)
                            .where(llm_usage.c.model.like("gemini%"))).all()
    today = date.today()
    return {"today_usd": round(sum(cost(m, i, o, d) for d, m, i, o, _ in rows
                                   if d == today), 4),
            "total_usd": round(sum(cost(m, i, o, d) for d, m, i, o, _ in rows), 4),
            "today_calls": sum(c for d, _, _, _, c in rows if d == today)}


def gemini_allowance(estimated_usd: float = 0.0) -> tuple[bool, str]:
    """Whether one more Gemini call of about this cost stays inside every cap."""
    s = gemini_spend()
    if s["today_calls"] >= GEMINI_DAILY_CALLS:
        return False, f"Gemini daily call cap reached ({GEMINI_DAILY_CALLS} calls)"
    if s["today_usd"] + estimated_usd > GEMINI_DAILY_USD:
        return False, (f"Gemini daily spend cap reached (${s['today_usd']:.2f} of "
                       f"${GEMINI_DAILY_USD:.2f})")
    if s["total_usd"] + estimated_usd > GEMINI_TOTAL_USD:
        return False, (f"Gemini total spend cap reached (${s['total_usd']:.2f} of "
                       f"${GEMINI_TOTAL_USD:.2f})")
    return True, ""