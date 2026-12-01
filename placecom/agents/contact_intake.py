"""Reads a LinkedIn profile that a person saved as a PDF or copied, and pulls out the facts.
Phone numbers and emails are removed before the text reaches the model."""
import re
import tempfile
from pathlib import Path
from typing import Optional

from pydantic import BaseModel

from ..tools.llm import redact
from . import profile_agent

SYSTEM = """You read the text of a LinkedIn profile that someone saved or copied, and extract facts.
Use only what the text says; leave a field empty if it isn't there.
- MDI means Management Development Institute, Gurgaon (also written Gurugram) or Murshidabad.
  Set is_mdi_alumnus only if the education section names it.
- mdi_programme: as written, for example PGDM, PGDM-HRM, PGDM-IB, PGDM-BM, PGPM or FPM.
- mdi_batch: the graduation year, or the years as written.
- past_roles: the most recent first, at most eight, with title, company and the period as written.
- expertise: up to eight short areas of expertise the profile supports.
- summary: two sentences in your own words about their career and current focus."""


class PastRole(BaseModel):
    title: str
    company: str = ""
    period: Optional[str] = None


class ContactProfile(BaseModel):
    full_name: str
    current_title: Optional[str] = None
    current_company: Optional[str] = None
    location: Optional[str] = None
    is_mdi_alumnus: bool = False
    mdi_programme: Optional[str] = None
    mdi_batch: Optional[str] = None
    past_roles: list[PastRole] = []
    expertise: list[str] = []
    summary: Optional[str] = None


def text_from_upload(data: bytes) -> str:
    with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as f:
        f.write(data)
        path = Path(f.name)
    try:
        return profile_agent.read_document(path)
    finally:
        path.unlink(missing_ok=True)


def email_in(text: str) -> str | None:
    m = re.search(r"[\w.+-]+@[\w-]+\.[\w.]+", text or "")
    return m.group(0) if m else None


def guess_kind(title: str | None, alumnus: bool) -> str:
    t = (title or "").lower()
    if re.search(r"recruit|talent acquisition|campus", t):
        return "recruiter"
    if re.search(r"\bhr\b|human resources|people|talent", t):
        return "hr_leader"
    return "alumnus" if alumnus else "hiring_manager"


def extract(llm, text: str) -> ContactProfile:
    return llm.structured(SYSTEM, f"<profile>\n{redact(text)[:15000]}\n</profile>", ContactProfile,
                          max_tokens=1500)
