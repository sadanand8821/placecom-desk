"""Reads open case and business competitions from Unstop's public listing data.
Unstop hosts every competition shown; we keep only the facts needed to list and filter
them, attribute them to Unstop, and link back there for details and registration."""
import html
import re
import time
from datetime import date, datetime

import httpx

from .. import casecomps as store
from .casecomp_scout import _tidy

BASE = "https://unstop.com/api/public/opportunity/search-result"
HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; placecom-desk/1.0; MDI placement committee)",
           "Accept": "application/json"}
PER_PAGE, MAX_PAGES, PAUSE = 50, 20, 2.5

ELIGIBILITY_GROUPS = {"Management", "Postgraduate", "Undergraduate", "Engineering Students",
                      "Arts, Commerce, Sciences & Others", "Medical", "Law", "All", "Fresher",
                      "School Students", "Experienced Professionals"}
MBA_GROUPS = {"Management", "Postgraduate", "All", "Experienced Professionals"}
BUSINESS_FILTERS = {"Case Study", "Strategy", "Marketing", "Finance", "Consulting", "Business",
                    "Product", "Operations", "HR", "Analytics", "Entrepreneurship"}
BUSINESS_FUNCTIONS = {"Strategy & Planning", "Business Analysis", "Management Consulting",
                      "General Marketing", "Brand Marketing", "Business Development",
                      "Investment Banking", "Finance", "Product Management", "Operations",
                      "Human Resources", "Sales", "Digital Marketing", "Supply Chain",
                      "Data Analysis", "Market Research", "Corporate Finance"}
NON_BUSINESS = {"Biotechnology", "Life Sciences Research", "Software Development",
                "Cyber Security", "Applied Research", "Games & Sports", "Quizzes & Treasure Hunt"}
AREAS = [("marketing", ("Marketing", "Brand")), ("finance", ("Finance", "Investment", "Banking")),
         ("operations", ("Operations", "Supply Chain")), ("hr", ("Human Resources", "HR")),
         ("product", ("Product",)), ("strategy", ("Strategy", "Consulting", "Business")),
         ("tech", ("Data", "Analytics"))]
ACADEMIC = re.compile(r"institute|college|university|school|\biim\b|\biit\b|\bnit\b|academy|"
                      r"department|faculty", re.I)


def _names(value) -> set:
    if not isinstance(value, list):
        return set()
    return {(v.get("name") or v.get("title")) if isinstance(v, dict) else v for v in value} - {None}


def _date(value) -> date | None:
    try:
        return datetime.fromisoformat(str(value)).date()
    except (TypeError, ValueError):
        return None


def is_business(item: dict) -> bool:
    filters, funcs = _names(item.get("filters")), _names(item.get("workfunction"))
    if not filters & MBA_GROUPS or item.get("subtype") == "online_coding_challenge":
        return False
    if funcs and funcs <= NON_BUSINESS and not filters & BUSINESS_FILTERS:
        return False      # e.g. a biotech "case" quiz
    return (item.get("subtype") == "case_competition" or bool(filters & BUSINESS_FILTERS)
            or bool(funcs & BUSINESS_FUNCTIONS))


def ppo_from(item: dict) -> tuple[str, str | None]:
    """The organiser's own sentence about a PPO or PPI, from the description or prizes."""
    text = html.unescape(re.sub(r"<[^>]+>", " ", item.get("details") or ""))
    for p in item.get("prizes") or []:
        if isinstance(p, dict):
            text += f"\n{p.get('rank') or ''}: {p.get('others') or ''}"
    for part in re.split(r"(?<=[.!?])\s+|\n|\u2022", text):
        sentence = " ".join(part.split())
        if store.PPO_WORDS.search(sentence):
            low = sentence.lower()
            offer = bool(re.search(r"\bppos?\b|placement offer", low))
            interview = bool(re.search(r"\bppis?\b|placement interview", low))
            status = "ppo" if offer and not interview else "ppi" if interview and not offer else "ppo_or_ppi"
            return status, sentence[:300]
    return "unclear", None


def _prize(prizes) -> str | None:
    prizes = [p for p in prizes or [] if isinstance(p, dict)]
    total = sum(p["cash"] for p in prizes if isinstance(p.get("cash"), (int, float)))
    parts = [f"\u20b9{int(total):,} in cash prizes"] if total else []
    others = [_tidy(p.get("others") or "") for p in prizes if _tidy(p.get("others") or "")]
    if others:
        parts.append(others[0][:120])
    return "; ".join(parts) or None


