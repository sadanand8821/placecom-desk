"""Builds a preparation brief for one student and one job: gaps, study plan, questions."""
import json
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field
from sqlalchemy import delete, insert, select

from ..db import companies, engine, job_listings, prep_briefs
from ..tools.llm import LLM

RESEARCH_SYSTEM = """You research what a specific job at a specific company really
demands, using web search.

Find and report, in plain prose:
- What this company's interview process for this kind of role involves: how many
  rounds, what each one tests, any take-home or case exercise.
- The skills and tools most often asked for in this role at this company or its
  direct competitors.
- Any recent product, strategy or org news about the company that a candidate
  should be able to discuss.
- Typical questions asked in interviews for this role.

Say plainly when you cannot find something. Never invent specifics. Cite sources
inline where you have them. Keep it under 600 words."""

BRIEF_SYSTEM = """You turn research and a candidate profile into a preparation brief.

Rules:
- Use only the job description, the research notes and the candidate profile given.
- 'have' means the candidate has clear evidence in their profile; quote that evidence.
- 'gap' means the role needs it and the profile does not show it.
- Study items must be specific and doable in a few hours each, not 'learn product
  management'.
- Questions must be ones this candidate would actually be asked, given their
  background and this role.
- Be honest about weak fit. Do not reassure.
- Write each piece of evidence as one short, plain sentence about what the
  candidate actually did. Never mention data field names, month counts, or labels
  such as 'primary function'.
- Keep each requirement under eight words.
- process_stages: the interview stages in order, each with a short name and what
  it tests. Leave it empty if the process is unknown."""


class Requirement(BaseModel):
    requirement: str = Field(max_length=120)
    status: Literal["have", "partial", "gap"]
    evidence: str = Field(max_length=250, description="Their evidence, or what is missing")


class StudyItem(BaseModel):
    topic: str = Field(max_length=100)
    why: str = Field(max_length=200)
    how: str = Field(max_length=250, description="A concrete way to cover it")
    hours: int = Field(ge=1, le=20)


class Question(BaseModel):
    question: str
    angle: str = Field(max_length=250, description="How this candidate should answer it")


class Stage(BaseModel):
    name: str = Field(max_length=60)
    what: str = Field(max_length=200, description="What this stage tests")


class PrepBrief(BaseModel):
    fit_summary: str = Field(max_length=400)
    requirements: list[Requirement] = Field(min_length=4, max_length=10)
    strengths_to_lead_with: list[str] = Field(min_length=2, max_length=4)
    study_plan: list[StudyItem] = Field(min_length=3, max_length=6)
    likely_questions: list[Question] = Field(min_length=3, max_length=6)
    process_notes: str = Field(max_length=500,
                               description="What the interview process looks like, "
                                           "or that it could not be found")
    process_stages: list[Stage] = Field(default=[], max_length=6)


def job_record(job_id: int) -> dict:
    stmt = (select(job_listings.c.job_id, job_listings.c.title,
                   job_listings.c.description, job_listings.c.city,
                   job_listings.c.role_family, job_listings.c.url,
                   companies.c.name.label("company"))
            .select_from(job_listings.join(companies))
            .where(job_listings.c.job_id == job_id))
    with engine.connect() as conn:
        row = conn.execute(stmt).mappings().first()
    if not row:
        raise KeyError(f"No job {job_id}.")
    return dict(row)


def cached(job_id: int, student_id: str) -> dict | None:
    with engine.connect() as conn:
        row = conn.execute(select(prep_briefs).where(
            prep_briefs.c.job_id == job_id,
            prep_briefs.c.student_id == student_id)).mappings().first()
    if not row:
        return None
    return {"brief": json.loads(row["brief_json"]),
            "research": row["research_text"],
            "created_at": row["created_at"]}


def build(job_id: int, student_id: str, profile: dict, llm: LLM | None = None,
          use_search: bool = False) -> dict:
    llm = llm or LLM()
    job = job_record(job_id)

    research = "No web research was run."
    if use_search:
        research = llm.search(RESEARCH_SYSTEM, (
            f"Role: {job['title']}\nCompany: {job['company']}\n"
            f"Location: {job['city'] or 'India'}\n\n"
            f"Research the interview process and expectations for this role."))

    summary = {
        "headline": profile["headline"],
        "experience_months": profile["total_experience_months"],
        "primary_function": profile["primary_function"],
        "roles": [{"title": r["title"], "company": r["company"],
                   "highlights": r.get("highlights", [])} for r in profile["roles"]],
        "skills": [{"name": s["name"], "evidence": s["evidence"]}
                   for s in profile["skills"]],
        "achievements": profile.get("achievements", []),
    }
    prompt = (
        f"<job>\nTitle: {job['title']}\nCompany: {job['company']}\n"
        f"Location: {job['city'] or 'not stated'}\n\n"
        f"Description:\n{(job['description'] or 'not available')[:2500]}\n</job>\n\n"
        f"<research>\n{research}\n</research>\n\n"
        f"<candidate>\n{json.dumps(summary, indent=2)}\n</candidate>\n\n"
        "Write the preparation brief.")
    brief = llm.structured(BRIEF_SYSTEM, prompt, PrepBrief, max_tokens=2500)

    now = datetime.now()
    with engine.begin() as conn:
        conn.execute(delete(prep_briefs).where(
            prep_briefs.c.job_id == job_id, prep_briefs.c.student_id == student_id))
        conn.execute(insert(prep_briefs).values(
            job_id=job_id, student_id=student_id,
            brief_json=json.dumps(brief.model_dump()),
            research_text=research, created_at=now))
    return {"brief": brief.model_dump(), "research": research, "created_at": now}