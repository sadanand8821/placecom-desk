"""Extra detail for contacts added from LinkedIn profiles a person has looked at by hand:
alumni programme and batch, past roles, expertise. The basic contact stays in the pipeline's
contacts table; this adds to it. Nothing here ever fetches from LinkedIn."""
import json
import re
from datetime import datetime

import pandas as pd
from sqlalchemy import Column, DateTime, Integer, String, Table, Text, delete, insert, select

from . import pipeline
from .db import engine, meta

contact_profiles = Table(
    "contact_profiles", meta,
    Column("id", Integer, primary_key=True),
    Column("contact_id", Integer, nullable=False, unique=True),
    Column("linkedin_key", String(200)),
    Column("is_alumnus", Integer),
    Column("programme", String(120)),
    Column("batch", String(20)),
    Column("location", String(120)),
    Column("summary", Text),
    Column("roles_json", Text),
    Column("expertise_json", Text),
    Column("added_by", String(120)),
    Column("updated_at", DateTime, nullable=False),
    extend_existing=True,
)
contact_profiles.create(engine, checkfirst=True)


def linkedin_key(url: str | None) -> str | None:
    m = re.search(r"linkedin\.com/in/([^/?#\s]+)", url or "", re.I)
    return m.group(1).strip("/").lower() if m else None


def find(key: str | None) -> dict | None:
    """An existing contact with this LinkedIn profile, if anyone has added them."""
    if not key:
        return None
    with engine.connect() as conn:
        row = conn.execute(select(contact_profiles.c.contact_id, contact_profiles.c.added_by)
                           .where(contact_profiles.c.linkedin_key == key)).first()
    if row:
        return {"contact_id": row[0], "added_by": row[1]}
    contacts = pipeline.contact_list()
    if not contacts.empty:
        hit = contacts[contacts["profile_url"].map(linkedin_key) == key]
        if not hit.empty:
            return {"contact_id": int(hit.iloc[0]["contact_id"]), "added_by": None}
    return None


def save(company_id: int, full_name: str, title: str, kind: str, url: str, email: str | None,
         profile: dict, added_by: str) -> int:
    table = pipeline.contacts
    cols = set(table.c.keys())
    wanted = {"company_id": int(company_id), "full_name": full_name, "title": title or None,
              "contact_type": kind, "profile_url": url, "email": email or None,
              "source": "linkedin_manual", "notes": None}
    values = {k: v for k, v in wanted.items() if k in cols}
    now = datetime.now()
    for col in table.c:   # fill any other required column sensibly
        if col.name in values or col.primary_key or col.nullable or col.default is not None \
                or col.server_default is not None:
            continue
        kind_name = type(col.type).__name__.lower()
        values[col.name] = (now if "date" in kind_name or "time" in kind_name
                            else 0 if "int" in kind_name else "")
    with engine.begin() as conn:
        contact_id = int(conn.execute(insert(table).values(**values)).inserted_primary_key[0])
    with engine.begin() as conn:
        conn.execute(delete(contact_profiles).where(contact_profiles.c.contact_id == contact_id))
        conn.execute(insert(contact_profiles).values(
            contact_id=contact_id, linkedin_key=linkedin_key(url),
            is_alumnus=int(bool(profile.get("is_mdi_alumnus"))),
            programme=(profile.get("mdi_programme") or None),
            batch=(profile.get("mdi_batch") or None),
            location=(profile.get("location") or None),
            summary=(profile.get("summary") or None),
            roles_json=json.dumps(profile.get("past_roles") or []),
            expertise_json=json.dumps(profile.get("expertise") or []),
            added_by=added_by, updated_at=datetime.now()))
    return contact_id


def listing() -> pd.DataFrame:
    """Every contact, with profile detail where it exists."""
    contacts = pipeline.contact_list()
    with engine.connect() as conn:
        prof = pd.read_sql(select(contact_profiles), conn)
    if contacts.empty:
        return contacts
    df = contacts.merge(prof.drop(columns=["id"]), on="contact_id", how="left")
    df["roles"] = df["roles_json"].map(lambda v: json.loads(v) if isinstance(v, str) else [])
    df["expertise"] = df["expertise_json"].map(lambda v: json.loads(v) if isinstance(v, str) else [])
    return df
