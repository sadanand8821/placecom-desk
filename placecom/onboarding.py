"""Gets a newly added student fully set up without anyone clicking: their search terms are
counted, Adzuna is searched for them, listings are fetched for their top companies (under a
small credit cap), and their first ranking is saved. No model is used."""
import os
from datetime import date

from sqlalchemy import select

from .db import engine, hiring_snapshots, students
from .rankings import student_rankings
from .roles import student_families


def pending() -> list[str]:
    """Students who have never had a ranking saved: the newly imported ones."""
    with engine.connect() as conn:
        everyone = [s for (s,) in conn.execute(select(students.c.student_id)).all()]
        ranked = {s for (s,) in conn.execute(select(student_rankings.c.student_id).distinct()).all()}
    return [s for s in everyone if s not in ranked]


def _uncounted(sid: str) -> list[str]:
    families = student_families(sid)
    with engine.connect() as conn:
        have = {f for (f,) in conn.execute(
            select(hiring_snapshots.c.role_family).distinct().where(
                hiring_snapshots.c.checked_on == date.today(),
                hiring_snapshots.c.role_family.in_(families))).all()}
    return [f for f in families if f not in have]


def onboard(sid: str, run, llm, cd) -> None:
    from .agents import hiring_monitor
    from .graphs.student import build_student_graph

    missing = _uncounted(sid)
    if missing:
        with run.step("onboarding", "student", sid) as note:
            try:
                hiring_monitor.run(client=cd)
                note["message"] = f"Counted hiring for {len(missing)} new search terms."
            except hiring_monitor.AlreadyRunning as e:
                note["message"] = f"Counting skipped ({e}); the hourly run will cover it."
    if os.environ.get("ADZUNA_APP_ID") and os.environ.get("ADZUNA_APP_KEY"):
        from .agents import adzuna_reader
        try:
            adzuna_reader.run(run, only_keys=set(student_families(sid)))
        except Exception as e:
            with run.step("onboarding", "student", sid) as note:
                note["message"] = f"Adzuna search skipped: {type(e).__name__}."
    build_student_graph(run, llm, cd).invoke({
        "student_id": sid, "refresh_profile": False, "suggest_roles": False,
        "allow_fetch": True, "no_model": True, "top_n": 30})


def rerank_all(run, llm, cd) -> int:
    """Saves today's ranking for every student. Free: no fetching, no model."""
    from .graphs.student import build_student_graph

    graph, done = build_student_graph(run, llm, cd), 0
    with engine.connect() as conn:
        everyone = [s for (s,) in conn.execute(select(students.c.student_id)).all()]
    for sid in everyone:
        graph.invoke({"student_id": sid, "refresh_profile": False, "suggest_roles": False,
                      "allow_fetch": False, "no_model": True, "top_n": 30})
        done += 1
    return done
