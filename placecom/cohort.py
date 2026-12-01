"""Coordinators, readiness and demand across the batch. Everything here is worked out from
data already stored, except the optional title suggestions (small model) and discovery (free)."""
import json
import time
from datetime import datetime

import pandas as pd
from pydantic import BaseModel, Field
from sqlalchemy import (Column, DateTime, Integer, String, Table, Text, UniqueConstraint, delete,
                        func, insert, select, update)

from . import students as student_store
from .db import companies, engine, hiring_snapshots, job_listings, members, meta
from .rankings import student_rankings
from .roles import (_phrase, _words, cohort_entries, domain_matches, normalise_title, overview,
                    student_terms, term_key, title_matches)

student_coordinators = Table(
    "student_coordinators", meta,
    Column("id", Integer, primary_key=True),
    Column("student_id", String(30), nullable=False, unique=True),
    Column("member_id", Integer, nullable=False),
    Column("assigned_at", DateTime, nullable=False),
    extend_existing=True,
)
placecom_suggestions = Table(
    "placecom_suggestions", meta,
    Column("id", Integer, primary_key=True),
    Column("student_id", String(30), nullable=False),
    Column("title", String(200), nullable=False),
    Column("why", Text),
    Column("from_member", String(120)),
    Column("status", String(12), nullable=False, default="pending"),
    Column("created_at", DateTime, nullable=False),
    UniqueConstraint("student_id", "title"),
    extend_existing=True,
)
for _t in (student_coordinators, placecom_suggestions):
    _t.create(engine, checkfirst=True)


# ---------- coordinators ----------

def coordinator_map(conn=None) -> dict[str, str]:
    if conn is None:
        with engine.connect() as c:
            return coordinator_map(c)
    return dict(conn.execute(select(student_coordinators.c.student_id, members.c.name)
                             .select_from(student_coordinators.join(
                                 members, student_coordinators.c.member_id == members.c.member_id))).all())


def assign(student_id: str, member_id: int | None) -> None:
    with engine.begin() as conn:
        conn.execute(delete(student_coordinators).where(student_coordinators.c.student_id == student_id))
        if member_id:
            conn.execute(insert(student_coordinators).values(
                student_id=student_id, member_id=int(member_id), assigned_at=datetime.now()))


# ---------- demand ----------

def coverage(conn=None) -> dict[str, tuple[int, int]]:
    """{term key: (companies posting, postings)} from the latest hiring count."""
    if conn is None:
        with engine.connect() as c:
            return coverage(c)
    day = conn.execute(select(func.max(hiring_snapshots.c.checked_on))).scalar()
    if day is None:
        return {}
    rows = conn.execute(select(hiring_snapshots.c.role_family, func.count(),
                               func.sum(hiring_snapshots.c.postings))
                        .where(hiring_snapshots.c.checked_on == day,
                               hiring_snapshots.c.postings > 0)
                        .group_by(hiring_snapshots.c.role_family)).all()
    return {k: (int(c), int(p or 0)) for k, c, p in rows}


_POOL: dict = {"key": None, "value": None, "listed_key": None, "listed": None}


def _listing_key():
    """Changes whenever a role is added, updated or closed, on Crustdata or Adzuna."""
    from .pool_version import pool_version
    return pool_version()


def _prepared(key) -> list[tuple[str, str]]:
    """Every open title and description, cleaned once, exactly as title_matches and
    domain_matches clean them."""
    if _POOL["listed_key"] != key:
        from .external_jobs import external_jobs
        with engine.connect() as conn:
            listed = conn.execute(select(job_listings.c.title, job_listings.c.description)
                                  .where(job_listings.c.status == "open")).all()
            listed += conn.execute(select(external_jobs.c.title, external_jobs.c.snippet)
                                   .where(external_jobs.c.status == "open")).all()
        _POOL.update(listed_key=key, listed=[(f" {_phrase(t or '')} ",
                                              f" {' '.join(_words(d or ''))} ")
                                             for t, d in listed])
    return _POOL["listed"]


