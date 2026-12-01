"""Hiring news from public feeds: headlines, links and our own one-line summaries.
Articles themselves are never fetched or stored."""
import re
from datetime import datetime, timedelta
from difflib import SequenceMatcher

import pandas as pd
from sqlalchemy import Column, DateTime, Float, Integer, String, Table, Text, insert, select, update

from .db import companies, engine, meta

news_items = Table(
    "news_items", meta,
    Column("id", Integer, primary_key=True),
    Column("title_key", String(300), nullable=False, unique=True),
    Column("title", String(400), nullable=False),
    Column("url", String(1000), nullable=False),
    Column("source", String(120)),
    Column("feed", String(80)),
    Column("published", DateTime),
    Column("fetched_at", DateTime, nullable=False),
    Column("snippet", Text),
    Column("scored", Integer, nullable=False, default=0),
    Column("relevant", Integer),
    Column("kind", String(30)),
    Column("mba_relevance", String(10)),
    Column("company_name", String(200)),
    Column("company_id", Integer),
    Column("summary", Text),
    Column("score", Float),
    Column("also_covered", Integer, nullable=False, default=0),
    extend_existing=True,
)
news_items.create(engine, checkfirst=True)

REL = {"high": 3.0, "medium": 2.0, "low": 1.0}
KIND_WEIGHT = {"hiring_plans": 1.0, "campus": 1.0, "programme": 1.0,
               "freeze_or_layoffs": 0.6, "appointment": 0.2, "other": 0.0}
_SUFFIX = re.compile(r"\b(ltd|limited|pvt|private|inc|llp|india|technologies|technology|"
                     r"services|group|corp|corporation|co)\b\.?", re.I)


def title_key(title: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (title or "").lower()).strip()[:300]


def base_score(rel: str, kind: str, tracked: bool) -> float:
    return REL.get(rel, 0) + KIND_WEIGHT.get(kind, 0) + (2.0 if tracked else 0)


def add_items(items: list[dict]) -> tuple[int, int]:
    """Stores new headlines; the same story from another outlet only raises its count."""
    now, new, merged = datetime.now(), 0, 0
    with engine.begin() as conn:
        recent = conn.execute(select(news_items.c.id, news_items.c.title_key, news_items.c.source)
                              .where(news_items.c.fetched_at >= now - timedelta(days=3))).all()
        seen = {k: (i, s) for i, k, s in recent}
        for it in items:
            key = title_key(it["title"])
            if len(key) < 12:
                continue
            hit = seen.get(key)
            if hit is None:
                hit = next((v for k, v in seen.items()
                            if SequenceMatcher(None, key, k).ratio() >= 0.86), None)
            if hit is None and conn.execute(select(news_items.c.id).where(
                    news_items.c.title_key == key)).first():
                merged += 1
                continue
            if hit:
                if it.get("source") and it["source"] != hit[1]:
                    conn.execute(update(news_items).where(news_items.c.id == hit[0])
                                 .values(also_covered=news_items.c.also_covered + 1))
                merged += 1
                continue
            rid = conn.execute(insert(news_items).values(
                title_key=key, title=it["title"][:400], url=it["url"][:1000],
                source=(it.get("source") or "")[:120], feed=it["feed"][:80],
                published=it.get("published"), fetched_at=now,
                snippet=(it.get("snippet") or "")[:600], scored=0, also_covered=0,
            )).inserted_primary_key[0]
            seen[key] = (rid, it.get("source"))
            new += 1
    return new, merged


def unscored(limit: int = 25) -> list[dict]:
    with engine.connect() as conn:
        return [dict(r) for r in conn.execute(
            select(news_items.c.id, news_items.c.title, news_items.c.source, news_items.c.snippet)
            .where(news_items.c.scored == 0).order_by(news_items.c.fetched_at.desc())
            .limit(limit)).mappings()]


def save_verdicts(batch_ids: list[int], verdicts: dict) -> None:
    with engine.begin() as conn:
        for i in batch_ids:
            v = verdicts.get(i)
            values = {"scored": 1}
            if v:
                values.update(relevant=int(v["relevant"]), kind=v["kind"],
                              mba_relevance=v["mba_relevance"], company_name=v["company_name"],
                              company_id=v["company_id"], summary=v["summary"], score=v["score"])
            conn.execute(update(news_items).where(news_items.c.id == i).values(**values))


