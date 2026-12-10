"""Companies that recruit from other top schools' one-year executive programmes, class by
class, each with the page that names it. Filled by the peer scout (agents/peer_scout.py), and
by hand for reports that show recruiters only as logos. Nothing here calls an outside service,
and everything stored is public company information, with no personal data."""
import re
from datetime import datetime, timedelta

import pandas as pd
from sqlalchemy import (Column, DateTime, Integer, String, Table, Text, UniqueConstraint,
                        func, insert, select, update)

from .db import engine, meta

# key: (school, programme, words to search with, first graduating class)
PROGRAMMES = {
    "iima-pgpx": ("IIM Ahmedabad", "MBA-PGPX", "IIM Ahmedabad MBA-PGPX one year MBA", 2023),
    "iimb-epgp": ("IIM Bangalore", "EPGP", "IIM Bangalore EPGP one year MBA", 2023),
    "iimc-mbaex": ("IIM Calcutta", "MBAEx", "IIM Calcutta MBAEx one year MBA", 2023),
    "iiml-ipmx": ("IIM Lucknow", "IPMX", "IIM Lucknow IPMX one year MBA", 2023),
    "iimi-epgp": ("IIM Indore", "EPGP", "IIM Indore EPGP one year MBA", 2023),
    "iimk-pgpbl": ("IIM Kozhikode", "PGP-BL", "IIM Kozhikode PGP-BL one year MBA", 2023),
    "iimm-pgpex": ("IIM Mumbai", "MBA-PGPEx", "IIM Mumbai MBA-PGPEx one year MBA", 2026),
    "xlri-expgdm": ("XLRI Jamshedpur", "Executive PGDM",
                    "XLRI Jamshedpur executive PGDM one year", 2023),
}
SEASONS = [2023, 2024, 2025, 2026]   # graduating class: 2025 means the class of 2024-25

# Companies that already come to MDI for the NMP. Add to this as more come.
CAMPUS_NOW = ["Accenture", "Infosys", "LTM"]

# Different names for the same company, after company_key() has tidied them.
ALIASES = {
    "ltimindtree": "ltm", "lti mindtree": "ltm", "lti": "ltm", "mindtree": "ltm",
    "l and t infotech": "ltm", "larsen and toubro infotech": "ltm",
    "boston consulting": "bcg", "mckinsey": "mckinsey",
    "ernst and young": "ey", "pricewaterhousecoopers": "pwc",
    "jp morgan": "jpmorgan", "j p morgan": "jpmorgan", "jpmorgan chase": "jpmorgan",
    "tata consultancy": "tcs", "hindustan unilever": "hul",    "persistent systems": "persistent",
    "accenture operations": "accenture",
    "tvs motors": "tvs motor",     "infosys europe": "infosys",
    "bcg sea": "bcg",
    "alvarez and marshel": "alvarez and marsal",     "infosys consulting": "infosys",
    "infosys bpm": "infosys",
}
_SUFFIX = {"limited", "ltd", "pvt", "private", "inc", "llp", "plc", "corp", "corporation",
           "co", "company", "india", "group", "technologies", "services", "and"}

peer_notes = Table(
    "peer_notes", meta,
    Column("id", Integer, primary_key=True),
    Column("query", Text),
    Column("programme_key", String(20)),
    Column("season", Integer),
    Column("notes", Text, nullable=False),
    Column("extracted", Integer, nullable=False, default=0),
    Column("created_at", DateTime, nullable=False),
    extend_existing=True,
)
peer_recruits = Table(
    "peer_recruits", meta,
    Column("id", Integer, primary_key=True),
    Column("programme_key", String(20), nullable=False),
    Column("season", Integer, nullable=False),
    Column("company", String(200), nullable=False),
    Column("company_key", String(200), nullable=False),
    Column("roles", String(300)),
    Column("source_url", String(600), nullable=False),
    Column("url_key", String(300), nullable=False),
    Column("source_kind", String(12), nullable=False),   # official, news, other, manual
    Column("evidence", Text),
    # unverified, confirmed, not_on_page, unreadable, manual
    Column("verified", String(16), nullable=False, default="unverified"),
    Column("checked_at", DateTime),
    Column("added_by", String(120)),
    Column("first_seen", DateTime, nullable=False),
    Column("last_seen", DateTime, nullable=False),
    UniqueConstraint("programme_key", "season", "company_key", "url_key"),
    extend_existing=True,
)
for _t in (peer_notes, peer_recruits):
    _t.create(engine, checkfirst=True)

