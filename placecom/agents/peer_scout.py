"""The peer scout. Finds which companies recruited from other top schools' one-year executive
programmes, class by class, and keeps a company only when its name is in what was actually
read. Plugs into the shared scout workflow in graphs/scout.py."""
import re
from datetime import date
from typing import Optional, Union

from pydantic import BaseModel

from .. import peer_recruiters as store

GENERIC = {"startups", "others", "and more", "many more", "various", "etc", "leading firms",
           "top firms", "mncs", "consulting firms"}
_KEYS = "\n".join(f'- "{k}": {store.label(k)}' for k in store.PROGRAMMES)

SEARCH_SYSTEM = """You find which companies recruited from one Indian business school's one-year,
full-time programme for experienced professionals, for one graduating class, using web search.
Today is {today}.

Look first for the school's own final placement report for that class (often a PDF on the
school's website), then the school's own announcement, then news coverage of that season.
Only the one-year executive programme counts: ignore the school's two-year MBA or PGP, its
part-time and online programmes, and summer internships.

Report:
- each page you used: its link, whether it is the school's own site or news, and which class
  or batch it covers;
- every recruiting company the page names for this programme and class, spelled exactly as on
  the page;
- if a page shows recruiters only as logos you cannot read, say so.

Never invent a company, a link or a year. If you find no page for this programme and class,
reply NOT FOUND. Use at most two searches and open at most three pages."""

EXTRACT_SYSTEM = """You turn research notes into a list of companies that recruited from Indian
business schools' one-year executive programmes. Each set of notes starts with the search it
came from, which names the programme and the graduating class.

Rules:
- One record per company per page. Include only companies the notes say recruited from that
  programme for that class.
- programme_key: the programme the notes are about, as one of these keys:
{keys}
- season: the graduating class year, for example 2025 for the class of 2024-25.
- company: spelled exactly as in the notes.
- source_url: the link of the page that names the company, from the notes. Skip the company
  if there is none.
- source_kind: "official" for the school's own site, "news" for a news site, else "other".
- evidence: the shortest phrase from the notes that names the company as a recruiter, copied
  word for word, or empty.
- roles: the role or function offered, only if the notes say.
- Skip generic entries such as "startups" or "others". Never invent details."""

VERIFY_SYSTEM = """Open the web page or PDF you are given and read it. Then reply in exactly this format, with nothing else:
READABLE: <YES if you could read the page's text, NO if not>
COMPANIES: <every recruiting company the page names, separated by semicolons, spelled as on the page, or NONE>"""


class Recruit(BaseModel):
    programme_key: str = ""
    season: Optional[Union[int, str]] = None
    company: str = ""
    source_url: str = ""
    source_kind: str = "other"
    evidence: Optional[str] = None
    roles: Optional[str] = None


class RecruitList(BaseModel):
    recruits: list[Recruit] = []


def query_for(key: str, season: int) -> str:
    return f"{store.PROGRAMMES[key][2]} final placement report class of {season} recruiters"


def plan_queries(user_query: str | None = None, n: int = 1,
                 today: date | None = None) -> list[str]:
    if user_query and user_query.strip():
        key, season = store.target_of(user_query)
        return [query_for(key, season)] if key and season else [user_query.strip()]
    return [query_for(k, s) for k, s in store.next_targets(n)]


def search(llm, query: str) -> str:
    return llm.search(SEARCH_SYSTEM.format(today=date.today().isoformat()),
                      f"Find the recruiters: {query}", max_tokens=3500)


def extract(llm, notes: str) -> list[Recruit]:
    return llm.structured(EXTRACT_SYSTEM.format(keys=_KEYS),
                          f"<notes>\n{notes[:24000]}\n</notes>", RecruitList,
                          max_tokens=8000).recruits


def _season(value) -> int | None:
    """2025 from 2025, '2025', 'class of 2024-25' or '2024-2025'."""
    s = str(value or "")
    m = re.search(r"(20\d\d)\s*[-–/]\s*(\d{2,4})", s)
    if m:
        end = m.group(2)
        return int(end) if len(end) == 4 else int(m.group(1)[:2] + end)
    m = re.search(r"20\d\d", s)
    return int(m.group()) if m else None


def validate(items: list[Recruit], notes: str) -> tuple[list[dict], int, int]:
    """Returns (records, dropped, cleared). A company is kept only when its name appears in
    the notes and its link is on a site the notes mention."""
    records, seen, dropped, cleared = [], set(), 0, 0
    lowered = notes.lower()
    for r in items:
        key = (r.programme_key or "").strip().lower()
        season = _season(r.season)
        name = " ".join((r.company or "").split()).strip(" .,;-")
        url = (r.source_url or "").strip()
        uk = store.url_key(url)
        ck = store.company_key(name)
        if (key not in store.PROGRAMMES or season not in store.seasons_for(key)
                or not ck or len(name) > 120 or name.lower() in GENERIC
                or not url.lower().startswith(("http://", "https://"))
                or uk.split("/")[0] not in lowered or not store.name_in(name, notes)):
            dropped += 1
            continue
        if (key, season, ck, uk) in seen:
            continue
        seen.add((key, season, ck, uk))
        evidence = (r.evidence or "").strip()
        if evidence and not store.quoted_in(evidence, notes):
            evidence, cleared = "", cleared + 1
        kind = r.source_kind if r.source_kind in ("official", "news") else "other"
        records.append({
            "programme_key": key, "season": season, "company": name, "company_key": ck,
            "roles": (r.roles or "").strip() or None, "source_url": url, "url_key": uk,
            "source_kind": kind, "evidence": evidence or None,
            "status": "open",   # the shared workflow counts closed records; none close here
        })
    return records, dropped, cleared


def verify(llm, url: str) -> dict:
    text = llm.search(VERIFY_SYSTEM, f"Open this page: {url}", max_tokens=2500) or ""
    readable = re.search(r"READABLE:\s*YES", text, re.I) is not None
    m = re.search(r"COMPANIES:\s*(.+)", text, re.S)
    names = []
    if m and not m.group(1).strip().upper().startswith("NONE"):
        names = [x.strip() for x in re.split(r"[;\n]", m.group(1)) if x.strip()]
    return {"readable": readable and bool(names), "names": names}