def pool_counts() -> dict[str, int]:
    """{term key: open roles stored that match it}, from Crustdata and Adzuna. Kept until a
    role changes on either platform or a student's titles change."""
    key = _listing_key()
    entries = cohort_entries()
    sig = (key, tuple(sorted(entries.items(), key=lambda kv: kv[0])))
    if _POOL["key"] == sig:
        return dict(_POOL["value"])
    listed = _prepared(key)
    out = {}
    for k, (term, domain) in entries.items():
        p = _phrase(term)
        if not p:
            out[k] = 0
            continue
        needle = f" {p} "
        if domain:
            dp = " ".join(_words(domain))
            dneedle = f" {dp} "
            out[k] = (sum(1 for t, d in listed if needle in t and dneedle in d) if dp else 0)
        else:
            out[k] = sum(1 for t, d in listed if needle in t)
    _POOL.update(key=sig, value=out)
    return dict(out)


# ---------- readiness ----------

def evaluate_all() -> pd.DataFrame:
    roster = student_store.listing()
    if roster.empty:
        return pd.DataFrame()
    pool = pool_counts()
    with engine.connect() as conn:   # one connection for everything below
        cov, coord = coverage(conn), coordinator_map(conn)
        recs = student_store.get_many(list(roster["student_id"]), conn)
        set_up = {s for (s,) in conn.execute(select(student_rankings.c.student_id).distinct()).all()}
        tops = pd.read_sql(select(student_rankings.c.student_id, student_rankings.c.label,
                                  student_rankings.c.ranked_on)
                           .where(student_rankings.c.kind == "company", student_rankings.c.rank == 1), conn)
    top_by = (tops.sort_values("ranked_on").groupby("student_id")["label"].last().to_dict()
              if not tops.empty else {})
    rows = []
    for r in roster.itertuples():
        rec = recs[r.student_id]
        pairs = student_terms(json.dumps(rec["role_detail"]), json.dumps(rec["profile"]))
        keys = [term_key(t, d) for t, d in pairs]
        labels = {term_key(t, d): (f"{t} in {d}" if d else t) for t, d in pairs}
        with_demand = [k for k in keys if cov.get(k, (0, 0))[1] > 0]
        dead = [labels[k] for k in keys if cov.get(k, (0, 0))[1] == 0]
        generic = [x["title"] for x in rec["role_detail"] if not normalise_title(x["title"])]
        matching = sum(pool.get(k, 0) for k in keys)
        conflicts = len(rec.get("conflicts") or [])
        reasons = []
        if not with_demand:
            reasons.append("none of their titles has postings at tracked companies")
        if matching < 5:
            reasons.append(f"only {matching} matching open roles")
        if reasons:
            status = "risk"
        else:
            if len(with_demand) < 3:
                reasons.append(f"only {len(with_demand)} titles with postings")
            if matching < 20:
                reasons.append(f"{matching} matching open roles")
            if dead:
                reasons.append(f"{len(dead)} {'title' if len(dead) == 1 else 'titles'} with no postings")
            if generic:
                reasons.append(f"{len(generic)} too generic to search")
            if conflicts >= 3:
                reasons.append(f"{conflicts} document conflicts")
            if r.student_id not in set_up:
                reasons.append("not set up yet")
            status = "attention" if reasons else "ready"
        rows.append({
            "student_id": r.student_id, "name": r.full_name,
            "function": r.primary_function or "Unrecorded function",
            "years": (r.total_experience_months or 0) / 12,
            "labels": [labels[k] for k in keys], "dead": dead, "generic": generic,
            "with_demand": len(with_demand), "matching": matching, "conflicts": conflicts,
            "set_up": r.student_id in set_up, "top_company": top_by.get(r.student_id),
            "coordinator": coord.get(r.student_id), "status": status, "reasons": reasons,
        })
    return pd.DataFrame(rows)


