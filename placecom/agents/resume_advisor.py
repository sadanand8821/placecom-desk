"""Checks a student's resume against a role's posting the way applicant tracking systems do,
and suggests honest changes: missing key terms they genuinely have, lines to reword, and
format fixes. It never suggests claiming anything the resume doesn't support."""
import json
import re
from datetime import datetime
from typing import Literal, Optional

from pydantic import BaseModel, Field
from sqlalchemy import (BigInteger, Column, DateTime, Float, Integer, String, Table, Text,
                        UniqueConstraint, delete, insert, select)

from ..casecomps import quoted_in
from ..config import ROOT
from ..db import engine, meta
from ..tools.llm import redact
from . import prep_agent, profile_agent

resume_advice = Table(
    "resume_advice", meta,
    Column("id", Integer, primary_key=True),
    Column("student_id", String(30), nullable=False),
    Column("job_id", BigInteger, nullable=False),
    Column("advice_json", Text, nullable=False),
    Column("match_pct", Float),
    Column("created_at", DateTime, nullable=False),
    UniqueConstraint("student_id", "job_id"),
    extend_existing=True,
)
resume_advice.create(engine, checkfirst=True)

TERMS_SYSTEM = """You read a job posting and list the key terms an applicant tracking system
would scan resumes for: skills, tools, methods, domain words and the role's title wording.
Give 10 to 20 short terms, one to four words each, written as they would appear in a resume,
most important first. Leave out generic words such as 'communication' unless the posting
stresses them."""

ADVICE_SYSTEM = """You help an MBA student improve their resume for one specific role, honestly.
You are given the posting's key terms that the resume is missing, and the resume text.

Rules:
- Never suggest claiming a skill, tool, title or result the resume doesn't support.
- For each missing term, judge from the resume whether the student has likely done it:
  "likely" if the resume shows related work (say which line, and where to add the term);
  "maybe" if it's plausible but not shown (they should add it only if they have done it);
  "unlikely" if nothing supports it (don't add it; suggest how to build it instead).
- rewrites: pick two or three existing resume lines and reword them in the posting's
  language. Copy each original line exactly as it appears in the resume. The rewrite must
  keep the same facts and numbers and add nothing new.
- title_note: if the student's past job titles are worded differently from this role's
  title, say whether an honest alignment is possible; otherwise leave it empty.
- Keep every suggestion short and specific."""


class Terms(BaseModel):
    terms: list[str] = Field(min_length=3, max_length=25)


class TermAdvice(BaseModel):
    term: str
    verdict: Literal["likely", "maybe", "unlikely"]
    advice: str


class Rewrite(BaseModel):
    original: str
    rewritten: str


class Advice(BaseModel):
    missing: list[TermAdvice] = []
    rewrites: list[Rewrite] = []
    title_note: Optional[str] = None


def _norm(text: str) -> str:
    return " ".join(re.sub(r"[^a-z0-9+#/&]", " ", (text or "").lower()).split())


def present(term: str, resume_norm: str) -> bool:
    t = _norm(term)
    if not t:
        return False
    for v in {t, t[:-1] if t.endswith("s") else t}:
        if re.search(rf"(?<![a-z0-9]){re.escape(v)}(?![a-z0-9])", resume_norm):
            return True
    return False


def resume_text(student_id: str) -> str | None:
    """The student's resume, read from their folder in data/students."""
    base = ROOT / "data" / "students"
    if not base.exists():
        return None
    for folder in sorted(base.iterdir()):
        if folder.is_dir() and (folder.name == student_id or folder.name.startswith(f"{student_id}_")):
            pdfs = sorted(p for p in folder.iterdir() if p.suffix.lower() == ".pdf")
            named = [p for p in pdfs if re.search(r"resume|cv", p.name, re.I)]
            if named or pdfs:
                return profile_agent.read_document((named or pdfs)[0])
    return None


def format_checks(text: str) -> list[dict]:
    t, low = text or "", (text or "").lower()
    words = len(t.split())
    checks = [{"label": "Readable text", "ok": len(t.strip()) > 500,
               "note": "The PDF has selectable text." if len(t.strip()) > 500 else
               "Little text could be read, so it may be a scan or image. Tracking software "
               "can't read those; export it as a text PDF."}]
    for heading in ("experience", "education", "skills"):
        ok = re.search(rf"(?m)^\s*(work |professional )?{heading}\b", low) is not None
        checks.append({"label": f"'{heading.title()}' heading", "ok": ok,
                       "note": "Found." if ok else
                       f"Use a plain '{heading.title()}' heading; unusual headings confuse tracking software."})
    has_mail = re.search(r"[\w.+-]+@[\w-]+\.[\w.]+", t) is not None
    has_phone = re.search(r"(\+?\d[\d\s-]{8,}\d)", t) is not None
    checks.append({"label": "Email and phone", "ok": has_mail and has_phone,
                   "note": "Both present." if has_mail and has_phone else
                   "Put an email address and phone number in plain text near the top."})
    checks.append({"label": "Length", "ok": 300 <= words <= 1200,
                   "note": f"About {words} words." + ("" if 300 <= words <= 1200 else
                   " Aim for one to two pages; very short or very long resumes score worse.")})
    return checks


def cached(student_id: str, job_id: int) -> dict | None:
    with engine.connect() as conn:
        row = conn.execute(select(resume_advice.c.advice_json, resume_advice.c.created_at).where(
            resume_advice.c.student_id == student_id, resume_advice.c.job_id == job_id)).first()
    if not row:
        return None
    return {**json.loads(row[0]), "created_at": row[1]}


def build(job_id: int, student_id: str, llm) -> dict:
    job = prep_agent.job_record(job_id)
    text = resume_text(student_id)
    if not text:
        raise ValueError("The resume file isn't available here. Run this on the computer that "
                         "holds the students' documents.")
    posting = (job.get("description") or "")[:12000]
    raw_terms = llm.structured(TERMS_SYSTEM, f"Role: {job.get('title')}\n\n<posting>\n{posting}\n</posting>",
                               Terms, max_tokens=800).terms
    terms, seen = [], set()
    for t in raw_terms:
        t = " ".join(str(t).split())
        if t and _norm(t) not in seen and len(t.split()) <= 5:
            seen.add(_norm(t))
            terms.append(t)
    norm = _norm(text)
    found = [t for t in terms if present(t, norm)]
    missing = [t for t in terms if not present(t, norm)]

    advice = Advice()
    if missing:
        advice = llm.structured(
            ADVICE_SYSTEM,
            f"Role: {job.get('title')}\n\nMissing terms: {json.dumps(missing)}\n\n"
            f"<resume>\n{redact(text)[:14000]}\n</resume>", Advice, max_tokens=2500)
    wanted = {_norm(m) for m in missing}
    result = {
        "terms": terms, "found": found,
        "missing": [m.model_dump() for m in advice.missing if _norm(m.term) in wanted],
        # a rewrite only counts if its original line is really in the resume
        "rewrites": [r.model_dump() for r in advice.rewrites if quoted_in(r.original, text)],
        "title_note": (advice.title_note or "").strip() or None,
        "checks": format_checks(text),
        "match_pct": round(100 * len(found) / max(1, len(terms))),
    }
    with engine.begin() as conn:
        conn.execute(delete(resume_advice).where(resume_advice.c.student_id == student_id,
                                                 resume_advice.c.job_id == job_id))
        conn.execute(insert(resume_advice).values(
            student_id=student_id, job_id=job_id, advice_json=json.dumps(result),
            match_pct=result["match_pct"], created_at=datetime.now()))
    return result