_COLS = set(peer_recruits.c.keys())
_LIMITS = {c.name: c.type.length for c in peer_recruits.c if getattr(c.type, "length", None)}
_ORDER = {k: i for i, k in enumerate(PROGRAMMES)}


# ---------- names, links and quotes ----------

def label(key: str) -> str:
    school, programme = PROGRAMMES[key][:2]
    return f"{school} {programme}"


def seasons_for(key: str) -> list[int]:
    return [s for s in SEASONS if s >= PROGRAMMES[key][3]]


def company_key(name: str | None) -> str:
    """'McKinsey & Company' -> 'mckinsey'. Two spellings of one company get the same key."""
    s = (name or "").lower().replace("&", " and ")
    s = re.sub(r"\(.*?\)", " ", s)
    words = re.sub(r"[^a-z0-9 ]+", " ", s).split()
    while words and words[0] == "the":
        words.pop(0)
    while len(words) > 1 and words[-1] in _SUFFIX and not (
            words[-1] == "india" and words[-2] == "of"):
        words.pop()
    key = " ".join(words)
    return ALIASES.get(key, key)


CAMPUS_KEYS = {company_key(n) for n in CAMPUS_NOW}


def url_key(url: str | None) -> str:
    u = re.sub(r"^https?://(www\.)?", "", (url or "").strip().lower()).split("#")[0]
    u = re.sub(r"[?&]utm_[^&]*", "", u)
    return u.rstrip("/?&")[:300]


def _squash(text: str | None) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[\"'“”‘’]", "", text or "")).strip().lower()


def quoted_in(snippet: str, notes: str) -> bool:
    s = _squash(snippet)
    return len(s) >= 3 and s in _squash(notes)


def name_in(name: str, notes: str) -> bool:
    """Whether the company name appears in the notes as a whole word or phrase."""
    s = _squash(name)
    return len(s) >= 2 and re.search(rf"(?<![a-z0-9]){re.escape(s)}(?![a-z0-9])",
                                     _squash(notes)) is not None


def target_of(query: str | None) -> tuple[str | None, int | None]:
    """('iima-pgpx', 2025) from a query naming that programme and year."""
    q = (query or "").lower()
    year = re.search(r"\b(20\d\d)\b", q)
    season = int(year.group(1)) if year else None
    for key, (_, _, words, _) in PROGRAMMES.items():
        if key in q or words.lower() in q:
            return key, season
    return None, season


# ---------- what the scout workflow calls ----------

def save_notes(query: str, notes: str) -> int:
    key, season = target_of(query)
    with engine.begin() as conn:
        return int(conn.execute(insert(peer_notes).values(
            query=query, programme_key=key, season=season, notes=notes, extracted=0,
            created_at=datetime.now())).inserted_primary_key[0])


def pending_notes(limit: int = 4) -> list[dict]:
    with engine.connect() as conn:
        rows = conn.execute(select(peer_notes.c.id, peer_notes.c.query, peer_notes.c.notes)
                            .where(peer_notes.c.extracted == 0)
                            .order_by(peer_notes.c.id).limit(limit)).all()
    return [{"id": i, "query": q, "notes": n} for i, q, n in rows]


def mark_extracted(ids: list[int]) -> None:
    if ids:
        with engine.begin() as conn:
            conn.execute(update(peer_notes).where(peer_notes.c.id.in_(ids))
                         .values(extracted=1))


