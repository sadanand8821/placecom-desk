"""Hiring news agent. Reads public news feeds (headlines and their short descriptions only),
keeps items about hiring, and has the small model sort and summarise them in its own words."""
import calendar
import html
import re
from datetime import datetime
from difflib import SequenceMatcher
from typing import Literal, Optional
from urllib.parse import urlencode

from pydantic import BaseModel

from .. import news as store
from .casecomp_scout import _tidy


def gnews(query: str) -> str:
    return "https://news.google.com/rss/search?" + urlencode(
        {"q": query, "hl": "en-IN", "gl": "IN", "ceid": "IN:en"})


FEEDS = [
    ("Mint companies", "https://www.livemint.com/rss/companies"),
    ("MBA hiring", gnews("MBA hiring OR recruitment India when:2d")),
    ("Campus placements", gnews('"campus placements" OR "final placements" OR "placement season" when:2d')),
    ("Hiring plans", gnews("hiring plans India managers OR headcount when:2d")),
    ("Programmes", gnews('"leadership programme" OR "management trainee" OR "graduate programme" India when:3d')),
    ("ETHRWorld", gnews("site:hr.economictimes.indiatimes.com hiring OR recruitment when:2d")),
    ("Freezes and layoffs", gnews('layoffs OR "hiring freeze" India when:2d')),
]
INCLUDE = re.compile(
    r"\b(hir(e|es|ed|ing)|recruit\w*|placement\w*|campus|mba|b-?schools?|management trainee|"
    r"leadership (programme|program)|graduate (programme|program)|layoffs?|job cuts?|"
    r"hiring freeze|headcount|freshers|workforce|talent)\b", re.I)

SORT_SYSTEM = """You sort business news headlines for an MBA placement committee in India.
Be strict: most headlines are not relevant.

For each item decide:
- relevant: true only if it is about hiring or job cuts at companies, campus or final
  placements at business schools, or graduate, management-trainee or leadership hiring
  programmes, AND it affects jobs in India for MBA graduates or experienced managers.
  Always false for: government or public-sector recruitment notices; job-alert or
  "apply online" posts for single vacancies; news only about another country's jobs or
  visas; university courses, workshops or events; markets, results and products.
- kind: "hiring_plans", "campus", "programme", "freeze_or_layoffs", "appointment" (a
  leadership appointment), or "other".
- company: the main company named, as written, or null.
- mba_relevance: "high" if it directly concerns hiring MBAs, managers or campus placements;
  "medium" if it concerns hiring at a company MBAs would join; "low" otherwise.
- summary: one sentence in your own words, at most 25 words, using only the headline and
  description given. Do not copy the headline, and never add facts that are not in the item.

Return one entry per item, using its number as id."""


class Verdict(BaseModel):
    id: int
    relevant: bool = False
    kind: Literal["hiring_plans", "campus", "programme", "freeze_or_layoffs",
                  "appointment", "other"] = "other"
    company: Optional[str] = None
    mba_relevance: Literal["high", "medium", "low"] = "low"
    summary: Optional[str] = None


class Verdicts(BaseModel):
    items: list[Verdict] = []


def fetch(timeout: float = 15.0) -> tuple[list[dict], dict]:
    import feedparser
    import httpx

    items, stats = [], {}
    headers = {"User-Agent": "Mozilla/5.0 (compatible; placecom-news/1.0)"}
    with httpx.Client(timeout=timeout, headers=headers, follow_redirects=True) as client:
        for name, url in FEEDS:
            try:
                r = client.get(url)
                r.raise_for_status()
                got = 0
                for e in feedparser.parse(r.content).entries[:40]:
                    title = html.unescape((e.get("title") or "").strip())
                    link = e.get("link") or ""
                    src = e.get("source")
                    source = (src.get("title") if isinstance(src, dict) else None) or name
                    if title.endswith(f" - {source}"):
                        title = title[: -len(source) - 3].strip()
                    t = e.get("published_parsed") or e.get("updated_parsed")
                    snippet = html.unescape(re.sub(r"<[^>]+>", " ", e.get("summary") or ""))
                    if title and link.startswith("http"):
                        items.append({"title": title, "url": link, "source": source, "feed": name,
                                      "published": datetime.fromtimestamp(calendar.timegm(t)) if t else None,
                                      "snippet": " ".join(snippet.split())[:500]})
                        got += 1
                stats[name] = got
            except Exception as ex:
                stats[name] = f"failed ({type(ex).__name__})"
    return items, stats


EXCLUDE = re.compile(r"apply online|recruitment 20\d\d|notification out|vacanc(y|ies)|"
                     r"admit card|sarkari|govt jobs?|government jobs?|walk-?in", re.I)
BLOCKED_SOURCES = re.compile(r"jobalert|sarkari|freshersworld|jagran josh|careerpower|"
                             r"testbook|adda247", re.I)


def excluded(title: str, source: str) -> bool:
    return bool(EXCLUDE.search(title or "") or BLOCKED_SOURCES.search(source or ""))


def prefilter(items: list[dict]) -> list[dict]:
    return [i for i in items if INCLUDE.search(f"{i['title']} {i['snippet']}")
            and not excluded(i["title"], i["source"])]


def classify(llm, rows: list[dict]) -> list[Verdict]:
    lines = [f"[{r['id']}] {r['title']} | {r['source'] or ''} | {(r['snippet'] or '')[:300]}"
             for r in rows]
    return llm.structured(SORT_SYSTEM, "Items:\n" + "\n".join(lines), Verdicts,
                          max_tokens=3500).items


def check(verdicts: list[Verdict], rows: list[dict], index: dict) -> dict:
    by_id, out = {r["id"]: r for r in rows}, {}
    for v in verdicts:
        row = by_id.get(v.id)
        if not row:
            continue
        summary = _tidy(v.summary or "")
        if summary and SequenceMatcher(None, summary.lower(), row["title"].lower()).ratio() > 0.9:
            summary = ""   # it just copied the headline
        if len(summary) > 220:
            summary = summary[:217].rsplit(" ", 1)[0] + "..."
        match = store.match_company(v.company, row["title"], index)
        out[v.id] = {"relevant": v.relevant, "kind": v.kind, "mba_relevance": v.mba_relevance,
                     "company_name": match[1] if match else (v.company or None),
                     "company_id": match[0] if match else None, "summary": summary or None,
                     "score": store.base_score(v.mba_relevance, v.kind, bool(match))}
    return out
