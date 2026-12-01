"""One cheap check that changes whenever open roles change, on any platform."""
from sqlalchemy import func, select

from .db import engine, job_listings
from .external_jobs import external_jobs


def pool_version() -> tuple:
    """Counts and latest sightings of open roles on Crustdata and Adzuna. Adding, updating or
    closing a role changes it; nothing else does."""
    with engine.connect() as conn:
        a = conn.execute(select(func.count(), func.max(job_listings.c.last_seen))
                         .where(job_listings.c.status == "open")).one()
        b = conn.execute(select(func.count(), func.max(external_jobs.c.last_seen))
                         .where(external_jobs.c.status == "open")).one()
    return (int(a[0]), str(a[1]), int(b[0]), str(b[1]))