def _area(filters: set, funcs: set) -> str:
    words = " ".join(sorted(filters | funcs))
    return next((area for area, keys in AREAS if any(k in words for k in keys)), "general")


def to_record(item: dict) -> dict | None:
    path = item.get("public_url") or ""
    url = f"https://unstop.com/{path.lstrip('/')}" if path else item.get("seo_url")
    if not url or not str(url).startswith("http"):
        return None
    filters, funcs = _names(item.get("filters")), _names(item.get("workfunction"))
    reg = item.get("regnRequirements") or {}
    org = item.get("organisation")
    org_name = _tidy(org.get("name") if isinstance(org, dict) else (org or "")) or None
    festival = item.get("festival")
    festival = _tidy(festival.get("name")) if isinstance(festival, dict) else None
    name = _tidy(item.get("title") or "")
    if not name:
        return None
    deadline = _date(reg.get("end_regn_dt")) or _date(item.get("end_date"))
    groups = sorted(filters & ELIGIBILITY_GROUPS)
    lo, hi = reg.get("min_team_size"), reg.get("max_team_size")
    team = (f"{lo}" if lo == hi else f"{lo} to {hi}") + " members" if lo and hi else None
    ppo, evidence = ppo_from(item)
    return {
        "url_key": store.url_key(url),
        "name_key": store.name_key(f"{name} {org_name or ''}"),
        "name": name[:200] + (f" ({festival})" if festival and festival.lower() not in name.lower() else "")[:0],
        "organiser": (org_name + (f", {festival}" if festival else ""))[:200] if org_name else festival,
        "organiser_type": "b_school" if org_name and ACADEMIC.search(org_name) else "corporate",
        "url": url[:600], "deadline": deadline,
        "status": "unknown" if deadline is None else ("closed" if deadline < date.today() else "open"),
        "area": _area(filters, funcs), "prize": _prize(item.get("prizes")), "team_size": team,
        "eligibility": ("Open to: " + ", ".join(groups)) if groups else None,
        "eligibility_level": "open_mba" if set(groups) & MBA_GROUPS else "not_mba",
        "ppo_status": ppo, "ppo_evidence": evidence, "verified": "listing",
        "paid_entry": 1 if item.get("isPaid") else 0,
    }


def read_open() -> tuple[list[dict], dict]:
    records, seen, read, pages = [], set(), 0, 0
    with httpx.Client(headers=HEADERS, timeout=20, follow_redirects=True) as client:
        for page in range(1, MAX_PAGES + 1):
            r = client.get(BASE, params={"opportunity": "competitions", "page": page,
                                         "per_page": PER_PAGE, "oppstatus": "open"})
            r.raise_for_status()
            d = r.json().get("data", {})
            items = (d.get("data") if isinstance(d, dict) else d) or []
            pages, read = pages + 1, read + len(items)
            for it in items:
                if it.get("id") in seen:
                    continue
                seen.add(it.get("id"))
                if is_business(it) and (rec := to_record(it)):
                    records.append(rec)
            last = d.get("last_page") if isinstance(d, dict) else None
            total = d.get("total") if isinstance(d, dict) else None
            if not items or (last and page >= last) or (total and page * PER_PAGE >= total):
                break   # a short page alone doesn't mean the end: Unstop hides a few per page
            time.sleep(PAUSE)
    ppo = sum(1 for r in records if r["ppo_status"] in store.POSITIVE)
    return records, {"read": read, "pages": pages, "ppo": ppo}


def run(run_obj) -> dict:
    with run_obj.step("unstop_reader", "competitions", "open") as note:
        records, stats = read_open()
        note["message"] = (f"Read {stats['read']} open competitions on Unstop in {stats['pages']} "
                           f"requests; {len(records)} are business or case competitions open to "
                           f"MBA students, {stats['ppo']} of them mentioning a PPO or PPI.")
    with run_obj.step("casecomp_store", "competitions", "save") as note:
        added, updated = store.upsert(records, "unstop")
        closed = store.refresh_status()
        note["message"] = f"{added} new, {updated} updated, {closed} closed after their deadline."
    return {"read": stats["read"], "kept": len(records), "added": added, "updated": updated,
            "closed": closed, "ppo": stats["ppo"]}
