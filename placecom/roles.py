"""Role search terms derived from students' own target roles.

Each target role becomes a search term: a short title phrase, plus its domain when that
domain is required for the student (see domain_mode). A preferred domain only affects
scoring. Keys identify terms everywhere else in the system."""
import json
import os
import re
import sys
import time

import pandas as pd
from sqlalchemy import select

from .db import engine, students

# ---------- titles into search phrases ----------

NOISE = re.compile(
    r"\b(senior|sr|junior|jr|lead|principal|staff|group|chief|head of|head|"
    r"associate|assistant|global|regional|india|ii|iii|iv|i)\b", re.I)
TRAILING = re.compile(r"[-–—,(].*$")
BASE_TERMS = {"all_roles": None}

GENERIC = {"manager", "director", "lead", "head", "officer", "executive", "specialist",
           "consultant", "analyst", "president", "vice", "vp", "partner", "advisor",
           "of", "and", "the", "for", "in", "&"}
EDGE_STOP = {"of", "and", "the", "for", "in", "&"}

_PUNCT = re.compile(r"[^\w\s]")
_STEM = {"management": "manager", "mgr": "manager"}
DOMAIN_STOP = {
    "and", "of", "the", "for", "in", "with", "services", "service", "solutions",
    "technology", "technologies", "business", "management", "manager", "operations",
    "data", "analysis", "india", "global", "team", "group",
}


def _words(text):
    return _PUNCT.sub(" ", (text or "").lower()).split()


def _phrase(text):
    return " ".join(_STEM.get(w, w) for w in _words(text))


def is_specific(term):
    """False for titles that reduce to generic words, like 'Manager' or 'Director'."""
    return any(w.lower() not in GENERIC for w in (term or "").split())


def normalise_title(title):
    """'Senior Product Manager - Growth' becomes 'Product Manager'.
    Returns None when what is left is too generic to search."""
    words = NOISE.sub(" ", TRAILING.sub("", title or "")).split()
    while words and words[0].lower() in EDGE_STOP:
        words = words[1:]
    while words and words[-1].lower() in EDGE_STOP:
        words = words[:-1]
    t = " ".join(words)
    return t if len(t) >= 4 and is_specific(t) else None


def domain_phrase(title):
    """The qualifier after a dash or comma, cut to two meaningful words."""
    m = re.search(r"[-–—,(](.*)$", title or "")
    if not m:
        return None
    words = [w for w in _words(m.group(1)) if w not in DOMAIN_STOP]
    return " ".join(words[:2]) or None


def qualifier_words(title):
    m = re.search(r"[-–—,(](.*)$", title or "")
    return set(_words(m.group(1))) - DOMAIN_STOP if m else set()


def key_for(term):
    return re.sub(r"\W+", "_", term.lower()).strip("_")[:48]


def term_key(term, domain=None):
    return key_for(f"{term} {domain}" if domain else term)


# ---------- matching listings ----------

def title_matches(title, term):
    """Exact phrase check without typo tolerance. 'Management' counts as 'Manager'."""
    t, p = _phrase(title), _phrase(term)
    return bool(p) and f" {p} " in f" {t} "


def domain_matches(text, domain):
    """The domain appears as a phrase in the text. No domain always matches."""
    if not domain:
        return True
    t, p = " ".join(_words(text)), " ".join(_words(domain))
    return bool(p) and f" {p} " in f" {t} "


# ---------- domain modes: strict filter or scoring preference ----------

INDUSTRY_FAMILIES = {
    "health": {"health", "healthcare", "medical", "medicine", "hospital", "hospitals",
               "pharma", "pharmaceutical", "pharmaceuticals", "clinical", "wellness",
               "telemedicine", "diagnostics", "biotech"},
    "finance": {"fintech", "banking", "bank", "banks", "finance", "financial", "payments",
                "payment", "insurance", "insurtech", "lending", "credit", "wealth",
                "investment", "investments", "nbfc"},
    "retail": {"retail", "ecommerce", "commerce", "consumer", "fmcg", "d2c", "cpg"},
    "education": {"education", "edtech", "learning", "school", "university"},
    "energy": {"energy", "renewable", "renewables", "solar", "power", "oil", "gas", "utilities"},
    "mobility": {"automotive", "auto", "mobility", "logistics", "transport", "aviation"},
    "media": {"media", "entertainment", "gaming", "advertising", "adtech"},
    "public": {"government", "policy", "ngo", "nonprofit", "csr"},
    "manufacturing": {"manufacturing", "industrial", "steel", "chemicals"},
    "realestate": {"construction", "infrastructure", "property"},
    "telecom": {"telecom", "telecommunications"},
    "recruitment": {"recruitment", "recruiting", "staffing", "hrtech"},
}


