"""Student records. Replaces the single-profile JSON file."""
import json
import re
from datetime import datetime
from pathlib import Path

import pandas as pd
from sqlalchemy import delete, insert, select, update

from .db import engine, students

ROLL = re.compile(r"^([0-9]{2}[A-Za-z]{2}[0-9]{2,3})", re.I)


def folder_to_identity(folder: Path) -> tuple[str, str]:
    """'39BM38_sadanand_singh' gives ('39BM38', 'Sadanand Singh')."""
    name = folder.name
    match = ROLL.match(name)
    roll = match.group(1).upper() if match else name[:30]
    rest = name[len(roll):].strip("_- ") if match else name
    display = " ".join(w.capitalize() for w in re.split(r"[_\-\s]+", rest) if w)
    return roll, display or roll


def save(student_id: str, profile: dict, meta: dict, conflicts: list,
         roll: str | None = None, folder: str | None = None) -> str:
    now = datetime.now()
    values = {
        "full_name": profile["full_name"],
        "roll_number": roll,
        "headline": profile.get("headline"),
        "primary_function": profile.get("primary_function"),
        "secondary_functions": json.dumps(profile.get("secondary_functions", [])),
        "industries": json.dumps(profile.get("industries", [])),
        "total_experience_months": profile.get("total_experience_months"),
        "profile_json": json.dumps(profile),
        "conflicts_json": json.dumps(conflicts),
        "role_detail_json": json.dumps(meta.get("role_detail", [])),
        "contacts_json": json.dumps(meta.get("contacts", {})),
        "source_folder": folder,
        "updated_at": now,
    }
    with engine.begin() as conn:
        exists = conn.execute(select(students.c.student_id)
                              .where(students.c.student_id == student_id)).first()
        if exists:
            conn.execute(update(students)
                         .where(students.c.student_id == student_id).values(**values))
        else:
            conn.execute(insert(students).values(
                student_id=student_id, created_at=now, status="active", **values))
    return student_id


def _record(row) -> dict:
    return {
        "student_id": row["student_id"],
        "roll_number": row["roll_number"],
        "profile": json.loads(row["profile_json"]),
        "conflicts": json.loads(row["conflicts_json"] or "[]"),
        "role_detail": json.loads(row["role_detail_json"] or "[]"),
        "contacts": json.loads(row["contacts_json"] or "{}"),
    }


def get(student_id: str) -> dict:
    with engine.connect() as conn:
        row = conn.execute(select(students)
                           .where(students.c.student_id == student_id)).mappings().first()
    if not row:
        raise KeyError(f"No student {student_id!r}.")
    return _record(row)


def get_many(student_ids: list[str], conn=None) -> dict[str, dict]:
    """{student_id: record} for several students in one query, built exactly as get() does."""
    if conn is None:
        with engine.connect() as c:
            return get_many(student_ids, c)
    rows = conn.execute(select(students).where(
        students.c.student_id.in_(list(student_ids)))).mappings().all()
    return {row["student_id"]: _record(row) for row in rows}


def listing() -> pd.DataFrame:
    cols = [students.c.student_id, students.c.roll_number, students.c.full_name,
            students.c.primary_function, students.c.total_experience_months,
            students.c.headline, students.c.updated_at]
    with engine.connect() as conn:
        df = pd.read_sql(select(*cols).where(students.c.status == "active"), conn)
    return df.sort_values("roll_number").reset_index(drop=True) if not df.empty else df


def remove(student_id: str) -> bool:
    with engine.begin() as conn:
        return conn.execute(delete(students)
                            .where(students.c.student_id == student_id)).rowcount > 0


def import_legacy(path="data/me/profile.json") -> str | None:
    """Moves the original single-profile file into the students table."""
    p = Path(path)
    if not p.exists():
        return None
    saved = json.loads(p.read_text())
    profile = saved["profile"]
    roll = "39BM38" if "Sadanand" in profile["full_name"] else None
    sid = roll or re.sub(r"\W+", "_", profile["full_name"]).lower()
    with engine.connect() as conn:
        if conn.execute(select(students.c.student_id)
                        .where(students.c.student_id == sid)).first():
            return None   # already imported; never overwrite edits made since
    return save(sid, profile, saved, saved.get("conflicts", []),
                roll=roll, folder=str(p.parent))