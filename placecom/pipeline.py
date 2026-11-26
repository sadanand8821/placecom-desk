"""Ownership, contacts and outreach. The placecom half of the system."""
import json
from datetime import date, datetime

import pandas as pd
from sqlalchemy import and_, insert, select, update

from .db import (alumni, companies, contacts, engine, members, outreach,
                 outreach_events, ownership)

STATUSES = ["drafted", "approved", "sent", "replied", "closed"]
OPEN_STATUSES = ["drafted", "approved", "sent"]


# ---------- members ----------

def add_member(name: str, email: str | None = None, role: str = "member") -> int:
    with engine.begin() as conn:
        row = conn.execute(select(members.c.member_id)
                           .where(members.c.name == name)).first()
        if row:
            return int(row[0])
        return int(conn.execute(insert(members).values(
            name=name.strip(), email=email, role=role,
            active=1, created_at=datetime.now())).inserted_primary_key[0])


def member_list() -> pd.DataFrame:
    with engine.connect() as conn:
        return pd.read_sql(select(members).where(members.c.active == 1), conn)


def set_member_active(member_id: int, active: bool) -> None:
    with engine.begin() as conn:
        conn.execute(update(members).where(members.c.member_id == member_id)
                     .values(active=int(active)))


# ---------- ownership ----------

def assign(company_id: int, member_id: int) -> None:
    with engine.begin() as conn:
        conn.execute(update(ownership).where(and_(
            ownership.c.company_id == company_id,
            ownership.c.active == 1)).values(active=0))
        conn.execute(insert(ownership).values(
            company_id=company_id, member_id=member_id,
            assigned_at=datetime.now(), active=1))


def unassign(company_id: int) -> None:
    with engine.begin() as conn:
        conn.execute(update(ownership).where(and_(
            ownership.c.company_id == company_id,
            ownership.c.active == 1)).values(active=0))


def ownership_map() -> dict[int, str]:
    stmt = (select(ownership.c.company_id, members.c.name)
            .select_from(ownership.join(members))
            .where(ownership.c.active == 1))
    with engine.connect() as conn:
        return {int(cid): name for cid, name in conn.execute(stmt).all()}


# ---------- contacts ----------

def add_contact(company_id: int, full_name: str, title: str = None,
                contact_type: str = "recruiter", profile_url: str = None,
                email: str = None, source: str = "manual",
                notes: str = None) -> int:
    with engine.begin() as conn:
        row = conn.execute(select(contacts.c.contact_id).where(and_(
            contacts.c.company_id == company_id,
            contacts.c.full_name == full_name))).first()
        if row:
            return int(row[0])
        return int(conn.execute(insert(contacts).values(
            company_id=company_id, full_name=full_name.strip(), title=title,
            contact_type=contact_type, profile_url=profile_url, email=email,
            source=source, notes=notes,
            created_at=datetime.now())).inserted_primary_key[0])


def import_alumni_as_contacts() -> int:
    """Copies stored alumni into the contacts table so they can be tracked."""
    with engine.connect() as conn:
        rows = conn.execute(select(
            alumni.c.company_id, alumni.c.full_name, alumni.c.current_title,
            alumni.c.path_type, alumni.c.profile_url)).all()
    added = 0
    for cid, name, title, path, url in rows:
        kind = "recruiter" if path == "hiring_contact" else "alumnus"
        before = contact_list(int(cid))
        add_contact(int(cid), name, title, kind, url, source="crustdata_alumni")
        if len(contact_list(int(cid))) > len(before):
            added += 1
    return added


def contact_list(company_id: int | None = None) -> pd.DataFrame:
    stmt = (select(contacts.c.contact_id, companies.c.name.label("company"),
                   contacts.c.company_id, contacts.c.full_name, contacts.c.title,
                   contacts.c.contact_type, contacts.c.profile_url, contacts.c.email)
            .select_from(contacts.join(companies)))
    if company_id:
        stmt = stmt.where(contacts.c.company_id == company_id)
    with engine.connect() as conn:
        return pd.read_sql(stmt, conn)


# ---------- outreach ----------