def _norm_company(name: str | None) -> str:
    return " ".join(_SUFFIX.sub(" ", re.sub(r"[^\w\s]", " ", (name or "").lower())).split())


def company_index() -> dict:
    with engine.connect() as conn:
        rows = conn.execute(select(companies.c.company_id, companies.c.name)).all()
    return {_norm_company(n): (int(c), n) for c, n in rows if _norm_company(n)}


def match_company(name: str | None, title: str, index: dict):
    key = _norm_company(name)
    if key and key in index:
        return index[key]
    text = f" {_norm_company(title)} "
    return next((v for k, v in index.items() if len(k) >= 4 and f" {k} " in text), None)


def _ranked(df: pd.DataFrame) -> pd.DataFrame:
    if df.empty:
        return df
    published = pd.to_datetime(df["published"]).fillna(pd.to_datetime(df["fetched_at"]))
    hours = ((datetime.now() - published).dt.total_seconds() / 3600).clip(lower=0)
    df = df.assign(when=published,
                   rank=df["score"].fillna(0) + (2 - hours / 12).clip(lower=0)
                   + df["also_covered"].clip(upper=3) * 0.3)
    return df


_STOP = {"says", "with", "from", "that", "this", "after", "amid", "over", "into",
         "their", "will", "only", "more", "news", "report", "india", "indian"}


def _key_words(title: str) -> set:
    return {w for w in re.findall(r"[a-z0-9]+", (title or "").lower())
            if len(w) > 3 and w not in _STOP}


def _collapse(df: pd.DataFrame) -> pd.DataFrame:
    """One row per story: the best-ranked version stays, the rest raise its count."""
    keep, kept = [], []
    for i, r in df.iterrows():
        words = _key_words(r["title"])
        company = str(r["company_name"]).lower() if pd.notna(r["company_name"]) else ""
        dup = None
        for j, (kw, kc) in enumerate(kept):
            overlap = len(words & kw) / max(1, len(words | kw))
            if overlap >= 0.5 or (company and company == kc and overlap >= 0.25):
                dup = j
                break
        if dup is None:
            keep.append(i)
            kept.append((words, company))
        else:
            df.at[keep[dup], "also_covered"] = df.at[keep[dup], "also_covered"] + 1
    return df.loc[keep]


def listing(days: int = 7) -> pd.DataFrame:
    with engine.connect() as conn:
        df = pd.read_sql(select(news_items).where(
            news_items.c.relevant == 1,
            news_items.c.fetched_at >= datetime.now() - timedelta(days=days + 2)), conn)
    df = _ranked(df)
    if df.empty:
        return df
    df["summary"] = df["summary"].fillna("")
    df = df[df["when"] >= datetime.now() - timedelta(days=days)]
    df = df.sort_values("rank", ascending=False)
    return _collapse(df).reset_index(drop=True)


def top(hours: int = 36, limit: int = 10) -> pd.DataFrame:
    df = listing(days=3)
    if df.empty:
        return df
    df = df[(df["when"] >= datetime.now() - timedelta(hours=hours))
            & df["mba_relevance"].isin(["high", "medium"])]
    return df.sort_values("rank", ascending=False).head(limit).reset_index(drop=True)


def for_company(company_id: int, limit: int = 3) -> pd.DataFrame:
    with engine.connect() as conn:
        return pd.read_sql(select(news_items).where(
            news_items.c.relevant == 1, news_items.c.company_id == company_id)
            .order_by(news_items.c.fetched_at.desc()).limit(limit), conn)


def when_label(dt) -> str:
    if dt is None or pd.isna(dt):
        return ""
    dt = pd.to_datetime(dt).to_pydatetime()
    hours = (datetime.now() - dt).total_seconds() / 3600
    if hours < 1:
        return "just now"
    if hours < 24:
        return f"{int(hours)}h ago"
    if hours < 48:
        return "yesterday"
    return f"{dt.day} {dt:%b}"