def upsert(records: list[dict], query: str | None = None) -> tuple[int, int]:
    t, now = peer_recruits, datetime.now()
    added = updated = 0
    with engine.begin() as conn:
        for r in records:
            row = {k: (v[:_LIMITS[k]] if isinstance(v, str) and k in _LIMITS else v)
                   for k, v in r.items() if k in _COLS}
            row.setdefault("verified", "unverified")
            hit = conn.execute(select(t.c.id).where(
                t.c.programme_key == row["programme_key"], t.c.season == row["season"],
                t.c.company_key == row["company_key"], t.c.url_key == row["url_key"])).first()
            if hit:
                conn.execute(update(t).where(t.c.id == hit[0]).values(last_seen=now))
                updated += 1
            else:
                conn.execute(insert(t).values(**row, first_seen=now, last_seen=now))
                added += 1
    return added, updated


def refresh_status() -> int:
    """Recruiter records do not expire, so nothing closes."""
    return 0


def to_verify(limit: int) -> list[dict]:
    """One unchecked source page at a time; the check covers every company it named."""
    t = peer_recruits
    with engine.connect() as conn:
        rows = conn.execute(
            select(t.c.url_key, func.min(t.c.id), func.min(t.c.source_url),
                   func.min(t.c.programme_key), func.min(t.c.season))
            .where(t.c.verified == "unverified", t.c.source_kind != "manual")
            .group_by(t.c.url_key).limit(limit)).all()
    return [{"id": i, "url": u, "name": f"{label(p)} class of {s}"}
            for _, i, u, p, s in rows if p in PROGRAMMES]


def record_check(rid: int, result: dict) -> str:
    t, now = peer_recruits, datetime.now()
    with engine.begin() as conn:
        uk = conn.execute(select(t.c.url_key).where(t.c.id == int(rid))).scalar()
        rows = conn.execute(select(t.c.id, t.c.company_key).where(
            t.c.url_key == uk, t.c.verified == "unverified")).all()
        if not result.get("readable"):
            conn.execute(update(t).where(t.c.url_key == uk, t.c.verified == "unverified")
                         .values(verified="unreadable", checked_at=now))
            return f"the page could not be read, so its {len(rows)} companies stay single-source"
        found = {company_key(n) for n in result.get("names", [])}
        ok = [i for i, k in rows if k in found]
        missing = [i for i, k in rows if k not in found]
        if ok:
            conn.execute(update(t).where(t.c.id.in_(ok))
                         .values(verified="confirmed", checked_at=now))
        if missing:
            conn.execute(update(t).where(t.c.id.in_(missing))
                         .values(verified="not_on_page", checked_at=now))
    return f"{len(ok)} confirmed on the page, {len(missing)} not found there"


# ---------- added by hand ----------

def add_manual(rows: list[dict], added_by: str) -> tuple[int, list[str]]:
    """Rows with programme_key, season, company and source_url, typed in from a report.
    Returns (how many were added, which rows were skipped)."""
    records, bad = [], []
    for i, r in enumerate(rows, start=2):        # row 1 of the CSV is the header
        key = (r.get("programme_key") or "").strip().lower()
        try:
            season = int(str(r.get("season") or "").strip())
        except ValueError:
            season = None
        name = " ".join((r.get("company") or "").split())
        url = (r.get("source_url") or "").strip()
        if key not in PROGRAMMES or season not in SEASONS or not name:
            bad.append(f"row {i}")
            continue
        records.append({
            "programme_key": key, "season": season, "company": name,
            "company_key": company_key(name), "source_url": url or "typed in by hand",
            "url_key": url_key(url) or f"manual:{key}:{season}", "source_kind": "manual",
            "verified": "manual", "added_by": added_by})
    added, _ = upsert(records)
    return added, bad


# ---------- reading ----------

def table() -> pd.DataFrame:
    with engine.connect() as conn:
        return pd.read_sql(select(peer_recruits), conn)


