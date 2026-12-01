"""Suggests and edits a student's target roles. Their own edits always win."""
import json
import re
from datetime import date, timedelta
from typing import Literal

from pydantic import BaseModel, Field
from sqlalchemy import select, update

from ..db import engine, students
from ..tools.llm import LLM

# Individual-contributor titles a management degree is meant to move past.
IC_TITLES = re.compile(
    r"\b(software (development )?engineer|sde|developer|programmer|"
    r"machine learning engineer|ml engineer|data engineer|qa engineer|"
    r"test engineer|devops|sre|analyst programmer|full.?stack)\b", re.I)

SUGGEST_SYSTEM = """You suggest target job titles for a student partway through a
full-time MBA, who is using the degree to move into management.

How to weigh their background:
- Their pre-MBA domain is an asset. Someone from banking technology should be
  pointed at fintech and financial-services roles; someone from healthcare at
  health roles. Keep the domain.
- Their pre-MBA job titles are not the target. A software engineer doing an MBA is
  not looking for another software engineering job. Never suggest individual
  contributor engineering titles such as Software Engineer, SDE, ML Engineer or
  Developer, however well the resume fits them.
- Technical depth plus a management degree points at roles where both count:
  technical product management, AI or platform product roles, technical program
  management, strategy in a technical sector.

Rules for the titles themselves:
- Use titles that appear in real postings at large employers in India. Write the
  core title the way employers do, two to four words such as 'Program Manager'
  or 'Product Manager', optionally followed by a comma and a short domain, such
  as 'Program Manager, Public Health'. Avoid invented or rare titles, and avoid
  titles that are only a level, such as 'Director' or 'Senior Manager'.
- Spread across the candidate's genuine strengths, not variations of one role.
- readiness: ready_now means hireable into it today; stretch means a strong
  application with gaps; after_mba means it needs the degree finished.
- Be honest. Do not pad the list with roles that do not fit."""

RESEARCH_SYSTEM = """You research, using web search, what job titles companies in
India actually hire MBA graduates into, given a particular pre-MBA background.

Report real titles that appear in current postings and recent hiring, with the kind
of company that uses each. Favour titles that combine the candidate's domain with
management responsibility. Do not suggest individual contributor engineering roles.
Keep it under 400 words."""


class TargetRole(BaseModel):
    title: str = Field(description="A specific job title, as it appears in postings")
    why: str = Field(max_length=250)
    readiness: Literal["ready_now", "stretch", "after_mba"]


class RoleSuggestions(BaseModel):
    roles: list[TargetRole] = Field(min_length=5, max_length=8)


def get_roles(student_id: str) -> list[dict]:
    with engine.connect() as conn:
        row = conn.execute(select(students.c.role_detail_json)
                           .where(students.c.student_id == student_id)).first()
    return json.loads(row[0] or "[]") if row else []


def save_roles(student_id: str, roles: list[dict]) -> None:
    seen, clean = set(), []
    for r in roles:
        title = " ".join((r.get("title") or "").split())
        if not title or title.lower() in seen:
            continue
        seen.add(title.lower())
        item = {"title": title, "why": r.get("why", ""),
                "readiness": r.get("readiness", "stretch")}
        if r.get("domain_mode") in ("required", "preferred"):
            item["domain_mode"] = r["domain_mode"]
        clean.append(item)
    with engine.begin() as conn:
        conn.execute(update(students).where(students.c.student_id == student_id)
                     .values(role_detail_json=json.dumps(clean)))
    from ..roles import forget
    forget()   # titles changed, so the dashboard's kept copy of students' rows is stale


def add_role(student_id: str, title: str, readiness: str = "stretch",
             why: str = "Added manually.") -> None:
    save_roles(student_id, get_roles(student_id) +
               [{"title": title, "why": why, "readiness": readiness}])


def remove_role(student_id: str, title: str) -> None:
    save_roles(student_id, [r for r in get_roles(student_id)
                            if r["title"].lower() != title.lower()])


def drop_ic_titles(student_id: str) -> list[str]:
    """Removes individual-contributor engineering titles. Returns what went."""
    roles = get_roles(student_id)
    dropped = [r["title"] for r in roles if IC_TITLES.search(r["title"])]
    if dropped:
        save_roles(student_id, [r for r in roles if not IC_TITLES.search(r["title"])])
    return dropped


def _profile_summary(profile: dict) -> str:
    return json.dumps({
        "headline": profile["headline"],
        "experience_months": profile["total_experience_months"],
        "primary_function": profile["primary_function"],
        "industries": profile.get("industries", []),
        "roles": [{"title": r["title"], "company": r["company"]}
                  for r in profile["roles"]],
        "skills": [s["name"] for s in profile["skills"]],
        "education": profile.get("education", []),
    }, indent=2)


def suggest(profile: dict, llm: LLM | None = None, research: bool = False,
            existing: list[str] | None = None) -> list[dict]:
    """Fresh suggestions. Does not save; the caller decides what to keep."""
    llm = llm or LLM()
    summary = _profile_summary(profile)

    notes = ""
    if research:
        notes = llm.search(RESEARCH_SYSTEM, (
            f"<candidate>\n{summary}\n</candidate>\n\n"
            "What job titles do companies in India hire MBA graduates with this "
            "background into? Focus on roles combining their domain with management."))
        notes = f"\n<research>\n{notes}\n</research>\n"

    avoid = ""
    if existing:
        avoid = f"\nThey already target: {', '.join(existing)}. Suggest different ones.\n"

    out = llm.structured(SUGGEST_SYSTEM,
                         f"<candidate>\n{summary}\n</candidate>\n{notes}{avoid}\n"
                         "Suggest target roles.", RoleSuggestions)
    return [r.model_dump() for r in out.roles if not IC_TITLES.search(r.title)]


def title_demand(cd, title: str, days: int = 90) -> dict:
    """Postings in India using this title recently: overall, and those whose description
    mentions the title's domain. Free. Titles too generic to search are not checked."""
    from ..roles import domain_phrase, normalise_title

    term, domain = normalise_title(title), domain_phrase(title)
    out = {"title": title, "term": term, "domain": domain, "postings": None,
           "domain_postings": None, "top_companies": []}
    if not term:
        return out
    since = (date.today() - timedelta(days=days)).isoformat()
    base = [{"field": "location.country", "type": "=", "value": "India"},
            {"field": "job_details.title", "type": "[.]", "value": term},
            {"field": "metadata.date_added", "type": "=>", "value": since}]

    def ask(conditions):
        return cd._post("/job/search", {
            "filters": {"op": "and", "conditions": conditions},
            "aggregations": [{"type": "count"},
                             {"type": "group_by",
                              "field": "company.basic_info.crustdata_company_id",
                              "agg": "count", "size": 5}],
            "limit": 0})

    def top(data):
        for agg in data.get("aggregations", []):
            if agg.get("type") == "group_by":
                return [n for n in ((b.get("metadata") or {}).get("company_name")
                                    for b in agg.get("buckets", [])) if n]
        return []

    data = ask(base)
    out["postings"] = int(data.get("total_count") or 0)
    out["top_companies"] = top(data)
    if domain:
        inside = ask(base + [{"field": "content.description", "type": "[.]",
                              "value": domain}])
        out["domain_postings"] = int(inside.get("total_count") or 0)
        out["top_companies"] = top(inside) or out["top_companies"]
    return out


def demand(d: dict) -> int | None:
    """The number that matters: within the domain if the title has one."""
    return d["domain_postings"] if d["domain"] else d["postings"]
