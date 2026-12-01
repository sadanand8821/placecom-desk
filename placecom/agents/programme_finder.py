"""Finds programmes from companies' own job postings in India, through Crustdata.
Grouped counts (free) show which large companies are posting programme-style roles; one
posting per company and programme (about 0.03 credits) gives the link, date and requirements.
No model is used."""
import re
from datetime import date, datetime, timedelta

from sqlalchemy import select, update

from .. import programmes as store
from ..db import engine
from .company_discovery import search_term
from .job_lister import _flatten

PHRASES = {
    "Management Trainee": "trainee", "Management Associate": "trainee",
    "Associate Product Manager": "mba_track", "MBA Graduate": "mba_track",
    "Graduate Program": "mba_track", "Graduate Programme": "mba_track",
    "Leadership Program": "leadership", "Leadership Programme": "leadership",
    "Rotational Program": "rotational", "Rotational Programme": "rotational",
    "General Management": "leadership",
}
WINDOW_DAYS, REFRESH_DAYS, STALE_DAYS, MIN_HEADCOUNT = 60, 14, 21, 1000

RANGE = re.compile(r"(\d{1,2})\s*\+?\s*(?:-|\u2013|to)\s*(\d{1,2})\s*\+?\s*(?:years?|yrs?)", re.I)
MINIMUM = re.compile(r"(?:minimum|min\.?|at least)\s*(?:of\s*)?(\d{1,2})\s*\+?\s*(?:years?|yrs?)"
                     r"|(\d{1,2})\s*\+\s*(?:years?|yrs?)", re.I)
FRESHER = re.compile(r"\bfreshers?\b|\b0\s*(?:-|\u2013|to)\s*1\s*(?:years?|yrs?)", re.I)
DEGREE = re.compile(r"\b(MBA|PGDM|PGDBM|PGP|post[- ]?graduate)\b", re.I)


STARTS = {"Management Associate", "Management Trainee", "General Management", "MBA Graduate"}
INTERN = re.compile(r"\bintern(ship)?s?\b", re.I)


def title_ok(title: str, phrase: str) -> bool:
    """'Management Associate' must start the title; programme words may appear anywhere.
    Internships never count."""
    if INTERN.search(title or ""):
        return False
    t = " ".join(re.sub(r"[^a-z0-9 ]", " ", (title or "").lower()).split())
    p = " ".join(phrase.lower().split())
    if phrase in STARTS:
        return re.sub(r"^(senior|sr|junior|jr)\s+", "", t).startswith(p)
    return f" {p} " in f" {t} "


def experience(text: str) -> tuple[int | None, int | None]:
    m = RANGE.search(text or "")
    if m:
        lo, hi = int(m.group(1)), int(m.group(2))
        return (lo, hi) if lo <= hi <= 30 else (None, None)
    m = MINIMUM.search(text or "")
    if m:
        v = int(m.group(1) or m.group(2))
        return (v, None) if v <= 30 else (None, None)
    return (0, 1) if FRESHER.search(text or "") else (None, None)


def evidence(text: str) -> str | None:
    for part in re.split(r"(?<=[.!?])\s+|\n|\u2022", text or ""):
        s = " ".join(part.split())
        if s and (RANGE.search(s) or MINIMUM.search(s) or FRESHER.search(s) or DEGREE.search(s)):
            return s[:300]
    return None


def _listings(data: dict) -> list:
    return next((v for v in data.values()
                 if isinstance(v, list) and v and isinstance(v[0], dict)), [])


def latest_posting(cd, company_id: int, phrase: str, since: str) -> dict | None:
    data = cd._post("/job/search", {
        "filters": {"op": "and", "conditions": [
            {"field": "company.basic_info.crustdata_company_id", "type": "in", "value": [company_id]},
            {"field": "location.country", "type": "=", "value": "India"},
            {"field": "job_details.title", "type": "[.]", "value": phrase},
            {"field": "metadata.date_added", "type": "=>", "value": since},
        ]},
        "limit": 1,
    })
    found = _listings(data)
    return found[0] if found else None


