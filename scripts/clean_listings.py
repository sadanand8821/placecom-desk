"""Marks stored listings whose title does not really contain their role term."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import select, update

from placecom.config import ROLE_FAMILIES
from placecom.db import engine, job_listings
from placecom.roles import cohort_terms, title_matches

terms = {k: v for k, v in {**ROLE_FAMILIES, **cohort_terms()}.items() if v}
with engine.connect() as conn:
    rows = conn.execute(select(job_listings.c.job_id, job_listings.c.title,
                               job_listings.c.role_family)
                        .where(job_listings.c.status == "open")).all()
bad = [(jid, t, fam) for jid, t, fam in rows
       if fam in terms and not title_matches(t, terms[fam])]
print(f"{len(rows)} open listings checked. {len(bad)} do not really match their role term:")
for _, t, fam in bad[:20]:
    print(f"  [{fam}] {t}")
if len(bad) > 20:
    print(f"  ...and {len(bad) - 20} more")
if bad and input("\nMark these as mismatched? [y/N] ").strip().lower() == "y":
    with engine.begin() as conn:
        conn.execute(update(job_listings)
                     .where(job_listings.c.job_id.in_([b[0] for b in bad]))
                     .values(status="mismatch"))
    print("Marked. They drop out of the Jobs tab but are not deleted.")