def existing_outreach(contact_id: int) -> pd.DataFrame:
    """Anyone already in touch with this contact. The duplicate guard."""
    stmt = (select(outreach.c.outreach_id, outreach.c.status, members.c.name.label("member"),
                   outreach.c.created_at, outreach.c.sent_at)
            .select_from(outreach.join(members))
            .where(and_(outreach.c.contact_id == contact_id,
                        outreach.c.status.in_(OPEN_STATUSES))))
    with engine.connect() as conn:
        return pd.read_sql(stmt, conn)


def log_outreach(company_id: int, member_id: int, contact_id: int = None,
                 channel: str = "linkedin", subject: str = None, body: str = None,
                 student_ids: list[str] = None, status: str = "drafted",
                 next_action: str = None, next_action_date: date = None) -> int:
    now = datetime.now()
    with engine.begin() as conn:
        oid = int(conn.execute(insert(outreach).values(
            company_id=company_id, contact_id=contact_id, member_id=member_id,
            channel=channel, status=status, subject=subject, body=body,
            student_ids=json.dumps(student_ids or []), next_action=next_action,
            next_action_date=next_action_date, created_at=now, updated_at=now,
            sent_at=now if status == "sent" else None)).inserted_primary_key[0])
        conn.execute(insert(outreach_events).values(
            outreach_id=oid, member_id=member_id, status=status,
            note="created", at=now))
    return oid


def update_status(outreach_id: int, status: str, member_id: int,
                  note: str = None, next_action: str = None,
                  next_action_date: date = None) -> None:
    if status not in STATUSES:
        raise ValueError(f"Unknown status {status!r}. Use one of {STATUSES}.")
    now = datetime.now()
    values = {"status": status, "updated_at": now}
    if status == "sent":
        values["sent_at"] = now
    if next_action is not None:
        values["next_action"] = next_action
    if next_action_date is not None:
        values["next_action_date"] = next_action_date
    with engine.begin() as conn:
        conn.execute(update(outreach)
                     .where(outreach.c.outreach_id == outreach_id).values(**values))
        conn.execute(insert(outreach_events).values(
            outreach_id=outreach_id, member_id=member_id, status=status,
            note=note, at=now))


def outreach_list(status: list[str] | None = None) -> pd.DataFrame:
    stmt = (select(
        outreach.c.outreach_id, companies.c.name.label("company"),
        outreach.c.company_id, contacts.c.full_name.label("contact"),
        contacts.c.title.label("contact_title"), members.c.name.label("owner"),
        outreach.c.channel, outreach.c.status, outreach.c.student_ids,
        outreach.c.next_action, outreach.c.next_action_date,
        outreach.c.created_at, outreach.c.sent_at, outreach.c.subject, outreach.c.body)
        .select_from(outreach.join(companies)
                     .join(members, outreach.c.member_id == members.c.member_id)
                     .outerjoin(contacts, outreach.c.contact_id == contacts.c.contact_id)))
    if status:
        stmt = stmt.where(outreach.c.status.in_(status))
    with engine.connect() as conn:
        df = pd.read_sql(stmt, conn)
    if not df.empty:
        df["students"] = df["student_ids"].apply(
            lambda s: ", ".join(json.loads(s or "[]")))
    return df


def due_follow_ups(on: date | None = None) -> pd.DataFrame:
    df = outreach_list(OPEN_STATUSES)
    if df.empty or "next_action_date" not in df:
        return df
    on = on or date.today()
    due = pd.to_datetime(df["next_action_date"], errors="coerce").dt.date
    return df[due.notna() & (due <= on)].reset_index(drop=True)


def history(outreach_id: int) -> pd.DataFrame:
    stmt = (select(outreach_events.c.at, outreach_events.c.status,
                   outreach_events.c.note, members.c.name.label("member"))
            .select_from(outreach_events.outerjoin(members))
            .where(outreach_events.c.outreach_id == outreach_id)
            .order_by(outreach_events.c.at))
    with engine.connect() as conn:
        return pd.read_sql(stmt, conn)

def update_contact(contact_id: int, **fields) -> None:
    """Edits a contact's title, type, profile link, email or notes."""
    allowed = {k: v for k, v in fields.items()
               if k in ("title", "contact_type", "profile_url", "email", "notes")}
    if allowed:
        with engine.begin() as conn:
            conn.execute(update(contacts).where(contacts.c.contact_id == contact_id)
                         .values(**allowed))