def _record(company: str, phrase: str, kind: str, raw: dict) -> dict | None:
    row = _flatten(raw, "programme")
    url = row.get("url")
    if not url:
        return None
    desc = row.get("description") or ""
    lo, hi = experience(desc)
    ev = evidence(desc)
    try:
        opened = datetime.fromisoformat(str((raw.get("metadata") or {}).get("date_added"))[:19]).date()
    except ValueError:
        opened = date.today()
    title = (row.get("title") or phrase)[:200]
    parts = re.split(r"\s[-\u2013|:]\s|,", title, maxsplit=1)
    record = {
        "url_key": f"posting:{store.name_key(company, phrase)}"[:300],
        "name_key": store.name_key(company, phrase),
        "company": company[:200], "name": title, "programme_type": kind, "url": url[:600],
        "eligibility": ev, "eligibility_evidence": ev, "experience_min": lo, "experience_max": hi,
        "graduation_years": None, "tracks": parts[1].strip()[:200] if len(parts) > 1 else None,
        "locations": row.get("city"), "window_open": opened, "window_close": None,
        "window_evidence": f"Posted on {opened.day} {opened:%B %Y} (company job posting).",
        "status": store.status_for(opened, None), "verified": "listing", "added_by": None,
    }
    if not title_ok(title, phrase):   # remembered as rejected, so it isn't paid for again daily
        record.update(verified="rejected", window_close=date.today(), status="closed",
                      eligibility=None, eligibility_evidence=None)
    return record


def _known() -> dict:
    with engine.connect() as conn:
        return dict(conn.execute(select(store.programmes.c.name_key, store.programmes.c.last_seen)
                                 .where(store.programmes.c.source_query == "crustdata")).all())


def _touch(name_keys: list[str]) -> None:
    if name_keys:
        with engine.begin() as conn:
            conn.execute(update(store.programmes).where(store.programmes.c.name_key.in_(name_keys))
                         .values(last_seen=datetime.now()))


def _close_stale() -> int:
    cutoff, closed = datetime.now() - timedelta(days=STALE_DAYS), 0
    with engine.begin() as conn:
        rows = conn.execute(select(store.programmes.c.id, store.programmes.c.last_seen).where(
            store.programmes.c.source_query == "crustdata", store.programmes.c.window_close.is_(None),
            store.programmes.c.last_seen < cutoff)).all()
        for pid, seen in rows:
            conn.execute(update(store.programmes).where(store.programmes.c.id == pid)
                         .values(window_close=seen.date()))
            closed += 1
    return closed


def run(run_obj, cd, refresh_days: int = REFRESH_DAYS) -> dict:
    since = (date.today() - timedelta(days=WINDOW_DAYS)).isoformat()
    with run_obj.step("programme_finder", "counts", "india") as note:
        pairs = []
        for phrase, kind in PHRASES.items():
            for b in search_term(cd, phrase, days=WINDOW_DAYS, size=25, min_headcount=MIN_HEADCOUNT):
                if b.get("name"):
                    pairs.append((phrase, kind, b))
        note["message"] = (f"{len(pairs)} company programmes found across {len(PHRASES)} titles "
                           f"(companies with {MIN_HEADCOUNT:,}+ employees, last {WINDOW_DAYS} days).")

    known, now = _known(), datetime.now()
    todo, fresh = [], []
    for phrase, kind, b in pairs:
        nk = store.name_key(b["name"], phrase)
        seen = known.get(nk)
        (fresh.append(nk) if seen and seen > now - timedelta(days=refresh_days)
         else todo.append((phrase, kind, b)))
    _touch(fresh)

    with run_obj.step("programme_finder", "postings", "fetch") as note:
        records, skipped = [], 0
        for phrase, kind, b in todo:
            if run_obj.budget.remaining()["credits"] < 0.03:
                skipped += 1
                continue
            raw = latest_posting(cd, b["company_id"], phrase, since)
            if raw and (rec := _record(b["name"], phrase, kind, raw)):
                records.append(rec)
        added, updated = store.upsert(records, "crustdata")
        note["message"] = (f"Read {len(todo) - skipped} postings: {added} new programmes, {updated} "
                           f"updated; {len(fresh)} recently checked ones kept as they are"
                           + (f"; {skipped} left for the next run (credit cap)." if skipped else "."))
    closed = _close_stale()
    store.refresh_status()
    return {"found": len(pairs), "read": len(todo) - skipped, "added": added,
            "updated": updated, "kept": len(fresh), "skipped": skipped, "closed": closed}
