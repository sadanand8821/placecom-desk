"""Records every scheduled run so failures are visible in the dashboard."""
import traceback
from contextlib import contextmanager
from datetime import datetime

import pandas as pd
from sqlalchemy import desc, insert, select, update

from .db import engine, run_log


@contextmanager
def record(job: str):
    """Wraps a job. Writes a row on start, updates it on finish or failure."""
    with engine.begin() as conn:
        run_id = conn.execute(insert(run_log).values(
            job=job, started_at=datetime.now(), status="running")).inserted_primary_key[0]
    result: dict = {}
    try:
        yield result
    except Exception as e:
        with engine.begin() as conn:
            conn.execute(update(run_log).where(run_log.c.id == run_id).values(
                finished_at=datetime.now(), status="failed",
                detail=f"{type(e).__name__}: {e}\n{traceback.format_exc()[-2000:]}"))
        raise
    else:
        failed = result.get("cells_failed", 0)
        detail = result.get("detail")
        if not detail and result.get("failed_cells"):
            detail = "; ".join(f"{c}/{f}" for c, f in result["failed_cells"][:20])
        with engine.begin() as conn:
            conn.execute(update(run_log).where(run_log.c.id == run_id).values(
                finished_at=datetime.now(),
                status="ok" if not failed else "partial",
                cells_done=result.get("cells_done"), cells_failed=failed,
                credits=str(result.get("credits", "")), detail=detail))


def history(limit: int = 30) -> pd.DataFrame:
    with engine.connect() as conn:
        return pd.read_sql(
            select(run_log).order_by(desc(run_log.c.started_at)).limit(limit), conn)