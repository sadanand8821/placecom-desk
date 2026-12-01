"""Case competitions found by the scout, with the evidence behind each PPO claim."""
import re
from datetime import date, datetime
from difflib import SequenceMatcher
from urllib.parse import urlsplit

import pandas as pd
from sqlalchemy import Column, Date, DateTime, Integer, String, Table, Text, insert, select, update

from .db import engine, meta

PPO_WORDS = re.compile(r"\bpre[- ]?placement\b|\bppos?\b|\bppis?\b|placement (offer|interview)", re.I)
POSITIVE = {"ppo", "ppi", "ppo_or_ppi"}
NAME_STOP = {"the", "case", "competition", "challenge", "study", "season", "edition",
             "national", "level", "contest"}

case_comps = Table(
    "case_comps", meta,
    Column("id", Integer, primary_key=True),
    Column("url_key", String(300), nullable=False, unique=True),
    Column("name_key", String(200), nullable=False),
    Column("name", String(200), nullable=False),
    Column("organiser", String(200)),
    Column("organiser_type", String(20)),
    Column("url", String(600), nullable=False),
    Column("deadline", Date),
    Column("status", String(12), nullable=False, default="unknown"),
    Column("area", String(20)),
    Column("prize", Text),
    Column("team_size", String(60)),
    Column("eligibility", Text),
    Column("eligibility_level", String(30)),
    Column("ppo_status", String(12), nullable=False, default="unclear"),
    Column("ppo_evidence", Text),
    Column("paid_entry", Integer),
    Column("verified", String(16), nullable=False, default="unverified"),
    Column("checked_at", DateTime),
    Column("source_query", Text),
    Column("first_seen", DateTime, nullable=False),
    Column("last_seen", DateTime, nullable=False),
    extend_existing=True,
)
case_comps.create(engine, checkfirst=True)


def _ensure_columns() -> None:
    from sqlalchemy import inspect, text
    if "paid_entry" not in {c["name"] for c in inspect(engine).get_columns("case_comps")}:
        with engine.begin() as conn:
            conn.execute(text("ALTER TABLE case_comps ADD COLUMN paid_entry INTEGER"))


_ensure_columns()


def public_url(url: str) -> str:
    p = urlsplit((url or "").strip())
    host = p.netloc.lower()
    if host == "api.unstop.com":
        host = "unstop.com"
    path = re.sub(r"/amp/?$", "", p.path).rstrip("/")
    return f"https://{host}{path}" if host else url


def url_key(url: str) -> str:
    p = urlsplit(public_url(url))
    host = p.netloc.lower().removeprefix("www.")
    if host.endswith("unstop.com"):
        m = re.search(r"-(\d{5,})$", p.path)
        if m:
            return f"unstop:{m.group(1)}"
    return f"{host}{p.path}".lower()[:300]


def name_key(name: str) -> str:
    words = re.sub(r"[^a-z0-9 ]", " ", (name or "").lower()).split()
    words = [w for w in words if w not in NAME_STOP and not re.fullmatch(r"(19|20)\d\d", w)]
    return " ".join(words)[:200]


def _norm(text: str) -> str:
    t = (text or "").lower()
    for a, b in (("\u2019", "'"), ("\u2018", "'"), ("\u201c", '"'), ("\u201d", '"'),
                 ("\u2011", "-"), ("\u2013", "-"), ("\u2014", "-")):
        t = t.replace(a, b)
    return re.sub(r"\s+", " ", t).strip()


def quoted_in(evidence: str, notes: str) -> bool:
    """True if the evidence really appears in the notes, allowing small differences."""
    e, n = _norm(evidence), _norm(notes)
    if len(e) < 8:
        return False
    if e in n:
        return True
    m = SequenceMatcher(None, n, e, autojunk=False).find_longest_match(0, len(n), 0, len(e))
    return m.size >= 0.8 * len(e)


