"""Who on the alumni roster has been emailed, in which batch, and what came back. The app
does not send anything: a member approves a batch, sends it from the placement mailbox with
Gmail's mail merge, then records what happened. Nothing here calls an outside service."""
import re
from datetime import datetime

import pandas as pd
from sqlalchemy import (Column, DateTime, Integer, String, Table, Text, UniqueConstraint,
                        delete, insert, select, update)

from . import alumni_roster as roster
from .db import engine, meta

alumni_sends = Table(
    "alumni_sends", meta,
    Column("send_id", Integer, primary_key=True),
    Column("wave", String(40), nullable=False),
    Column("subject", String(300)),
    Column("body", Text),
    Column("size", Integer, nullable=False),
    Column("approved_by", String(120), nullable=False),
    Column("approved_at", DateTime, nullable=False),
    Column("sent_by", String(120)),
    Column("sent_at", DateTime),
    extend_existing=True,
)
alumni_messages = Table(
    "alumni_messages", meta,
    Column("id", Integer, primary_key=True),
    Column("send_id", Integer, nullable=False),
    Column("roster_id", Integer, nullable=False),
    Column("wave", String(40), nullable=False),
    Column("email", String(200), nullable=False),
    Column("status", String(20), nullable=False),   # approved, sent, bounced, replied
    Column("updated_at", DateTime, nullable=False),
    UniqueConstraint("roster_id", "wave"),
    extend_existing=True,
)
alumni_replies = Table(
    "alumni_replies", meta,
    Column("id", Integer, primary_key=True),
    Column("roster_id", Integer, nullable=False, unique=True),
    Column("via", String(20), nullable=False),      # form, email
    Column("can_help", String(40)),
    Column("comment", Text),
    Column("received_at", DateTime, nullable=False),
    extend_existing=True,
)
roster.ensure_table()
for _table in (alumni_sends, alumni_messages, alumni_replies):
    _table.create(engine, checkfirst=True)

WAVE = "wave1"
STATES = ["Not emailed", "Waiting to send", "Sent", "Bounced", "Replied", "Opted out",
          "No email"]
# Approval is blocked while either of these is still in the email.
MARKS = ("PASTE-FORM-LINK-HERE", "[Your name]")
SUBJECT = "A short request from MDI Gurgaon's executive placement committee"
BODY = """Dear [first name],

I'm writing from the placement committee of the current executive batch (Batch 39) at MDI Gurgaon. You were part of this programme before us, and we are trying to rebuild the link between its alumni and the batches that follow.

Two small things would help us a great deal:

1. Tell us where you are now. It takes about a minute: PASTE-FORM-LINK-HERE
2. If your organisation hires experienced managers, tell us in the same form whether you would be open to a short conversation about it.

We will use what you share only for placement and alumni work, and we will not pass it on. If you would rather not hear from us, use the unsubscribe link below or reply saying so.

With thanks,
[Your name]
Executive Placement Committee, Batch 39
Management Development Institute Gurgaon
executiveplacements@mdi.ac.in"""

_TITLES = {"mr", "mrs", "ms", "miss", "dr", "prof", "shri", "smt", "sh", "col", "lt", "maj",
           "capt", "cdr", "cmde", "wg", "gp", "sqn", "ldr", "brig", "gen", "retd"}


# ---------- reading ----------

def people() -> pd.DataFrame:
    """One row per person on the roster, with where they stand. No phone numbers."""
    r = roster.alumni_roster
    with engine.connect() as conn:
        df = pd.read_sql(select(
            r.c.roster_id, r.c.programme, r.c.batch, r.c.full_name, r.c.organisation_then,
            r.c.email, r.c.email_class, r.c.status, r.c.current_company,
            r.c.current_title), conn)
        msgs = pd.read_sql(select(alumni_messages).order_by(alumni_messages.c.id), conn)
        reps = pd.read_sql(select(alumni_replies.c.roster_id, alumni_replies.c.can_help), conn)
    if df.empty:
        return df
    last = msgs.drop_duplicates("roster_id", keep="last")
    df["msg"] = df["roster_id"].map(dict(zip(last["roster_id"], last["status"])))
    df["send_id"] = df["roster_id"].map(dict(zip(last["roster_id"], last["send_id"])))
    df["can_help"] = df["roster_id"].map(dict(zip(reps["roster_id"], reps["can_help"])))
    replied = set(reps["roster_id"])

    def state(p) -> str:
        if p.status == "opted_out":
            return "Opted out"
        if p.roster_id in replied or p.msg == "replied":
            return "Replied"
        if p.msg == "bounced":
            return "Bounced"
        if p.msg == "sent":
            return "Sent"
        if p.msg == "approved":
            return "Waiting to send"
        if not isinstance(p.email, str) or not p.email:
            return "No email"
        return "Not emailed"

    df["state"] = [state(p) for p in df.itertuples()]
    return df


