"""Matches a saved profile against the hiring snapshots. Scoring is pure Python."""
import json
import math
from datetime import date
from pathlib import Path

import pandas as pd
from sqlalchemy import func, select

from ..roles import student_families, cohort_terms
from ..db import companies, engine, hiring_snapshots
from ..tools.llm import LLM

WEIGHTS = {"role_demand": 30, "role_focus": 25, "industry_fit": 25, "activity": 20}
DEMAND_CAP = 120      # matching postings that earn full marks
ACTIVITY_CAP = 300    # total postings that earn full marks
FOCUS_CAP = 0.25      # 25% of hiring in your functions earns full marks

FUNCTION_FAMILIES = {
    "Product Management": ["product", "program"],
    "Growth & Marketing": ["growth"],
    "Consulting & Strategy": ["strategy"],
    "Technology & Engineering": [],
    "Entrepreneurship": ["product", "growth"],
}

GROUP_INDUSTRIES = {
    "fintech": {"banking", "finance", "fintech", "payments", "financial"},
    "global_finance": {"banking", "finance", "fintech", "payments", "financial"},
    "health": {"healthcare", "health", "pharma", "wellness", "medical"},
    "consumer": {"consumer", "retail", "ecommerce", "marketplace"},
    "ai_software": {"software", "technology", "saas", "data", "analytics",
                    "analysis", "ai", "ml"},
    "consulting": {"consulting", "advisory", "strategy", "professional"},
}

EXPLAIN_SYSTEM = """You write one short, factual sentence on why a company suits a candidate.

- Use only the numbers given, and use each number for exactly what its label says.
  'relevant postings' covers several role types combined; never call it product roles.
- Give the strongest reason for the match. If the numbers are weak, say so plainly.
- No flattery and no adverbs like 'perfectly', 'directly' or 'ideally'.
- 30 words maximum."""


def load_profile(path="data/me/profile.json") -> dict:
    p = Path(path)
    if not p.exists():
        raise FileNotFoundError(f"{p} not found. Run scripts/build_profile.py first.")
    return json.loads(p.read_text())


_SNAP: dict = {"day": None, "wide": None}


def _snapshot(day: date | None = None) -> pd.DataFrame:
    """One row per company from the latest count. Reads only that count's rows, and keeps
    them until a newer count arrives, since they're the same for every student."""
    with engine.connect() as conn:
        latest = conn.execute(select(func.max(hiring_snapshots.c.checked_on))).scalar()
    if latest is None:
        raise ValueError("No hiring data. Run scripts/run_hiring.py first.")
    day = day or latest
    if day == latest and _SNAP["day"] == latest:
        wide = _SNAP["wide"].copy()
        wide.attrs["day"] = day
        return wide
    stmt = select(
        companies.c.company_id, companies.c.name, companies.c.grp,
        hiring_snapshots.c.role_family, hiring_snapshots.c.postings,
        hiring_snapshots.c.checked_on,
    ).select_from(hiring_snapshots.join(companies)).where(hiring_snapshots.c.checked_on == day)
    with engine.connect() as conn:
        df = pd.read_sql(stmt, conn)
    if df.empty:
        raise ValueError(f"No hiring counts for {day}.")
    wide = (df.pivot_table(index=["company_id", "name", "grp"], columns="role_family",
                           values="postings", aggfunc="first")
            .fillna(0).astype(int).reset_index())
    wide.attrs["day"] = day
    if day == latest:
        _SNAP.update(day=latest, wide=wide.copy())
    return wide


def _scaled(value: float, cap: float) -> float:
    if value <= 0:
        return 0.0
    return min(1.0, math.log1p(value) / math.log1p(cap))


def target_families(profile: dict, student_id: str | None = None) -> list[str]:
    """The student's own role terms. Falls back to the function map if absent."""
    if student_id:
        fams = student_families(student_id)
        if fams:
            return fams
    functions = [profile["primary_function"]] + profile.get("secondary_functions", [])
    out = []
    for f in functions:
        for fam in FUNCTION_FAMILIES.get(f, []):
            if fam not in out:
                out.append(fam)
    return out


def score_company(row, profile: dict, families: list[str]) -> dict:
    matching = sum(int(row[f]) for f in families if f in row.index)
    total = int(row["all_roles"])

    role_demand = _scaled(matching, DEMAND_CAP)
    # Postings can exceed all_roles when a title matches outside the India count,
    # so cap the share at 1.
    share = min(matching / total, 1.0) if total else 0.0
    role_focus = min(1.0, share / FOCUS_CAP)
    activity = _scaled(total, ACTIVITY_CAP)

    mine = set()
    for industry in profile.get("industries", []):
        mine.update(w.strip().lower() for w in industry.split())
    theirs = GROUP_INDUSTRIES.get(row["grp"], set())
    industry_fit = min(1.0, len(mine & theirs) / 2) if theirs else 0.0

    parts = {"role_demand": role_demand, "role_focus": role_focus,
             "industry_fit": industry_fit, "activity": activity}
    return {
        "company_id": int(row["company_id"]), "company": row["name"], "group": row["grp"],
        "score": round(sum(parts[k] * WEIGHTS[k] for k in WEIGHTS), 1),
        **{f"{k}_pts": round(parts[k] * WEIGHTS[k], 1) for k in WEIGHTS},
        "relevant": matching, "total_postings": total,
        "share_pct": round(share * 100, 1),
        **{f"n_{f}": int(row[f]) for f in families if f in row.index},
    }


def rank(profile: dict | None = None, day: date | None = None,
         student_id: str | None = None) -> pd.DataFrame:
    profile = profile or load_profile()["profile"]
    families = target_families(profile, student_id)
    snap = _snapshot(day)
    out = (pd.DataFrame([score_company(r, profile, families) for _, r in snap.iterrows()])
           .sort_values("score", ascending=False).reset_index(drop=True))
    out.attrs["day"] = snap.attrs["day"]
    out.attrs["families"] = families
    return out


def explain(ranked: pd.DataFrame, profile: dict, top: int = 10,
            llm: LLM | None = None) -> pd.DataFrame:
    llm = llm or LLM()
    families = ", ".join(ranked.attrs.get("families", []))
    notes = []
    for _, r in ranked.head(top).iterrows():
        facts = (
            f"Candidate: {profile['headline']}\n"
            f"Primary function: {profile['primary_function']}\n"
            f"Company: {r['company']} ({r['group']})\n"
            f"India postings in the last 30 days: {r['total_postings']} in total.\n"
            f"Of those, {r['relevant']} are relevant postings, meaning the role "
            f"families {families} combined. That is {r['share_pct']}% of its hiring.\n"
            f"Breakdown: product {r['n_product']}, program {r['n_program']}, "
            f"growth {r['n_growth']}, strategy {r['n_strategy']}.")
        try:
            notes.append(llm.text(EXPLAIN_SYSTEM, facts).strip())
        except Exception as e:
            notes.append(f"(no explanation: {type(e).__name__})")
    result = ranked.head(top).copy()
    result["why"] = notes
    return result

def load_student(student_id: str) -> dict:
    """Profile from the students table, replacing the JSON file."""
    from ..students import get
    return get(student_id)["profile"]