def upsert(records: list[dict], query: str | None = None) -> tuple[int, int]:
    now, added, updated = datetime.now(), 0, 0
    with engine.begin() as conn:
        for r in records:
            existing = conn.execute(select(case_comps).where(
                (case_comps.c.url_key == r["url_key"]) | (case_comps.c.name_key == r["name_key"])
            )).mappings().first()
            if existing:
                values = {"last_seen": now}
                if "paid_entry" in r:
                    values["paid_entry"] = r["paid_entry"]
                for k in ("organiser", "organiser_type", "area", "prize", "team_size",
                          "eligibility", "eligibility_level"):
                    if r.get(k) and not existing[k]:
                        values[k] = r[k]
                if r.get("deadline") and r["deadline"] != existing["deadline"]:
                    values["deadline"] = r["deadline"]
                if (r["ppo_status"] in POSITIVE and r.get("ppo_evidence")
                        and existing["ppo_status"] not in POSITIVE):
                    values.update(ppo_status=r["ppo_status"], ppo_evidence=r["ppo_evidence"],
                                  verified=r["verified"])
                conn.execute(update(case_comps).where(case_comps.c.id == existing["id"])
                             .values(**values))
                updated += 1
            else:
                conn.execute(insert(case_comps).values(**r, source_query=query,
                                                       first_seen=now, last_seen=now))
                added += 1
    return added, updated


def refresh_status() -> int:
    """Marks competitions closed once their deadline passes. Returns how many closed."""
    today = date.today()
    with engine.begin() as conn:
        closed = conn.execute(update(case_comps).where(
            case_comps.c.deadline < today, case_comps.c.status != "closed")
            .values(status="closed")).rowcount
        conn.execute(update(case_comps).where(case_comps.c.deadline >= today)
                     .values(status="open"))
    return closed


def to_verify(limit: int) -> list[dict]:
    with engine.connect() as conn:
        return [dict(r) for r in conn.execute(
            select(case_comps.c.id, case_comps.c.name, case_comps.c.url)
            .where(case_comps.c.ppo_status.in_(POSITIVE), case_comps.c.verified.notin_(["checked", "listing"]),
                   case_comps.c.status != "closed")
            .order_by(case_comps.c.first_seen.desc()).limit(limit)).mappings()]


def record_check(comp_id: int, result: dict) -> str:
    values = {"checked_at": datetime.now()}
    if result["found"]:
        values.update(verified="checked", ppo_evidence=result["quote"][:500])
        outcome = "PPO line confirmed on the page"
    elif result["none"]:
        values.update(verified="checked", ppo_status="unclear", ppo_evidence=None)
        outcome = "the page has no PPO line, so it's now 'not stated'"
    else:
        outcome = "the page couldn't be read; left as it was"
    if result.get("deadline"):
        values["deadline"] = result["deadline"]
    with engine.begin() as conn:
        conn.execute(update(case_comps).where(case_comps.c.id == comp_id).values(**values))
    return outcome


def listing() -> pd.DataFrame:
    with engine.connect() as conn:
        return pd.read_sql(select(case_comps), conn)


# ---------- saved search results, so a paid search is never lost ----------

casecomp_notes = Table(
    "casecomp_notes", meta,
    Column("id", Integer, primary_key=True),
    Column("query", Text),
    Column("notes", Text, nullable=False),
    Column("extracted", Integer, nullable=False, default=0),
    Column("created_at", DateTime, nullable=False),
    extend_existing=True,
)
casecomp_notes.create(engine, checkfirst=True)


def save_notes(query: str, notes: str) -> int:
    with engine.begin() as conn:
        return conn.execute(insert(casecomp_notes).values(
            query=query, notes=notes, extracted=0, created_at=datetime.now())).inserted_primary_key[0]


def pending_notes(limit: int = 4) -> list[dict]:
    with engine.connect() as conn:
        return [dict(r) for r in conn.execute(
            select(casecomp_notes).where(casecomp_notes.c.extracted == 0)
            .order_by(casecomp_notes.c.id).limit(limit)).mappings()]


def mark_extracted(ids: list[int]) -> None:
    if ids:
        with engine.begin() as conn:
            conn.execute(update(casecomp_notes).where(casecomp_notes.c.id.in_(ids))
                         .values(extracted=1))
