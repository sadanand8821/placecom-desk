"""Who is signed in, and what they may see. Placecom members are matched by the email in the
members table; students by the student_emails table, which is pre-filled from the MDI address
pattern and corrected by the committee where the pattern guesses wrong."""
import re
from collections import Counter
from datetime import datetime

import pandas as pd
from sqlalchemy import Column, DateTime, String, Table, func, insert, select, update

from . import students as student_store
from .db import engine, members, meta

DOMAIN = "mdi.ac.in"
PREFIX = "pgbm26"
TITLES = {"dr", "mr", "mrs", "ms", "prof"}

student_emails = Table(
    "student_emails", meta,
    Column("student_id", String(30), primary_key=True),
    Column("email", String(200), nullable=False, unique=True),
    Column("source", String(20), nullable=False),        # pattern or manual
    Column("updated_at", DateTime, nullable=False),
    extend_existing=True,
)
student_emails.create(engine, checkfirst=True)


def _words(full_name: str) -> list[str]:
    cleaned = re.sub(r"[^A-Za-z ]", " ", (full_name or "").replace(".", " "))
    return [w for w in cleaned.split() if w.lower() not in TITLES]


def guess(full_name: str) -> tuple[str | None, list[str]]:
    """The likely MDI address, and the reasons to doubt it."""
    words = _words(full_name)
    if not words:
        return None, ["no usable name"]
    doubts = []
    if len(words) > 2:
        doubts.append("has a middle name or initial")
    if len(words) == 1:
        doubts.append("no surname")
    if any(w.lower().strip(".") in TITLES for w in (full_name or "").split()):
        doubts.append("has a title")
    first = words[0].lower()
    last = words[-1].lower() if len(words) > 1 else ""
    email = f"{PREFIX}{first}_{last[0]}@{DOMAIN}" if last else f"{PREFIX}{first}@{DOMAIN}"
    return email, doubts


def seed() -> list[dict]:
    """Saves a pattern guess for every student without an address. Returns what happened,
    including the guesses that need checking and any that clash with another student."""
    roster = student_store.listing()
    with engine.connect() as conn:
        have = {r[0] for r in conn.execute(select(student_emails.c.student_id)).all()}
        taken = {r[0] for r in conn.execute(select(student_emails.c.email)).all()}
    guesses = {str(r.student_id): (r.full_name, *guess(r.full_name))
               for r in roster.itertuples() if str(r.student_id) not in have}
    counts = Counter(e for _, e, _ in guesses.values() if e)
    report, now = [], datetime.now()
    with engine.begin() as conn:
        for sid, (name, email, doubts) in guesses.items():
            if not email or counts[email] > 1 or email in taken:
                report.append({"student_id": sid, "name": name, "email": email,
                               "saved": False,
                               "doubts": doubts + (["same address as another student"]
                                                   if email else [])})
                continue
            conn.execute(insert(student_emails).values(
                student_id=sid, email=email, source="pattern", updated_at=now))
            taken.add(email)
            report.append({"student_id": sid, "name": name, "email": email, "saved": True,
                           "doubts": doubts})
    return report


def set_email(student_id: str, email: str) -> None:
    """Records a student's real address, replacing any guess."""
    email = email.strip().lower()
    if not email.endswith("@" + DOMAIN):
        raise ValueError(f"{email} is not an @{DOMAIN} address.")
    now = datetime.now()
    with engine.begin() as conn:
        if conn.execute(select(student_emails.c.student_id)
                        .where(student_emails.c.student_id == student_id)).first():
            conn.execute(update(student_emails)
                         .where(student_emails.c.student_id == student_id)
                         .values(email=email, source="manual", updated_at=now))
        else:
            conn.execute(insert(student_emails).values(
                student_id=student_id, email=email, source="manual", updated_at=now))


def listing() -> pd.DataFrame:
    with engine.connect() as conn:
        df = pd.read_sql(select(student_emails), conn)
    roster = student_store.listing()
    names = dict(zip(roster["student_id"].astype(str), roster["full_name"])) \
        if not roster.empty else {}
    if not df.empty:
        df["name"] = df["student_id"].map(names)
    return df


def who(email: str) -> dict | None:
    """{'role': 'placecom', 'name'} or {'role': 'student', 'student_id', 'name'}, or None."""
    e = (email or "").strip().lower()
    if not e:
        return None
    with engine.connect() as conn:
        m = conn.execute(select(members.c.name).where(
            func.lower(members.c.email) == e, members.c.active == 1)).first()
        if m:
            return {"role": "placecom", "name": m[0]}
        s = conn.execute(select(student_emails.c.student_id).where(
            func.lower(student_emails.c.email) == e)).first()
    if not s:
        return None
    try:
        name = student_store.get(s[0])["profile"].get("full_name") or s[0]
    except KeyError:
        return None
    return {"role": "student", "student_id": s[0], "name": name}