def next_targets(n: int, gap_days: int = 14) -> list[tuple[str, int]]:
    """The next programme-and-class pairs to search: those with nothing found first, newest
    classes first. A pair searched in the last gap_days is skipped, so a report that is not
    online is not searched for on every run."""
    df = table()
    counts = (df.groupby(["programme_key", "season"])["company_key"].nunique().to_dict()
              if not df.empty else {})
    with engine.connect() as conn:
        rows = conn.execute(select(peer_notes.c.programme_key, peer_notes.c.season,
                                   func.max(peer_notes.c.created_at))
                            .group_by(peer_notes.c.programme_key, peer_notes.c.season)).all()
    since = datetime.now() - timedelta(days=gap_days)
    recent = {(k, s) for k, s, at in rows if at and at > since}
    pairs = [(k, s) for k in PROGRAMMES for s in seasons_for(k) if (k, s) not in recent]
    pairs.sort(key=lambda p: (counts.get(p, 0) > 0, -p[1], _ORDER[p[0]]))
    return pairs[:n]


def coverage() -> pd.DataFrame:
    """Companies found per programme and class. 0 is a gap; n/a means no class that year."""
    grid = pd.DataFrame("n/a", index=[label(k) for k in PROGRAMMES], columns=SEASONS,
                        dtype=object)
    for k in PROGRAMMES:
        for s in seasons_for(k):
            grid.loc[label(k), s] = 0
    df = table()
    df["company_key"] = df["company"].map(company_key)
    if not df.empty:
        df = df[df["verified"] != "not_on_page"]
        for (k, s), n in df.groupby(["programme_key", "season"])["company_key"].nunique().items():
            if k in PROGRAMMES and s in SEASONS:
                grid.loc[label(k), s] = int(n)
    return grid


def by_company() -> pd.DataFrame:
    """One row per company, broadest first. Entries a page check could not find are left out."""
    df = table()
    df["company_key"] = df["company"].map(company_key)
    if not df.empty:
        df = df[df["verified"] != "not_on_page"]
    if df.empty:
        return pd.DataFrame()
    rows = []
    for key, g in df.groupby("company_key"):
        progs = sorted({p for p in g["programme_key"] if p in PROGRAMMES}, key=_ORDER.get)
        rows.append({
            "company": g["company"].value_counts().index[0],
            "company_key": key,
            "programmes": len(progs),
            "schools": ", ".join(PROGRAMMES[p][0] for p in progs),
            "seasons": ", ".join(str(s) for s in sorted(set(g["season"]))),
            "latest": int(g["season"].max()),
            "sources": int(g["url_key"].nunique()),
            "confirmed": "yes" if g["verified"].isin(["confirmed", "manual", "in_report"]).any() else "no",
            "at_mdi_now": key in CAMPUS_KEYS,
        })
    return (pd.DataFrame(rows)
            .sort_values(["programmes", "latest", "sources", "company"],
                         ascending=[False, False, False, True])
            .reset_index(drop=True))



# ---------- placement reports, read directly ----------

DOMAINS = {
    "iima-pgpx": "iima.ac.in", "iimb-epgp": "iimb.ac.in", "iimc-mbaex": "iimcal.ac.in",
    "iiml-ipmx": "iiml.ac.in", "iimi-epgp": "iimidr.ac.in", "iimk-pgpbl": "iimk.ac.in",
    "iimm-pgpex": "iimmumbai.ac.in", "xlri-expgdm": "xlri.ac.in",
}
# Report links already found. Added once; reading them costs no credits.
SEEDS = [
    ("iima-pgpx", 2025, "https://placement.report/iim-ahmedabad/pgpx/2025/"),
    ("iimi-epgp", 2025,
     "https://iimidr.ac.in/wp-content/uploads/2025/11/EPGP-Placement-Report-2024-2025.pdf"),
    ("iimi-epgp", 2026,
     "https://iimidr.ac.in/wp-content/uploads/2026/09/EPGP-Placement-Report-2025-2026.pdf"),
    ("iimm-pgpex", 2026, "https://iimmumbai.ac.in/pgpex-2025/placement"),
    ("iimm-pgpex", 2026,
     "https://iimmumbai.ac.in/placement/storage/files/MBA-PGPEx-Batch-1-Placement-Statsc.pdf"),
]