def eligible(df: pd.DataFrame, classes: list[str], size: int) -> pd.DataFrame:
    """The next people to email: most recent batches first."""
    pool = df[(df["state"] == "Not emailed") & df["email_class"].isin(classes)]
    return pool.sort_values(["batch", "full_name"], ascending=[False, True]).head(size)


def sends(limit: int = 15) -> pd.DataFrame:
    with engine.connect() as conn:
        return pd.read_sql(select(alumni_sends).order_by(alumni_sends.c.send_id.desc())
                           .limit(limit), conn)


def split_name(full: str) -> tuple[str, str]:
    """('Ajay', 'Kumar Kotha'). Titles and ranks are dropped. A name that starts with
    initials is kept whole as the first name, so a greeting never reads 'Dear S'."""
    parts = [p for p in re.sub(r"[.,()]", " ", full or "").split()
             if p.lower() not in _TITLES]
    if not parts:
        return (full or "").strip(), ""
    if len(parts[0]) < 3:
        return " ".join(parts), ""
    first = parts[0].capitalize() if parts[0].isupper() else parts[0]
    return first, " ".join(parts[1:])


def sheet(send_id: int) -> pd.DataFrame:
    """The mail-merge sheet for one batch: Email, Firstname, Lastname, Batch."""
    r, m = roster.alumni_roster, alumni_messages
    with engine.connect() as conn:
        rows = conn.execute(
            select(m.c.email, r.c.full_name, r.c.programme, r.c.batch)
            .select_from(m.join(r, m.c.roster_id == r.c.roster_id))
            .where(m.c.send_id == int(send_id))
            .order_by(r.c.batch.desc(), r.c.full_name)).all()
    out = []
    for email, name, programme, batch in rows:
        first, last = split_name(name)
        out.append({"Email": email, "Firstname": first, "Lastname": last,
                    "Batch": f"{programme} {batch}"})
    return pd.DataFrame(out, columns=["Email", "Firstname", "Lastname", "Batch"])


# ---------- sending ----------

def approve(roster_ids: list[int], subject: str, body: str, by: str,
            wave: str = WAVE) -> int:
    """Records a vetted batch and returns how many people it holds. Anyone already in this
    wave is left out, so two members approving at once cannot email a person twice."""
    r, m = roster.alumni_roster, alumni_messages
    ids, now = [int(i) for i in roster_ids], datetime.now()
    with engine.begin() as conn:
        taken = {x for (x,) in conn.execute(
            select(m.c.roster_id).where(m.c.wave == wave, m.c.roster_id.in_(ids))).all()}
        free = [i for i in ids if i not in taken]
        rows = conn.execute(select(r.c.roster_id, r.c.email).where(
            r.c.roster_id.in_(free), r.c.email.isnot(None))).all() if free else []
        if not rows:
            return 0
        send_id = conn.execute(insert(alumni_sends).values(
            wave=wave, subject=subject[:300], body=body, size=len(rows), approved_by=by,
            approved_at=now)).inserted_primary_key[0]
        conn.execute(insert(m), [
            {"send_id": send_id, "roster_id": rid, "wave": wave, "email": email,
             "status": "approved", "updated_at": now} for rid, email in rows])
    return len(rows)


def mark_sent(send_id: int, by: str) -> None:
    s, m, now = alumni_sends, alumni_messages, datetime.now()
    with engine.begin() as conn:
        conn.execute(update(s).where(s.c.send_id == int(send_id))
                     .values(sent_at=now, sent_by=by))
        conn.execute(update(m).where(m.c.send_id == int(send_id), m.c.status == "approved")
                     .values(status="sent", updated_at=now))


def cancel(send_id: int) -> bool:
    """Releases a batch that was approved but never sent."""
    s, m = alumni_sends, alumni_messages
    with engine.begin() as conn:
        sent = conn.execute(select(s.c.sent_at).where(s.c.send_id == int(send_id))).scalar()
        if sent is not None:
            return False
        conn.execute(delete(m).where(m.c.send_id == int(send_id)))
        conn.execute(delete(s).where(s.c.send_id == int(send_id)))
    return True


# ---------- what came back ----------

