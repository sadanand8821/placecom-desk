"""Hiring monitor: one grouped request per role family. No AI, no credits."""
import os
from datetime import date, datetime, timedelta
from pathlib import Path

import pandas as pd
from sqlalchemy import delete, insert, select

from ..config import COUNTRY, WINDOW_DAYS
from ..roles import cohort_domains, cohort_terms
from ..db import companies, engine, hiring_snapshots
from ..tools.crustdata import Crustdata, CrustdataError

LOCK_PATH = Path(__file__).resolve().parents[2] / "data" / "hiring.lock"
LOCK_STALE_MINUTES = 30


class AlreadyRunning(RuntimeError):
    pass


def _acquire_lock() -> None:
    if LOCK_PATH.exists():
        age = (datetime.now().timestamp() - LOCK_PATH.stat().st_mtime) / 60
        pid = LOCK_PATH.read_text().strip()
        if age < LOCK_STALE_MINUTES and pid.isdigit():
            try:
                os.kill(int(pid), 0)   # does that process still exist?
            except OSError:
                pass                   # it is gone, so take the lock
            else:
                raise AlreadyRunning(
                    f"Another run (pid {pid}) started {age:.0f} minutes ago.")
    LOCK_PATH.parent.mkdir(parents=True, exist_ok=True)
    LOCK_PATH.write_text(str(os.getpid()))


def _release_lock() -> None:
    LOCK_PATH.unlink(missing_ok=True)


def run(client: Crustdata | None = None, today: date | None = None) -> dict:
    _acquire_lock()
    try:
        client = client or Crustdata()
        today = today or date.today()
        since = (today - timedelta(days=WINDOW_DAYS)).isoformat()
        with engine.connect() as conn:
            rows = conn.execute(
                select(companies.c.company_id, companies.c.name)).all()
        ids = [int(cid) for cid, _ in rows]

        saved, failed = 0, []
        families = cohort_terms()
        domains = cohort_domains()
        for family, title in families.items():
            try:
                counts = client.job_counts_by_company(
                    ids, title, country=COUNTRY, since=since,
                    description=domains.get(family))
            except CrustdataError as e:
                failed.append((family, str(e)[:200]))
                continue
            with engine.begin() as conn:
                conn.execute(delete(hiring_snapshots).where(
                    hiring_snapshots.c.role_family == family,
                    hiring_snapshots.c.checked_on == today))
                conn.execute(insert(hiring_snapshots), [
                    {"company_id": cid, "role_family": family,
                     "window_days": WINDOW_DAYS, "postings": n, "checked_on": today}
                    for cid, n in counts.items()])
            saved += len(counts)
            print(f"  {family}: {sum(counts.values())} postings "
                  f"across {sum(1 for n in counts.values() if n)} companies")

        return {
            "cells_done": saved,
            "cells_failed": len(failed) * len(ids),
            "failed_cells": [(f, "all companies") for f, _ in failed],
            "detail": "; ".join(f"{f}: {msg}" for f, msg in failed) or None,
            "rate_limited": client.rate_limited,
            "credits": client.credits_used(),
            "stopped_early": False,
            "requests": len(client.calls),
        }
    finally:
        _release_lock()


def report(today: date | None = None) -> pd.DataFrame:
    stmt = select(
        companies.c.grp, companies.c.name, hiring_snapshots.c.role_family,
        hiring_snapshots.c.postings, hiring_snapshots.c.checked_on,
    ).select_from(hiring_snapshots.join(companies))
    with engine.connect() as conn:
        df = pd.read_sql(stmt, conn)
    if df.empty:
        return df
    day = today or df["checked_on"].max()
    latest = df[df["checked_on"] == day]
    table = latest.pivot_table(index=["grp", "name"], columns="role_family",
                               values="postings", aggfunc="first")
    cols = list(table.columns)
    sort_by = "product" if "product" in cols else cols[0]
    return (table[cols].sort_values(sort_by, ascending=False)
            .astype("Int64").fillna(pd.NA))