peer_reports = Table(
    "peer_reports", meta,
    Column("id", Integer, primary_key=True),
    Column("programme_key", String(20), nullable=False),
    Column("season", Integer, nullable=False),
    Column("url", String(600), nullable=False),
    Column("url_key", String(300), nullable=False, unique=True),
    Column("kind", String(12), nullable=False),                    # official, other
    Column("status", String(12), nullable=False, default="new"),   # new, read, no_text, failed
    Column("chars", Integer),
    Column("found", Integer),
    Column("note", String(300)),
    Column("added_by", String(120)),
    Column("first_seen", DateTime, nullable=False),
    Column("checked_at", DateTime),
    extend_existing=True,
)
peer_reports.create(engine, checkfirst=True)


def kind_of(key: str, url: str) -> str:
    host, domain = url_key(url).split("/")[0], DOMAINS.get(key, "")
    return "official" if domain and (host == domain or host.endswith("." + domain)) else "other"


def add_link(key: str, season, url: str, added_by: str = "manual") -> bool:
    """Adds a report link. False when it is already there or is not usable."""
    url = (url or "").strip()
    if key not in PROGRAMMES or season not in seasons_for(key) \
            or not url.lower().startswith(("http://", "https://")):
        return False
    uk = url_key(url)
    with engine.begin() as conn:
        if conn.execute(select(peer_reports.c.id).where(peer_reports.c.url_key == uk)).first():
            return False
        conn.execute(insert(peer_reports).values(
            programme_key=key, season=season, url=url[:600], url_key=uk,
            kind=kind_of(key, url), status="new", added_by=added_by[:120],
            first_seen=datetime.now()))
    return True


def add_seeds() -> int:
    return sum(add_link(k, s, u, "seed") for k, s, u in SEEDS)


def unread(limit: int, key: str | None = None, season: int | None = None) -> list[dict]:
    t = peer_reports
    stmt = select(t.c.id, t.c.programme_key, t.c.season, t.c.url, t.c.kind).where(
        t.c.status == "new")
    if key:
        stmt = stmt.where(t.c.programme_key == key, t.c.season == season)
    with engine.connect() as conn:
        rows = conn.execute(stmt.order_by(t.c.season.desc(), t.c.id).limit(limit)).all()
    return [{"id": i, "programme_key": k, "season": s, "url": u, "kind": kind}
            for i, k, s, u, kind in rows]


def mark_report(rid: int, status: str, chars: int | None = None, found: int | None = None,
                note: str | None = None) -> None:
    with engine.begin() as conn:
        conn.execute(update(peer_reports).where(peer_reports.c.id == int(rid)).values(
            status=status, chars=chars, found=found, note=(note or "")[:300] or None,
            checked_at=datetime.now()))


def reports() -> pd.DataFrame:
    with engine.connect() as conn:
        df = pd.read_sql(select(peer_reports), conn)
    if not df.empty:
        df["programme"] = df["programme_key"].map(lambda k: label(k) if k in PROGRAMMES else k)
    return df


def needs_link(n: int, gap_days: int = 14) -> list[tuple[str, int]]:
    """Programme-and-class pairs with no report link yet, newest classes first. A pair searched
    in the last gap_days is skipped."""
    with engine.connect() as conn:
        have = {(k, s) for k, s in conn.execute(
            select(peer_reports.c.programme_key, peer_reports.c.season)).all()}
        rows = conn.execute(select(peer_notes.c.programme_key, peer_notes.c.season,
                                   func.max(peer_notes.c.created_at))
                            .group_by(peer_notes.c.programme_key, peer_notes.c.season)).all()
    since = datetime.now() - timedelta(days=gap_days)
    recent = {(k, s) for k, s, at in rows if at and at > since}
    pairs = [(k, s) for k in PROGRAMMES for s in seasons_for(k)
             if (k, s) not in have and (k, s) not in recent]
    pairs.sort(key=lambda p: (-p[1], _ORDER[p[0]]))
    return pairs[:n]