def record_bounces(text: str) -> tuple[int, int]:
    """Marks every pasted address we emailed as bounced. Returns (how many were marked, how
    many addresses in the text were not ones we emailed). Pasting whole bounce emails works:
    the mailbox's own address just counts among the second number."""
    m, now = alumni_messages, datetime.now()
    marked = other = 0
    with engine.begin() as conn:
        for email in roster.emails_in(text):
            hit = conn.execute(update(m).where(
                m.c.email == email, m.c.status.in_(["sent", "approved"]))
                .values(status="bounced", updated_at=now))
            if hit.rowcount:
                marked += hit.rowcount
            else:
                other += 1
    return marked, other


def bounce_person(roster_id: int) -> None:
    m = alumni_messages
    with engine.begin() as conn:
        conn.execute(update(m).where(
            m.c.roster_id == int(roster_id), m.c.status.in_(["sent", "approved"]))
            .values(status="bounced", updated_at=datetime.now()))


def opt_out(roster_id: int) -> None:
    r = roster.alumni_roster
    with engine.begin() as conn:
        conn.execute(update(r).where(r.c.roster_id == int(roster_id))
                     .values(status="opted_out", updated_at=datetime.now()))


def record_reply(roster_id: int, via: str, can_help: str | None = None,
                 comment: str | None = None, company: str | None = None,
                 title: str | None = None, profile_url: str | None = None) -> None:
    """Saves a reply, and what the person told us about where they are now."""
    r, m, rep = roster.alumni_roster, alumni_messages, alumni_replies
    rid, now = int(roster_id), datetime.now()
    fresh = {k: v for k, v in {"current_company": (company or "")[:200],
                               "current_title": (title or "")[:300],
                               "profile_url": (profile_url or "")[:400]}.items() if v}
    with engine.begin() as conn:
        conn.execute(delete(rep).where(rep.c.roster_id == rid))
        conn.execute(insert(rep).values(roster_id=rid, via=via,
                                        can_help=(can_help or None) and can_help[:40],
                                        comment=comment or None, received_at=now))
        conn.execute(update(r).where(r.c.roster_id == rid)
                     .values(status="replied", updated_at=now, **fresh))
        conn.execute(update(m).where(
            m.c.roster_id == rid, m.c.status.in_(["sent", "approved", "bounced"]))
            .values(status="replied", updated_at=now))


def _form_field(header: str) -> str | None:
    """Which answer a form column holds, going by the question's wording."""
    h = re.sub(r"[^a-z0-9]+", " ", header.lower()).strip()
    if "linkedin" in h:
        return "profile_url"
    if "open to" in h or "willing" in h:
        return "can_help"
    if h.startswith("batch"):
        return "batch"
    if "mail" in h:
        return "email"
    if any(w in h for w in ("organisation", "organization", "company", "employer")):
        return "company"
    if any(w in h for w in ("designation", "role", "title", "position")):
        return "title"
    if "anything" in h or "comment" in h:
        return "comment"
    if "name" in h:
        return "name"
    return None


def import_form(df: pd.DataFrame) -> tuple[int, list[str]]:
    """Reads the form's response sheet. Each response is matched to a roster person by email,
    then by name and batch. Returns (how many matched, who could not be matched). Uploading
    the same sheet again is harmless: each person's latest answer replaces the earlier one."""
    cols = {}
    for c in df.columns:
        field = _form_field(str(c))
        if field and field not in cols:
            cols[field] = c
    r = roster.alumni_roster
    with engine.connect() as conn:
        rows = conn.execute(select(r.c.roster_id, r.c.batch, r.c.full_name, r.c.email,
                                   r.c.email_other, r.c.work_email)).all()
    by_email, by_name = {}, {}
    for rid, batch, name, email, other, work in rows:
        for e in roster.emails_in(" ".join(x for x in (email, other, work) if x)):
            by_email.setdefault(e, rid)
        by_name.setdefault((int(batch), " ".join(name.lower().split())), rid)

    matched, unmatched = 0, []
    for _, row in df.iterrows():
        def get(field):
            v = row[cols[field]] if field in cols else None
            return v.strip() if isinstance(v, str) and v.strip() else None

        email = (roster.emails_in(get("email") or "") or [None])[0]
        rid = by_email.get(email)
        if rid is None and get("name"):
            number = re.search(r"\d+", get("batch") or "")
            if number:
                rid = by_name.get((int(number.group()), " ".join(get("name").lower().split())))
        if rid is None:
            unmatched.append(get("name") or email or "a response with no name or email")
            continue
        record_reply(rid, "form", get("can_help"), get("comment"), get("company"),
                     get("title"), get("profile_url"))
        matched += 1
    return matched, unmatched