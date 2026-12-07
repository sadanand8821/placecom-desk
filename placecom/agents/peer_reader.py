"""Reads placement reports directly: downloads each one (PDF or web page), takes out its text,
and asks the model to list the companies the text names. A company is kept only when its name
is in the downloaded text, so nothing comes from the model's memory. Downloading costs nothing;
listing uses model tokens, and finding links uses web search."""
import html
import io
import re
from datetime import date

import httpx
from pydantic import BaseModel

from .. import peer_recruiters as store

HEADERS = {
    "User-Agent": ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
                   "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"),
    "Accept": "application/pdf,text/html;q=0.9,*/*;q=0.8",
}
CHUNK = 12000        # characters of report text per model call
MAX_CHUNKS = 5       # at most this many calls per report
MIN_TEXT = 400       # less readable text than this usually means logos or a blocked page
GENERIC = {"startups", "others", "and more", "many more", "various", "etc", "leading firms",
           "top firms", "mncs", "consulting firms"}
NOT_RECRUITERS = ("iim", "indian institute of management", "xlri", "nirf", "aacsb", "amba",
                  "equis", "management development institute")

LIST_SYSTEM = """You read text taken from a business school's placement report or placement page.
List every company the text names as a recruiter for {label}, class of {season}: companies
that hired, made offers or took part in the placement process.

Rules:
- Copy each company name exactly as written in the text.
- Leave out the school itself, rankings, accreditation bodies, partner universities, and any
  company named only as a past employer of the students (for example in a batch profile).
- If the text clearly covers a different programme or a different year, list nothing.
- Never add a company that is not in the text."""

LINK_SYSTEM = """You find links to placement reports using web search. Today is {today}.
Search once. Do not open or read the pages. Reply only with links that look like a placement
report, placement statistics page or placement press release for the programme and class you
are given, one per line, each followed by a few words saying what it is. Prefer PDFs on the
school's own website. If nothing fits, reply NOT FOUND."""


class CompanyList(BaseModel):
    companies: list[str] = []


def tidy(text: str) -> str:
    lines = (re.sub(r"[ \t\u00a0]+", " ", ln).strip() for ln in (text or "").splitlines())
    return "\n".join(ln for ln in lines if ln)


def download(url: str) -> tuple[str, str]:
    """(text, how it went). Text is empty when the download or reading failed."""
    try:
        r = httpx.get(url, headers=HEADERS, timeout=40, follow_redirects=True)
    except httpx.HTTPError as e:
        return "", f"could not download ({type(e).__name__})"
    if r.status_code >= 400:
        return "", f"the site answered {r.status_code}"
    if "pdf" in r.headers.get("content-type", "").lower() or r.content[:5] == b"%PDF-":
        from pypdf import PdfReader
        try:
            reader = PdfReader(io.BytesIO(r.content))
            text = "\n".join((p.extract_text() or "") for p in reader.pages)
        except Exception as e:
            return "", f"could not read the PDF ({type(e).__name__})"
        return tidy(text), f"PDF of {len(reader.pages)} pages"
    body = re.sub(r"(?is)<(script|style|noscript)[^>]*>.*?</\1>", " ", r.text)
    body = re.sub(r"(?s)<[^>]+>", "\n", body)
    return tidy(html.unescape(body)), "web page"


def extract(llm, text: str, key: str, season: int) -> list[str]:
    system = LIST_SYSTEM.format(label=store.label(key), season=season)
    names = []
    for i in range(0, min(len(text), CHUNK * MAX_CHUNKS), CHUNK):
        names += llm.structured(system, f"<text>\n{text[i:i + CHUNK]}\n</text>",
                                CompanyList, max_tokens=3000).companies
    return names


def records(names: list[str], text: str, key: str, season: int, url: str,
            kind: str) -> list[dict]:
    out, seen = [], set()
    for raw in names:
        name = " ".join((raw or "").split()).strip(" .,;:-•")
        ck = store.company_key(name)
        if (not ck or ck in seen or len(name) > 120 or name.lower() in GENERIC
                or ck.startswith(NOT_RECRUITERS) or not store.name_in(name, text)):
            continue
        seen.add(ck)
        out.append({"programme_key": key, "season": season, "company": name,
                    "company_key": ck, "source_url": url, "url_key": store.url_key(url),
                    "source_kind": kind, "verified": "in_report"})
    return out


def read_one(llm, rep: dict) -> str:
    """Downloads one report, lists its recruiters and saves them. Returns what happened."""
    key, season, url = rep["programme_key"], rep["season"], rep["url"]
    where = f"{store.label(key)} class of {season}"
    text, how = download(url)
    if not text and how.startswith(("could not", "the site")):
        store.mark_report(rep["id"], "failed", note=how)
        return f"{where}: {how}."
    if len(text) < MIN_TEXT:
        store.mark_report(rep["id"], "no_text", chars=len(text), note=how)
        return (f"{where}: {how} with almost no readable text, probably logos. Type the "
                "names in with --add.")
    names = extract(llm, text, key, season)
    recs = records(names, text, key, season, url, rep["kind"])
    added, _ = store.upsert(recs)
    store.mark_report(rep["id"], "read", chars=len(text), found=len(recs), note=how)
    dropped = max(len({store.company_key(n) for n in names}) - len(recs), 0)
    cut = " Only the first part was read." if len(text) > CHUNK * MAX_CHUNKS else ""
    return (f"{where}: {how}, {len(text):,} characters. Kept {len(recs)} companies "
            f"({added} new); dropped {dropped} whose name was not in the text.{cut}")


def find_links(llm, key: str, season: int) -> tuple[str, list[str]]:
    query = f"{store.PROGRAMMES[key][2]} placement report class of {season}"
    text = llm.search(LINK_SYSTEM.format(today=date.today().isoformat()),
                      f"Find links for: {query}", max_tokens=800) or ""
    store.save_notes(query, text)   # also records when this pair was last searched
    urls = []
    for u in re.findall(r"https?://[^\s<>\"'|)\]]+", text):
        u = u.rstrip(".,;:*")
        if u not in urls:
            urls.append(u)
    urls.sort(key=lambda u: store.kind_of(key, u) != "official")
    return text, urls[:3]