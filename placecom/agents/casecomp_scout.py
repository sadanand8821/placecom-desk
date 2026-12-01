"""The case competition scout. Searches the web, extracts competitions, and only trusts
a PPO claim when the quote can be found in what was actually read."""
import re
from datetime import date
from typing import Literal, Optional

from pydantic import BaseModel, Field

from .. import casecomps as store

AREAS = ["marketing", "finance", "strategy", "operations", "product", "hr"]
ROUTINE = [
    "MBA case competition India registration open {next_month} {next_year} PPO",
    "corporate case challenge MBA India register by {next_month} {next_year} PPI PPO",
    "B-school fest case competition India {next_month} {next_year} registration open",
    "{area} case competition MBA India registration deadline {next_month} {next_year}",
]

SEARCH_SYSTEM = """You find case competitions for MBA students in India, using web search. Today is {today}.

Report only competitions whose registration deadline is today or later, or whose
registration has not opened yet. Skip any competition whose registration has closed. Search competition
listings such as Unstop and company career pages. For every competition you actually find
on a page, report:
- its name and organiser, and whether the organiser is a company or a business school;
- the link to its official page or its Unstop page;
- the registration deadline, if the page gives one;
- the prize, and the team size;
- who can enter, in the organiser's own words, especially lines such as "first-year MBA
  students only" or "working professionals are not eligible";
- the business area it is about;
- any sentence about pre-placement offers (PPO) or pre-placement interviews (PPI), copied
  word for word, or the words "no PPO mentioned".

Report only what pages actually say. Never invent a competition, a deadline, a link or a
PPO. List up to 8 distinct competitions. Keep the search short: use at most two searches and
open at most four pages, preferring pages that list many competitions at once."""

EXTRACT_SYSTEM = """You turn research notes about case competitions into structured records. Today is {today}.

Rules:
- Include only competitions that appear in the notes, each once.
- url: the competition's own link from the notes. Skip a competition if the notes give no link.
- ppo_evidence: the sentence about PPOs or PPIs, copied word for word from the notes, or empty.
- ppo_status: "ppo" if the sentence promises pre-placement offers; "ppi" if it promises only
  interviews; "ppo_or_ppi" if it says PPO/PPI or either; "none" if the notes say none is
  offered; otherwise "unclear".
- deadline: the registration deadline as YYYY-MM-DD, or null if not stated.
- eligibility: who can enter, in the organiser's words, or null.
- eligibility_level: "first_year_mba" if limited to first-year MBA students;
  "no_working_professionals" if working professionals are excluded; "not_mba" if aimed at
  undergraduates or others; "open_mba" if any MBA student can enter; otherwise "unclear".
- area: the business area the case is about.
- Never invent details that are not in the notes."""

VERIFY_SYSTEM = """Open the web page you are given and read it. Then reply in exactly this format, with nothing else:
PPO_LINE: <the sentence on the page about pre-placement offers or interviews, copied word for word, or NONE if the page has no such sentence>
DEADLINE: <the registration deadline as YYYY-MM-DD, or UNKNOWN>"""


class Comp(BaseModel):
    name: str = Field(min_length=3)
    organiser: str = ""
    organiser_type: Literal["corporate", "b_school", "other"] = "other"
    url: str = ""
    deadline: Optional[str] = None
    prize: Optional[str] = None
    team_size: Optional[str] = None
    area: Literal["marketing", "finance", "strategy", "operations", "hr", "product",
                  "tech", "general"] = "general"
    eligibility: Optional[str] = None
    eligibility_level: Literal["open_mba", "first_year_mba", "no_working_professionals",
                               "not_mba", "unclear"] = "unclear"
    ppo_status: Literal["ppo", "ppi", "ppo_or_ppi", "none", "unclear"] = "unclear"
    ppo_evidence: Optional[str] = None


class CompList(BaseModel):
    competitions: list[Comp] = []


def _parse_date(value) -> date | None:
    try:
        d = date.fromisoformat(str(value).strip()[:10])
    except (ValueError, TypeError):
        return None
    today = date.today()
    return d if today.year - 1 <= d.year <= today.year + 2 else None


