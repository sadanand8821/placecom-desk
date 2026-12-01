"""The programme scout. Finds off-campus programmes open to MBA students in India, and keeps
eligibility and dates only when their quote can be found in what was actually read."""
import re
from datetime import date
from typing import Literal, Optional

from pydantic import BaseModel

from .. import programmes as store
from .casecomp_scout import _parse_date, _tidy

ROUTINE = [
    "leadership development programme India experienced MBA graduates apply {next_year}",
    "MBA hiring programme India off campus applications open {year} {next_year}",
    "rotational leadership programme India MBA 3 to 8 years experience apply",
    "lateral MBA hiring India {next_year} apply online leadership track",
]

SEARCH_SYSTEM = """You find programmes that MBA students in India can apply to directly online,
without going through their college placement cell, using web search. Today is {today}.

Look for leadership and rotational programmes, MBA hiring tracks, and lateral hiring for MBA
graduates, especially ones open to people with several years of work experience. Prefer
company career pages. Skip internships. For every programme you actually find on a page, report:
- the company and the programme name, and the link to its official page;
- who can apply, copied word for word, including degree, years of experience and graduation year;
- when applications open and close, copied word for word, if the page says;
- the functions or tracks it hires into, and the locations.

Report only what pages actually say. Never invent a programme, a date, a link or a requirement.
List up to 8 programmes. Keep the search short: use at most two searches and open at most four
pages, preferring pages that describe several programmes at once."""

EXTRACT_SYSTEM = """You turn research notes about hiring programmes into structured records. Today is {today}.

Rules:
- Include only programmes that appear in the notes, each once. Skip internships.
- url: the programme's own link from the notes; skip a programme if there is none.
- eligibility_evidence: the sentence about who can apply, copied word for word, or empty.
- experience_min and experience_max: years of work experience, only if stated; else null.
- graduation_years: the graduating years named, as written, or null.
- window_evidence: the sentence giving application dates, copied word for word, or empty.
- window_open and window_close: as YYYY-MM-DD, only if stated; else null.
- programme_type: "leadership", "rotational", "mba_track", "lateral", "internship" or "other".
- Never invent details that are not in the notes."""

VERIFY_SYSTEM = """Open the web page you are given and read it. Then reply in exactly this format, with nothing else:
ELIGIBILITY: <the sentence on the page saying who can apply, copied word for word, or NONE>
OPENS: <the date applications open, as YYYY-MM-DD, or UNKNOWN>
CLOSES: <the date applications close, as YYYY-MM-DD, or UNKNOWN>"""


class Programme(BaseModel):
    company: str = ""
    name: str
    programme_type: Literal["leadership", "rotational", "mba_track", "lateral",
                            "internship", "other"] = "other"
    url: str = ""
    eligibility: Optional[str] = None
    eligibility_evidence: Optional[str] = None
    experience_min: Optional[int] = None
    experience_max: Optional[int] = None
    graduation_years: Optional[str] = None
    tracks: list[str] = []
    locations: list[str] = []
    window_open: Optional[str] = None
    window_close: Optional[str] = None
    window_evidence: Optional[str] = None


class ProgrammeList(BaseModel):
    programmes: list[Programme] = []


def plan_queries(user_query: str | None = None, n: int = 1, today: date | None = None) -> list[str]:
    today = today or date.today()
    if user_query and user_query.strip():
        q = user_query.strip()
        tail = "" if re.search(r"\bindia\b", q, re.I) else " India"
        tail += "" if re.search(r"\bmba\b", q, re.I) else " MBA"
        return [f"{q}{tail}"]
    start = today.toordinal() % len(ROUTINE)
    fill = {"year": today.year, "next_year": today.year + 1}
    return [ROUTINE[(start + i) % len(ROUTINE)].format(**fill) for i in range(n)]


def search(llm, query: str) -> str:
    return llm.search(SEARCH_SYSTEM.format(today=date.today().isoformat()),
                      f"Find programmes: {query}", max_tokens=3000)


def extract(llm, notes: str) -> list[Programme]:
    return llm.structured(EXTRACT_SYSTEM.format(today=date.today().isoformat()),
                          f"<notes>\n{notes[:24000]}\n</notes>", ProgrammeList,
                          max_tokens=4000).programmes


def _years(value) -> int | None:
    return value if isinstance(value, int) and 0 <= value <= 30 else None


def validate(items: list[Programme], notes: str) -> tuple[list[dict], int, int]:
    """Returns (records, dropped, cleared)."""
    records, seen, dropped, cleared = [], set(), 0, 0
    for p in items:
        url = (p.url or "").strip()
        nk = store.name_key(p.company, p.name)
        if p.programme_type == "internship" or not nk or \
                not url.lower().startswith(("http://", "https://")):
            dropped += 1
            continue
        uk = store.url_key(url)
        if uk in seen:
            continue
        seen.add(uk)

        elig_ev = (p.eligibility_evidence or "").strip()
        if elig_ev and store.quoted_in(elig_ev, notes):
            eligibility, exp_min, exp_max = p.eligibility or elig_ev, _years(p.experience_min), _years(p.experience_max)
        else:
            cleared += bool(elig_ev or p.experience_min or p.experience_max)
            elig_ev, eligibility, exp_min, exp_max = "", None, None, None

        win_ev = (p.window_evidence or "").strip()
        if win_ev and store.quoted_in(win_ev, notes):
            opened, closed = _parse_date(p.window_open), _parse_date(p.window_close)
        else:
            cleared += bool(win_ev or p.window_open or p.window_close)
            win_ev, opened, closed = "", None, None

        records.append({
            "url_key": uk, "name_key": nk, "company": _tidy(p.company)[:200] or None,
            "name": _tidy(p.name)[:200], "programme_type": p.programme_type,
            "url": store.public_url(url)[:600],
            "eligibility": (_tidy(eligibility)[:600] if eligibility else None),
            "eligibility_evidence": elig_ev[:500] or None,
            "experience_min": exp_min, "experience_max": exp_max,
            "graduation_years": (_tidy(p.graduation_years)[:120] or None) if p.graduation_years else None,
            "tracks": ", ".join(_tidy(t) for t in p.tracks if t)[:500] or None,
            "locations": ", ".join(_tidy(t) for t in p.locations if t)[:300] or None,
            "window_open": opened, "window_close": closed, "window_evidence": win_ev[:500] or None,
            "status": store.status_for(opened, closed), "verified": "unverified",
        })
    return records, dropped, cleared


def verify(llm, url: str) -> dict:
    text = llm.search(VERIFY_SYSTEM, f"Open this page: {url}", max_tokens=600) or ""

    def grab(label):
        m = re.search(rf"{label}:\s*(.+)", text)
        return m.group(1).strip().strip('"') if m else None

    elig, opens, closes = grab("ELIGIBILITY"), grab("OPENS"), grab("CLOSES")
    return {"readable": any(v is not None for v in (elig, opens, closes)),
            "eligibility": elig if elig and elig.upper() != "NONE" else None,
            "opens": _parse_date(opens), "closes": _parse_date(closes)}
