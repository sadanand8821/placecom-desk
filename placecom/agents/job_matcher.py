"""Scores individual listings against a student. Pure Python, no AI."""
import math
import re
import time

import pandas as pd
from sqlalchemy import func, select

from ..db import companies, engine, job_listings

WEIGHTS = {"seniority": 25, "keywords": 20, "domain": 25, "family": 15, "company": 15}

GRADUATE = re.compile(
    r"\b(graduate|university|campus|mba|apm|associate product manager|"
    r"leadership program|leadership programme|management trainee)\b", re.I)
SENIORITY = [
    ("entry", re.compile(r"\b(analyst|associate|junior|trainee|intern)\b", re.I)),
    ("mid", re.compile(r"\b(manager|specialist|consultant|engineer|owner)\b", re.I)),
    ("senior", re.compile(r"\b(senior|sr\.?|lead|ii|iii)\b", re.I)),
    ("staff", re.compile(r"\b(staff|principal|group|head|director|vp|vice president|chief)\b", re.I)),
]
SENIORITY_FIT = {"graduate": 1.0, "mid": 0.9, "senior": 0.7,
                 "entry": 0.5, "staff": 0.2, "unknown": 0.6}
STOPWORDS = {"and", "the", "of", "for", "with", "in", "to", "a", "an"}


def seniority_band(title: str) -> str:
    """Graduate programmes win outright; otherwise the most senior signal wins."""
    if GRADUATE.search(title or ""):
        return "graduate"
    band = "unknown"
    for name, pattern in SENIORITY:
        if pattern.search(title or ""):
            band = name
    return band


def family_fit(role_family: str, families: list[str]) -> float:
    """The student's own role terms, best first, decaying by position."""
    if not families:
        return 0.5
    if role_family in families:
        return max(0.4, 1.0 - 0.1 * families.index(role_family))
    return 0.3


def profile_keywords(profile: dict) -> set[str]:
    words = set()
    for skill in profile.get("skills", []):
        for w in re.findall(r"[a-zA-Z][\w+#.]{2,}", skill["name"].lower()):
            if w not in STOPWORDS:
                words.add(w)
    for industry in profile.get("industries", []):
        words.update(w for w in industry.lower().split() if w not in STOPWORDS)
    for role in profile.get("roles", []):
        words.update(re.findall(r"[a-z]{4,}", role["title"].lower()))
    return words


def score_listing(row, keywords: set[str], company_scores: dict,
                  families: list[str], domain: set[str]) -> dict:
    band = seniority_band(row["title"])
    text = row.get("text") or f"{row['title']} {row.get('description') or ''}".lower()

    hits = sorted(w for w in keywords if w in text)
    keyword_fit = 1 - math.exp(-len(hits) / 6)          # smooth, never maxes out early

    dom_hits = sorted(w for w in domain if re.search(rf"\b{re.escape(w)}\b", text))
    domain_fit = (1 - math.exp(-len(dom_hits) / 2)) if domain else 0.5

    parts = {
        "seniority": SENIORITY_FIT[band],
        "keywords": keyword_fit,
        "domain": domain_fit,
        "family": family_fit(row.get("role_family"), families),
        "company": company_scores.get(int(row["company_id"]), 50) / 100,
    }
    return {
        "raw_score": round(sum(parts[k] * WEIGHTS[k] for k in WEIGHTS), 3),
        "band": band,
        "hits": len(hits),
        "matched": ", ".join(hits[:6]),
        "domain_matched": ", ".join(dom_hits[:6]),
        **{f"{k}_pts": round(parts[k] * WEIGHTS[k], 1) for k in WEIGHTS},
    }


def _load(open_only: bool) -> pd.DataFrame:
    stmt = select(
        job_listings.c.job_id, job_listings.c.company_id,
        companies.c.name.label("company"), job_listings.c.title,
        job_listings.c.role_family, job_listings.c.city, job_listings.c.url,
        job_listings.c.description, job_listings.c.status,
        job_listings.c.first_seen,
    ).select_from(job_listings.join(companies))
    if open_only:
        stmt = stmt.where(job_listings.c.status == "open")
    with engine.connect() as conn:
        df = pd.read_sql(stmt, conn)
    df["source"] = "crustdata"
    if open_only:   # add other platforms; where a role exists in both, Crustdata's wins
        from .. import external_jobs
        ext = external_jobs.open_frame()
        if not ext.empty:
            def same(d):
                return (d["company"].fillna("").str.lower().str.replace(r"[^a-z0-9]", "", regex=True)
                        + "|" + d["title"].fillna("").str.lower().str.replace(r"[^a-z0-9]", "", regex=True))
            if not df.empty:
                ext = ext[~same(ext).isin(set(same(df)))]
            df = pd.concat([df, ext], ignore_index=True)
    return df


_POOL: dict = {"key": None, "frame": None}


def _open_pool() -> pd.DataFrame:
    """Open roles from every source, the same for every student. Kept in memory until a role
    is added, updated or closed on any platform."""
    from ..pool_version import pool_version
    key = pool_version()
    if _POOL["key"] != key:
        df = _load(True)
        # lowercased once here, exactly as score_listing would build it
        df["text"] = [f"{t} {d or ''}".lower() for t, d in zip(df["title"], df["description"])]
        _POOL.update(key=key, frame=df)
    return _POOL["frame"].copy()


def rank(profile: dict, company_scores: dict | None = None, open_only: bool = True,
         families: list[str] | None = None, student_id: str | None = None,
         domain: set[str] | None = None) -> pd.DataFrame:
    if student_id:
        from ..roles import student_domain_words, student_families
        families = families if families is not None else student_families(student_id)
        domain = domain if domain is not None else student_domain_words(student_id, profile)
    families, domain = families or [], domain or set()

    df = _open_pool() if open_only else _load(False)
    if df.empty:
        return df

    # Score only the student's own pool, when they have one.
    if families:
        from ..roles import cohort_domains, cohort_terms, domain_matches, title_matches
        terms, domains = cohort_terms(), cohort_domains()
        ordered = [(f, terms[f], domains.get(f)) for f in families if terms.get(f)]
        df["role_family"] = [
            next((f for f, ph, dm in ordered
                  if title_matches(t, ph) and domain_matches(d, dm)), None)
            for t, d in zip(df["title"], df["description"])]
        mine = df[df["role_family"].notna()]
        if not mine.empty:
            df = mine.reset_index(drop=True)

    keywords = profile_keywords(profile)
    scores = pd.DataFrame([score_listing(r, keywords, company_scores or {}, families, domain)
                           for r in df.to_dict("records")])
    out = pd.concat([df.drop(columns=["description", "text"], errors="ignore"), scores], axis=1)
    out = out.sort_values(["raw_score", "hits"], ascending=False).reset_index(drop=True)
    # Spread across the pool; only genuinely identical listings now tie.
    out["score"] = ((out["raw_score"].rank(pct=True) * 100).round(1)
                    if len(out) > 3 else out["raw_score"])
    return out


def deduplicate(df: pd.DataFrame) -> pd.DataFrame:
    """Collapse the same title at the same company into one row, listing its cities."""
    if df.empty:
        return df
    grouped = (df.groupby(["company", "title"], as_index=False)
               .agg(score=("score", "max"), band=("band", "first"),
                    role_family=("role_family", "first"),
                    matched=("matched", "first"),
                    openings=("job_id", "count"),
                    cities=("city", lambda s: ", ".join(
                        sorted({c for c in s if isinstance(c, str)})) or "not stated"),
                    url=("url", "first"), job_id=("job_id", "first")))
    return grouped.sort_values("score", ascending=False).reset_index(drop=True)
