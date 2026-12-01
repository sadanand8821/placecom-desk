"""Off-campus programmes open to MBA students, shared by the whole cohort.
Eligibility and dates are kept only with evidence; windows are remembered year by year."""
import re
from collections import Counter
from datetime import date, datetime

import pandas as pd
from sqlalchemy import (Column, Date, DateTime, Integer, String, Table, Text, UniqueConstraint,
                        insert, select, update)

from .casecomps import public_url, quoted_in, url_key  # noqa: F401  (shared helpers)
from .db import engine, meta

programmes = Table(
    "programmes", meta,
    Column("id", Integer, primary_key=True),
    Column("url_key", String(300), nullable=False, unique=True),
    Column("name_key", String(200), nullable=False),
    Column("company", String(200)),
    Column("name", String(200), nullable=False),
    Column("programme_type", String(20)),
    Column("url", String(600), nullable=False),
    Column("eligibility", Text),
    Column("eligibility_evidence", Text),
    Column("experience_min", Integer),
    Column("experience_max", Integer),
    Column("graduation_years", String(120)),
    Column("tracks", Text),
    Column("locations", Text),
    Column("window_open", Date),
    Column("window_close", Date),
    Column("window_evidence", Text),
    Column("status", String(12), nullable=False, default="unknown"),
    Column("verified", String(16), nullable=False, default="unverified"),
    Column("checked_at", DateTime),
    Column("source_query", Text),
    Column("added_by", String(120)),
    Column("first_seen", DateTime, nullable=False),
    Column("last_seen", DateTime, nullable=False),
    extend_existing=True,
)
programme_windows = Table(
    "programme_windows", meta,
    Column("id", Integer, primary_key=True),
    Column("programme_id", Integer, nullable=False),
    Column("year", Integer, nullable=False),
    Column("opened", Date),
    Column("closed", Date),
    UniqueConstraint("programme_id", "year"),
    extend_existing=True,
)
programme_notes = Table(
    "programme_notes", meta,
    Column("id", Integer, primary_key=True),
    Column("query", Text),
    Column("notes", Text, nullable=False),
    Column("extracted", Integer, nullable=False, default=0),
    Column("created_at", DateTime, nullable=False),
    extend_existing=True,
)
for _t in (programmes, programme_windows, programme_notes):
    _t.create(engine, checkfirst=True)

NAME_STOP = {"the", "programme", "program", "india"}


def name_key(company: str | None, name: str) -> str:
    words = re.sub(r"[^a-z0-9 ]", " ", f"{company or ''} {name or ''}".lower()).split()
    words = [w for w in words if w not in NAME_STOP and not re.fullmatch(r"(19|20)\d\d", w)]
    return " ".join(words)[:200]


def status_for(opened, closed, today: date | None = None) -> str:
    today = today or date.today()
    if closed and closed < today:
        return "closed"
    if opened and opened > today:
        return "upcoming"
    if (opened and opened <= today) or (closed and closed >= today):
        return "open"
    return "unknown"


def _record_window(conn, pid: int, opened, closed) -> None:
    if not (opened or closed):
        return
    year = (opened or closed).year
    row = conn.execute(select(programme_windows.c.id).where(
        programme_windows.c.programme_id == pid, programme_windows.c.year == year)).first()
    values = {k: v for k, v in (("opened", opened), ("closed", closed)) if v}
    if row:
        conn.execute(update(programme_windows).where(programme_windows.c.id == row[0])
                     .values(**values))
    else:
        conn.execute(insert(programme_windows).values(programme_id=pid, year=year, **values))


# ---------- the store interface the scout pipeline uses ----------

def save_notes(query: str, notes: str) -> int:
    with engine.begin() as conn:
        return conn.execute(insert(programme_notes).values(
            query=query, notes=notes, extracted=0, created_at=datetime.now())).inserted_primary_key[0]


def pending_notes(limit: int = 4) -> list[dict]:
    with engine.connect() as conn:
        return [dict(r) for r in conn.execute(
            select(programme_notes).where(programme_notes.c.extracted == 0)
            .order_by(programme_notes.c.id).limit(limit)).mappings()]


def mark_extracted(ids: list[int]) -> None:
    if ids:
        with engine.begin() as conn:
            conn.execute(update(programme_notes).where(programme_notes.c.id.in_(ids))
                         .values(extracted=1))