def industry_family(text):
    words = set(_words(text or ""))
    for family, vocab in INDUSTRY_FAMILIES.items():
        if words & vocab:
            return family
    return None


def background_families(profile):
    return {f for f in (industry_family(i) for i in profile.get("industries", [])) if f}


def domain_mode(title, profile, override=None):
    """('required' | 'preferred' | None, reason), decided from the student's background."""
    domain = domain_phrase(title)
    if not domain:
        return None, "No domain, so the title is searched broadly."
    if override in ("required", "preferred"):
        return override, "Set by hand."
    family = industry_family(domain)
    if family is None:
        return "preferred", (f"'{domain}' describes the kind of role, not an industry, "
                             f"so other roles with this title still count; "
                             f"'{domain}' raises their score.")
    if family in background_families(profile):
        return "required", (f"'{domain}' is in the {family} industry, where this "
                            f"student's background is. Generic versions of the title "
                            f"would bury the roles where that background counts.")
    return "preferred", (f"'{domain}' is in the {family} industry, which isn't in this "
                         f"student's background, so their skill in the function is what "
                         f"transfers; '{domain}' raises scores rather than filtering.")


# ---------- students' terms ----------

def student_terms(detail_json, profile_json):
    """[(title phrase, required domain or None)] for one student's target roles."""
    profile = json.loads(profile_json or "{}")
    out = []
    for role in json.loads(detail_json or "[]"):
        term = normalise_title(role.get("title", ""))
        if not term:
            continue
        mode, _ = domain_mode(role["title"], profile, role.get("domain_mode"))
        domain = domain_phrase(role["title"]) if mode == "required" else None
        if (term, domain) not in out:
            out.append((term, domain))
    return out


_ROWS: dict = {"at": 0.0, "rows": None}
ROWS_SECONDS = 60


def _cache_on() -> bool:
    """Only inside the dashboard, or when asked. Scripts and scheduled jobs that write a
    student and read it straight back always get fresh rows."""
    return "streamlit" in sys.modules or os.environ.get("PLACECOM_CACHE_ROWS") == "1"


def forget() -> None:
    """Drops the kept copy, so the next read is fresh. Called whenever titles are saved."""
    _ROWS.update(at=0.0, rows=None)


def _rows():
    if _cache_on() and _ROWS["rows"] is not None and time.time() - _ROWS["at"] < ROWS_SECONDS:
        return _ROWS["rows"]
    with engine.connect() as conn:
        rows = conn.execute(select(students.c.student_id, students.c.full_name,
                                   students.c.role_detail_json,
                                   students.c.profile_json)).all()
    if _cache_on():
        _ROWS.update(at=time.time(), rows=rows)
    return rows


def _row_for(student_id):
    """(role_detail_json, profile_json) for one student, from the same rows."""
    for sid, _, detail, prof in _rows():
        if sid == student_id:
            return detail, prof
    return None


def cohort_entries(min_students=1):
    """{key: (title phrase, required domain or None)} across the cohort."""
    owners = {}
    for sid, _, detail, prof in _rows():
        for entry in student_terms(detail, prof):
            owners.setdefault(entry, set()).add(sid)
    out = {}
    for (term, domain), who in sorted(owners.items(), key=lambda kv: -len(kv[1])):
        if len(who) >= min_students:
            out[term_key(term, domain)] = (term, domain)
    return out


def cohort_terms(min_students=1):
    """{key: title phrase}, plus all_roles. Required domains are in cohort_domains()."""
    terms = dict(BASE_TERMS)
    terms.update({k: t for k, (t, _) in cohort_entries(min_students).items()})
    return terms


def cohort_domains():
    """{key: required domain} for the terms that have one."""
    return {k: d for k, (_, d) in cohort_entries().items() if d}


def student_families(student_id):
    row = _row_for(student_id)
    if not row:
        return []
    return [term_key(t, d) for t, d in student_terms(row[0], row[1])]


def overview():
    """Which students want which term."""
    records = []
    for sid, name, detail, prof in _rows():
        for term, domain in student_terms(detail, prof):
            records.append({"term": term + (f" [{domain}]" if domain else ""),
                            "key": term_key(term, domain),
                            "student_id": sid, "student": name})
    return pd.DataFrame(records)


def student_domain_words(student_id, profile=None):
    """Domain words for scoring, from role qualifiers plus the profile's industries."""
    row = _row_for(student_id)
    if not row:
        return set()
    words = set()
    for role in json.loads(row[0] or "[]"):
        words |= qualifier_words(role.get("title", ""))
    prof = profile or json.loads(row[1] or "{}")
    for industry in prof.get("industries", []):
        words |= set(_words(industry))
    return {w for w in words if len(w) > 2} - DOMAIN_STOP
