"""The programme's own alumni lists, one row per person, as the institute recorded them at
the time: name, batch, the organisation they came from, and the email and phone they gave.
This is separate from the alumni table, which holds people Crustdata found at a tracked
company and is rewritten on every refresh. Nothing here calls an outside service."""
import re
from datetime import datetime

import pandas as pd
from sqlalchemy import (Column, DateTime, Integer, String, Table, UniqueConstraint, inspect,
                        insert, select)

from .db import engine, meta

alumni_roster = Table(
    "alumni_roster", meta,
    Column("roster_id", Integer, primary_key=True),
    Column("programme", String(40), nullable=False),
    Column("batch", Integer, nullable=False),
    Column("batch_years", String(20)),
    Column("roll_no", String(40)),
    Column("full_name", String(200), nullable=False),
    Column("designation_then", String(300)),
    Column("organisation_then", String(300)),
    Column("email", String(200)),
    Column("email_class", String(20), nullable=False),
    Column("email_other", String(400)),
    Column("mobile", String(20)),
    Column("phone_other", String(200)),
    # Filled in later, once we know where the person is now.
    Column("status", String(20), nullable=False, default="new"),
    Column("current_company", String(200)),
    Column("current_title", String(300)),
    Column("profile_url", String(400)),
    Column("work_email", String(200)),
    Column("contact_id", Integer),
    Column("source_file", String(200)),
    Column("source_sheet", String(120)),
    Column("source_row", Integer),
    Column("imported_at", DateTime, nullable=False),
    Column("updated_at", DateTime, nullable=False),
    UniqueConstraint("programme", "batch", "full_name"),
    extend_existing=True,
)

# Mailboxes people keep across jobs.
PERSONAL = {
    "gmail.com", "googlemail.com", "yahoo.com", "yahoo.co.in", "yahoo.in", "yahoo.co.uk",
    "ymail.com", "rocketmail.com", "hotmail.com", "outlook.com", "live.com", "live.in",
    "msn.com", "rediffmail.com", "rediff.com", "aol.com", "icloud.com", "me.com",
    "protonmail.com", "zoho.com", "mail.com",
}
# Old internet-provider and portal mailboxes that have probably stopped working.
LEGACY = ("vsnl.com", "vsnl.net", "vsnl.net.in", "vsnl.in", "sancharnet.in", "satyam.net.in",
          "eth.net", "dataone.in", "touchtelindia.net", "indiatimes.com", "sify.com")
_RANK = {"personal": 0, "work": 1, "institute": 2, "legacy": 3}
_EMAIL = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9\-]+(?:\.[A-Za-z0-9\-]+)+")
_BLANKS = {"", "-", "--", "na", "n a", "nil", "none", "no"}


def ensure_table() -> None:
    """Created on first write, not on import, so the import script can show its plan and be
    cancelled without touching the database."""
    alumni_roster.create(engine, checkfirst=True)


def _exists() -> bool:
    return inspect(engine).has_table("alumni_roster")


# ---------- reading cells ----------

def read_sheet_name(name: str) -> tuple[str, int, str | None]:
    """'NMP 21 (08-09)' -> ('NMP', 21, '2008-09'). Batch 0 means it could not be read."""
    m = re.match(r"\s*([A-Za-z][A-Za-z .&\-]*?)[\s\-_]*(\d{1,3})\b"
                 r"(?:\D*?(\d{2,4})\s*[-–/]\s*(\d{2,4}))?", name)
    if not m:
        return name.strip()[:40], 0, None
    programme, batch, y1, y2 = m.groups()
    years = None
    if y1:
        if len(y1) == 2:
            y1 = ("19" if int(y1) > 50 else "20") + y1
        years = f"{y1}-{y2[-2:]}"
    return programme.strip().upper(), int(batch), years


def emails_in(text: str) -> list[str]:
    """Every address in a cell, lower-cased, in the order written. A cell with a stray space
    inside one address ("name @gmail.com") is read with the spaces taken out."""
    text = text or ""
    found = _EMAIL.findall(text)
    if not found and "@" in text:
        found = _EMAIL.findall(re.sub(r"\s+", "", text))
    out = []
    for e in found:
        e = e.lower().strip(".")
        if e not in out:
            out.append(e)
    return out


def email_class(email: str | None) -> str:
    if not email:
        return "missing"
    domain = email.rsplit("@", 1)[1]
    if domain in PERSONAL:
        return "personal"
    if domain == "mdi.ac.in" or domain.endswith(".mdi.ac.in"):
        return "institute"
    if any(domain == d or domain.endswith("." + d) for d in LEGACY):
        return "legacy"
    return "work"


def read_emails(text: str) -> tuple[str | None, str, str | None]:
    """(main address, its class, any others). Personal addresses come first, because they
    outlive jobs. A cell with text but no readable address is 'malformed'."""
    found = emails_in(text)
    if not found:
        blank = re.sub(r"[^a-z0-9]+", " ", (text or "").lower()).strip() in _BLANKS
        return None, "missing" if blank else "malformed", None
    ordered = sorted(found, key=lambda e: _RANK[email_class(e)])
    return ordered[0], email_class(ordered[0]), ", ".join(ordered[1:]) or None


def phones_in(text: str) -> tuple[list[str], list[str]]:
    """(Indian mobile numbers as ten digits, everything else as written)."""
    mobiles, other = [], []
    for piece in re.split(r"[,;/\n]|\bor\b", text or ""):
        piece = re.sub(r"\.0$", "", piece.strip())
        digits = re.sub(r"\D", "", piece)
        if not digits:
            continue
        if len(digits) == 12 and digits.startswith("91"):
            digits = digits[2:]
        elif len(digits) == 11 and digits.startswith("0"):
            digits = digits[1:]
        if len(digits) == 10 and digits[0] in "6789":
            mobiles.append(digits)
        else:
            other.append(piece)
    return mobiles, other


# ---------- database ----------

def key(programme: str, batch: int, full_name: str) -> tuple:
    """What makes two rows the same person: programme, batch and name, ignoring case."""
    return programme.strip().upper(), int(batch), " ".join(full_name.lower().split())


def existing_keys() -> set[tuple]:
    if not _exists():
        return set()
    with engine.connect() as conn:
        rows = conn.execute(select(alumni_roster.c.programme, alumni_roster.c.batch,
                                   alumni_roster.c.full_name)).all()
    return {key(p, b, n) for p, b, n in rows}


def add_many(records: list[dict]) -> int:
    if not records:
        return 0
    ensure_table()
    now = datetime.now()
    limits = {c.name: c.type.length for c in alumni_roster.c
              if isinstance(c.type, String) and c.type.length}
    rows = []
    for r in records:
        row = {c.name: r.get(c.name) for c in alumni_roster.c if not c.primary_key}
        row.update(status=r.get("status") or "new", imported_at=now, updated_at=now)
        for name, n in limits.items():   # Postgres rejects over-long text; SQLite does not
            if isinstance(row.get(name), str):
                row[name] = row[name][:n]
        rows.append(row)
    with engine.begin() as conn:
        conn.execute(insert(alumni_roster), rows)
    return len(rows)


def summary() -> pd.DataFrame:
    """People per batch, split by the kind of email address held for them."""
    if not _exists():
        return pd.DataFrame()
    with engine.connect() as conn:
        df = pd.read_sql(select(alumni_roster.c.programme, alumni_roster.c.batch,
                                alumni_roster.c.email_class), conn)
    if df.empty:
        return df
    out = df.groupby(["programme", "batch", "email_class"]).size().unstack(fill_value=0)
    out["total"] = out.sum(axis=1)
    return out.reset_index()