def upsert(records: list[dict], query: str | None = None) -> tuple[int, int]:
    now, added, updated = datetime.now(), 0, 0
    with engine.begin() as conn:
        for r in records:
            existing = conn.execute(select(programmes).where(
                (programmes.c.url_key == r["url_key"]) | (programmes.c.name_key == r["name_key"])
            )).mappings().first()
            if existing:
                values = {"last_seen": now}
                for k in ("company", "programme_type", "eligibility", "graduation_years",
                          "tracks", "locations"):
                    if r.get(k) and not existing[k]:
                        values[k] = r[k]
                if r.get("eligibility_evidence"):   # evidenced eligibility always wins
                    values.update({k: r.get(k) for k in ("eligibility", "eligibility_evidence",
                                                          "experience_min", "experience_max")})
                if r.get("window_evidence"):
                    values.update({k: r.get(k) for k in ("window_open", "window_close",
                                                          "window_evidence")})
                    values["status"] = status_for(r.get("window_open"), r.get("window_close"))
                conn.execute(update(programmes).where(programmes.c.id == existing["id"])
                             .values(**values))
                pid = existing["id"]
                updated += 1
            else:
                pid = conn.execute(insert(programmes).values(
                    **r, source_query=query, first_seen=now, last_seen=now)).inserted_primary_key[0]
                added += 1
            _record_window(conn, pid, r.get("window_open"), r.get("window_close"))
    return added, updated


def refresh_status() -> int:
    """Recomputes open, upcoming and closed. Returns how many newly closed."""
    newly_closed = 0
    with engine.begin() as conn:
        for pid, opened, closed, status in conn.execute(select(
                programmes.c.id, programmes.c.window_open, programmes.c.window_close,
                programmes.c.status)).all():
            new = status_for(opened, closed)
            if new != status:
                newly_closed += new == "closed"
                conn.execute(update(programmes).where(programmes.c.id == pid).values(status=new))
    return newly_closed


def to_verify(limit: int) -> list[dict]:
    with engine.connect() as conn:
        return [dict(r) for r in conn.execute(
            select(programmes.c.id, programmes.c.name, programmes.c.url)
            .where(programmes.c.verified.notin_(["checked", "manual", "listing", "rejected"]),
                   programmes.c.status != "closed")
            .order_by(programmes.c.first_seen.desc()).limit(limit)).mappings()]


def record_check(pid: int, result: dict) -> str:
    if not result["readable"]:
        return "the page couldn't be read; left as it was"
    values, bits = {"checked_at": datetime.now(), "verified": "checked"}, []
    if result["eligibility"]:
        values["eligibility_evidence"] = result["eligibility"][:500]
        bits.append("eligibility confirmed")
    else:
        bits.append("no eligibility line on the page")
    if result["opens"]:
        values["window_open"] = result["opens"]
    if result["closes"]:
        values["window_close"] = result["closes"]
    if result["opens"] or result["closes"]:
        bits.append("dates updated")
    with engine.begin() as conn:
        conn.execute(update(programmes).where(programmes.c.id == pid).values(**values))
        _record_window(conn, pid, result["opens"], result["closes"])
    refresh_status()
    return ", ".join(bits)


# ---------- for the page ----------

def add_manual(company, name, programme_type, url, added_by, eligibility=None,
               experience_min=None, experience_max=None, window_open=None, window_close=None,
               tracks=None) -> tuple[int, int]:
    record = {
        "url_key": url_key(url), "name_key": name_key(company, name), "company": company,
        "name": name, "programme_type": programme_type, "url": public_url(url),
        "eligibility": eligibility or None,
        "eligibility_evidence": eligibility or None,   # placecom-entered, from the source link
        "experience_min": experience_min, "experience_max": experience_max,
        "graduation_years": None, "tracks": tracks or None, "locations": None,
        "window_open": window_open, "window_close": window_close,
        "window_evidence": "Entered by the placecom from the source link." if (window_open or window_close) else None,
        "status": status_for(window_open, window_close), "verified": "manual", "added_by": added_by,
    }
    return upsert([record], "manual")


def listing() -> pd.DataFrame:
    with engine.connect() as conn:
        df = pd.read_sql(select(programmes), conn)
        df = df[df["verified"] != "rejected"]
        win = pd.read_sql(select(programme_windows), conn)
    usual, years = {}, {}
    for pid, group in win.groupby("programme_id"):
        months = [d.month for d in group["opened"].dropna()]
        if months:
            usual[pid] = Counter(months).most_common(1)[0][0]
            years[pid] = sorted(group["year"].unique().tolist())
    if not df.empty:
        df["usual_month"] = df["id"].map(usual)
        df["window_years"] = df["id"].map(lambda p: years.get(p, []))
    return df