def demand_table(student_ids: list[str] | None = None):
    """Each target role: students who want it, postings and companies. Returns (table, x_mid, y_mid)."""
    cov, ov = coverage(), overview()
    if ov.empty:
        return pd.DataFrame(), 2, 10
    if student_ids is not None:
        ov = ov[ov["student_id"].isin(student_ids)]
    rows = []
    for key, (term, domain) in cohort_entries().items():
        wanting = ov[ov["key"] == key]
        if wanting.empty:
            continue
        c, p = cov.get(key, (0, 0))
        rows.append({"key": key, "label": f"{term} in {domain}" if domain else term,
                     "students": wanting["student_id"].nunique(),
                     "student_ids": sorted(wanting["student_id"].unique()),
                     "who": ", ".join(sorted({n.replace('Dr. ', '').split()[0] for n in wanting["student"]})),
                     "postings": p, "companies": c})
    d = pd.DataFrame(rows)
    if d.empty:
        return d, 2, 10
    x_mid, y_mid = max(2, float(d["students"].median())), max(10, float(d["postings"].median()))

    def quadrant(r):
        many, busy = r["students"] >= x_mid, r["postings"] >= y_mid
        return ("Busy" if many and busy else "Crowded" if many else
                "Open ground" if busy else "Niche")
    d["quadrant"] = d.apply(quadrant, axis=1)
    return d, x_mid, y_mid


# ---------- acting on a crowded role ----------

class AdjacentTitle(BaseModel):
    title: str
    why: str


class Adjacent(BaseModel):
    titles: list[AdjacentTitle] = Field(min_length=3, max_length=6)


ADJACENT_SYSTEM = """A target job title is crowded: many MBA students in one batch want it, and
few companies are posting it. Suggest five adjacent job titles that employers in India actually
use, drawing on the same skills and background, so some students can widen their search.
Write each as the core title the way employers do, optionally followed by a comma and a short
domain if the original had one. Avoid titles that are only a level, such as 'Director', and
individual-contributor engineering titles. Give a one-line reason for each."""


def adjacent_titles(llm, label: str) -> list[dict]:
    out = llm.structured(ADJACENT_SYSTEM, f"Crowded title: {label}", Adjacent, max_tokens=1200)
    return [t.model_dump() for t in out.titles]


def send_suggestions(student_ids: list[str], items: list[dict], from_member: str) -> int:
    sent, now = 0, datetime.now()
    with engine.begin() as conn:
        for sid in student_ids:
            for it in items:
                if conn.execute(select(placecom_suggestions.c.id).where(
                        placecom_suggestions.c.student_id == sid,
                        placecom_suggestions.c.title == it["title"])).first():
                    continue
                conn.execute(insert(placecom_suggestions).values(
                    student_id=sid, title=it["title"][:200], why=it.get("why"),
                    from_member=from_member, status="pending", created_at=now))
                sent += 1
    return sent


def pending_for(student_id: str) -> list[dict]:
    with engine.connect() as conn:
        return [dict(r) for r in conn.execute(select(placecom_suggestions).where(
            placecom_suggestions.c.student_id == student_id,
            placecom_suggestions.c.status == "pending")).mappings()]


def resolve(suggestion_id: int, status: str) -> None:
    with engine.begin() as conn:
        conn.execute(update(placecom_suggestions).where(placecom_suggestions.c.id == suggestion_id)
                     .values(status=status))


def discover_for(cd, key: str, per_term: int = 8) -> tuple[list[str], int]:
    """Free discovery for one target role. Returns (companies added, companies found posting it)."""
    from .agents import company_discovery as disc
    term, domain = cohort_entries()[key]
    buckets = disc.search_term(cd, term, description=domain)
    with engine.connect() as conn:
        tracked = {int(c) for (c,) in conn.execute(select(companies.c.company_id)).all()}
    new = [b for b in buckets if b["company_id"] not in tracked][:per_term]
    now, label = datetime.now(), term + (f" [{domain}]" if domain else "")
    with engine.begin() as conn:
        for b in new:
            conn.execute(insert(companies).values(
                company_id=b["company_id"], name=b["name"] or f"Company {b['company_id']}",
                domain=b["domain"], grp=disc.guess_group(b["name"], b["domain"])))
            conn.execute(insert(disc.discoveries).values(
                company_id=b["company_id"], term_key=key, term=label, postings=b["count"],
                discovered_on=now.date(), created_at=now))
    return [b["name"] for b in new], len(buckets)
