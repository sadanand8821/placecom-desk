"""Suggests and edits a student's target roles. Their own edits always win."""
"""Suggests and edits a student's target roles. Their own edits always win, except when the
committee deliberately regenerates them. One prompt here serves both the import and the
role advisor, so the two can never disagree."""
import json
import re
from datetime import date, timedelta

from sqlalchemy import select, update

from ..db import engine, students
from ..models import RoleSuggestions
from ..tools.llm import LLM

# Individual-contributor titles a management degree is meant to move past.
IC_TITLES = re.compile(
    r"\b(software (development )?engineer|sde|developer|programmer|"
    r"machine learning engineer|ml engineer|data engineer|qa engineer|"
    r"test engineer|devops|sre|analyst programmer|full.?stack)\b", re.I)
MOVES = ("step_up", "function_pivot", "domain_pivot")

SUGGEST_SYSTEM = """You choose post-MBA target job titles for a student in MDI Gurgaon's
PGDM-BM: an 18-month residential MBA for working professionals with three to ten years of
experience. They left their jobs to change the level or the direction of their career, not
to get the same job back.

Read their background as a launchpad, not a destination:
- Their industry and domain knowledge travels with them. A key account manager in FMCG
  knows channels, retail buyers and categories; an engineer in banking technology knows
  financial products and data. Use that as their edge.
- Their skills and results are the evidence for where they can credibly go next.
- Their past job titles are not targets. Never suggest a title they have already held, or
  the same job at a similar level. Suggest their current function only as a clear step up
  in scope, for example from managing accounts to owning a region, a category or a P&L.
- If career_goal says what they want next, that comes first: build the set around it.

Build five to seven titles across three kinds of move, and label each with `move`:
- step_up: the same function, with the management scope an MBA hire gets.
- function_pivot: a new function where their domain gives them an edge, such as FMCG key
  accounts to category or brand management, or banking technology to fintech product
  management.
- domain_pivot: their function in a different industry that values it.
At least half the titles must be pivots, unless career_goal says plainly that they want to
stay in their function. Spread across their genuine strengths, not variations of one role.

Level: the roles PGDM-BM graduates with this much experience are hired into, usually
manager or senior manager. Not trainee or entry roles. Not director roles unless they have
eight or more years including real leadership.

Titles: as large employers in India write them in postings, two to four words such as
'Category Manager' or 'Product Manager', optionally followed by a comma and a short domain,
such as 'Product Manager, Fintech'. Avoid invented or rare titles and titles that are only a
level, such as 'Director'. Never suggest individual-contributor engineering titles such as
Software Engineer, SDE, ML Engineer or Developer, however well the resume fits.

For each title:
- why: the specific parts of their background that make it credible, and the honest gap if
  there is one. Under 250 characters.
- readiness: ready_now if they could be hired into it at graduation on this background;
  stretch if it is credible but has gaps to close; after_mba if it depends on what they
  learn or do during the programme, such as an internship or a specialisation.
Be honest. Do not pad the list with roles that do not fit."""

RESEARCH_SYSTEM = """You research, using web search, what job titles companies in
India hire experienced professionals into after a PGDM-BM or a similar executive MBA, given a
particular pre-MBA background.

Report real titles that appear in current postings and recent hiring, with the kind of
company that uses each. Favour titles a level above their pre-MBA role, and titles that
combine their domain with a new function. Do not suggest individual contributor engineering
roles. Keep it under 400 words."""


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
        if r.get("move") in MOVES:
            item["move"] = r["move"]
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
    roles = profile.get("roles", [])
    return json.dumps({
        "career_goal": profile.get("career_goal"),
        "headline": profile.get("headline"),
        "experience_months": profile.get("total_experience_months"),
        "primary_function": profile.get("primary_function"),
        "industries": profile.get("industries", []),
        "roles": [{"title": r.get("title"), "company": r.get("company"),
                   "highlights": (r.get("highlights") or [])[:2] if i < 2 else []}
                  for i, r in enumerate(roles)],
        "skills": [s.get("name") for s in profile.get("skills", [])],
        "achievements": (profile.get("achievements") or [])[:5],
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
            "What job titles do companies in India hire experienced professionals with "
            "this background into after an executive MBA? Focus on roles a level up, and "
            "roles combining their domain with a new function."))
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