def _tidy(text):
    """Normal hyphens and spaces in names the model writes."""
    s = str(text or "")
    for bad, good in (("\u2011", "-"), ("\u2010", "-"), ("\u00a0", " "), ("\u202f", " ")):
        s = s.replace(bad, good)
    return " ".join(s.split())


def plan_queries(user_query: str | None = None, n: int = 2, today: date | None = None) -> list[str]:
    today = today or date.today()
    if user_query and user_query.strip():
        q = user_query.strip()
        extra = "" if re.search(r"case|competition|challenge", q, re.I) else " case competition"
        tail = "" if re.search(r"\bindia\b", q, re.I) else " India"
        tail += "" if re.search(r"\bmba\b", q, re.I) else " MBA"
        tail += "" if re.search(r"\b20\d\d\b", q) else f" {today.year}"
        return [f"{q}{extra}{tail}"]
    start = today.toordinal() % len(ROUTINE)
    nxt = date(today.year + (today.month == 12), today.month % 12 + 1, 1)
    fill = {"month": today.strftime("%B"), "year": today.year,
            "next_month": nxt.strftime("%B"), "next_year": nxt.year,
            "area": AREAS[today.toordinal() % len(AREAS)]}
    return [ROUTINE[(start + i) % len(ROUTINE)].format(**fill) for i in range(n)]


def search(llm, query: str) -> str:
    return llm.search(SEARCH_SYSTEM.format(today=date.today().isoformat()),
                      f"Find case competitions: {query}", max_tokens=3000)


def extract(llm, notes: str) -> list[Comp]:
    out = llm.structured(EXTRACT_SYSTEM.format(today=date.today().isoformat()),
                         f"<notes>\n{notes[:24000]}\n</notes>", CompList, max_tokens=4000)
    return out.competitions


def validate(comps: list[Comp], notes: str) -> tuple[list[dict], int, int]:
    """Returns (records, dropped, downgraded)."""
    today, records, seen = date.today(), [], set()
    dropped = downgraded = 0
    for c in comps:
        url = (c.url or "").strip()
        nk = store.name_key(c.name)
        if not url.lower().startswith(("http://", "https://")) or not nk:
            dropped += 1
            continue
        uk = store.url_key(url)
        if uk in seen:
            continue
        seen.add(uk)
        deadline = _parse_date(c.deadline)
        status = "unknown" if deadline is None else ("closed" if deadline < today else "open")
        ppo, evidence, verified = c.ppo_status, (c.ppo_evidence or "").strip(), "unverified"
        if ppo in store.POSITIVE:
            if evidence and store.PPO_WORDS.search(evidence) and store.quoted_in(evidence, notes):
                verified = "quoted"
            else:
                ppo, evidence = "unclear", ""
                downgraded += 1
        records.append({
            "url_key": uk, "name_key": nk, "name": _tidy(c.name)[:200],
            "organiser": (c.organiser or "").strip()[:200] or None,
            "organiser_type": c.organiser_type, "url": store.public_url(url)[:600],
            "deadline": deadline, "status": status, "area": c.area,
            "prize": (c.prize or "").strip()[:300] or None,
            "team_size": (c.team_size or "").strip()[:60] or None,
            "eligibility": (c.eligibility or "").strip()[:500] or None,
            "eligibility_level": c.eligibility_level, "ppo_status": ppo,
            "ppo_evidence": evidence[:500] or None, "verified": verified,
        })
    return records, dropped, downgraded


def verify(llm, url: str) -> dict:
    text = llm.search(VERIFY_SYSTEM, f"Open this page: {url}", max_tokens=600)
    line = re.search(r"PPO_LINE:\s*(.+)", text or "")
    found_deadline = re.search(r"DEADLINE:\s*(\S+)", text or "")
    quote = line.group(1).strip().strip('"') if line else ""
    return {
        "found": bool(quote) and quote.upper() != "NONE" and bool(store.PPO_WORDS.search(quote)),
        "none": bool(line) and quote.upper() == "NONE",
        "quote": quote,
        "deadline": _parse_date(found_deadline.group(1)) if found_deadline else None,
    }
