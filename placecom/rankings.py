"""Saved rankings per student, so a re-rank can show what changed."""
from datetime import date, datetime

import pandas as pd
from sqlalchemy import (BigInteger, Column, Date, DateTime, Float, Integer, String, Table, Text,
                        delete, insert, select)

from .db import engine, meta

student_rankings = Table(
    "student_rankings", meta,
    Column("id", Integer, primary_key=True),
    Column("student_id", String(30), nullable=False),
    Column("kind", String(10), nullable=False),
    Column("item_id", BigInteger, nullable=False),
    Column("label", Text, nullable=False),
    Column("rank", Integer, nullable=False),
    Column("score", Float, nullable=False),
    Column("ranked_on", Date, nullable=False),
    Column("run_id", String(20)),
    Column("created_at", DateTime, nullable=False),
    extend_existing=True,
)
student_rankings.create(engine, checkfirst=True)

ORDER = {"new": 0, "up": 1, "down": 2, "dropped out": 3}


def save(student_id: str, kind: str, items: list[tuple], run_id: str | None = None) -> None:
    """items: [(item_id, label, score)], best first. Replaces today's ranking."""
    today, now = date.today(), datetime.now()
    with engine.begin() as conn:
        conn.execute(delete(student_rankings).where(
            student_rankings.c.student_id == student_id,
            student_rankings.c.kind == kind,
            student_rankings.c.ranked_on == today))
        if items:
            conn.execute(insert(student_rankings), [
                {"student_id": student_id, "kind": kind, "item_id": int(i),
                 "label": str(label), "rank": n + 1, "score": float(score),
                 "ranked_on": today, "run_id": run_id, "created_at": now}
                for n, (i, label, score) in enumerate(items)])


def changes(student_id: str, kind: str, move: int = 3):
    """Latest ranking against the previous day's. Returns (changes, d0, d1)."""
    with engine.connect() as conn:
        df = pd.read_sql(select(student_rankings).where(
            student_rankings.c.student_id == student_id,
            student_rankings.c.kind == kind), conn)
    if df.empty:
        return pd.DataFrame(), None, None
    days = sorted(df["ranked_on"].unique())
    d1 = days[-1]
    if len(days) < 2:
        return pd.DataFrame(), None, str(d1)
    d0 = days[-2]
    cur = df[df["ranked_on"] == d1].set_index("item_id")
    prev = df[df["ranked_on"] == d0].set_index("item_id")

    rows = []
    for iid, r in cur.iterrows():
        if iid not in prev.index:
            rows.append({"change": "new", "item": r["label"], "now": int(r["rank"]), "was": None})
            continue
        was = int(prev.loc[iid, "rank"])
        if was - r["rank"] >= move:
            rows.append({"change": "up", "item": r["label"], "now": int(r["rank"]), "was": was})
        elif r["rank"] - was >= move:
            rows.append({"change": "down", "item": r["label"], "now": int(r["rank"]), "was": was})
    for iid, r in prev.iterrows():
        if iid not in cur.index:
            rows.append({"change": "dropped out", "item": r["label"], "now": None,
                         "was": int(r["rank"])})
    out = pd.DataFrame(rows)
    if not out.empty:
        out = out.sort_values("change", key=lambda s: s.map(ORDER), kind="stable")
    return out.reset_index(drop=True), str(d0), str(d1)
