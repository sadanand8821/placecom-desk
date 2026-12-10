"""Shared helpers for the dashboard pages."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import streamlit as st

from placecom import students


def current_student():
    """(student_id, record) for the student chosen in the sidebar."""
    locked = st.session_state.get("locked_student_id")
    if locked:
        return locked, students.get(locked)
    sid = st.session_state.get("student_id")
    if not sid:
        roster = students.listing()
        if roster.empty:
            st.title("No students yet")
            st.markdown("Import their documents with `python scripts/import_students.py`.")
            st.stop()
        sid = roster["student_id"].iloc[0]
    return sid, students.get(sid)


@st.cache_resource
def crust():
    from placecom.tools.crustdata import Crustdata
    return Crustdata()


@st.cache_data(ttl=86400, show_spinner=False)
def demand_for(title: str) -> dict:
    from placecom.agents import role_advisor
    return role_advisor.title_demand(crust(), title)


def demand_label(d: dict | None) -> str:
    if not d:
        return ""
    if not d["term"]:
        return "too generic"
    if d["domain"]:
        return f"{d['domain_postings']} with '{d['domain']}', of {d['postings']}"
    return str(d["postings"])


@st.cache_data(ttl=120, show_spinner=False)
def company_ranking(sid: str, _profile: dict):
    import time
    from placecom import timing
    from placecom.agents import matcher
    t = time.perf_counter()
    out = matcher.rank(_profile, student_id=sid)
    timing.record("compute: company ranking", time.perf_counter() - t, "computed", str(sid))
    return out


@st.cache_data(ttl=120, show_spinner=False)
def role_ranking(sid: str, _profile: dict):
    from placecom.agents import job_matcher
    ranked = company_ranking(sid, _profile)
    scores = dict(zip(ranked["company_id"].astype(int), ranked["score"]))
    import time
    from placecom import timing
    t = time.perf_counter()
    out = job_matcher.rank(_profile, scores, student_id=sid)
    timing.record("compute: role scoring", time.perf_counter() - t, "computed", str(sid))
    return out


@st.cache_data(ttl=300, show_spinner="Working out the batch")
def batch_readiness():
    """Every student's readiness, shared by Today, My day and Cohort."""
    from placecom import cohort
    return cohort.evaluate_all()


def launch(args: list[str], label: str, mode: str | None = None) -> None:
    """Starts a script in the background and points to its log."""
    import os
    import subprocess
    from datetime import datetime
    logs = ROOT / "logs"
    logs.mkdir(exist_ok=True)
    log = logs / f"{label}_{datetime.now():%Y%m%d_%H%M%S}.log"
    env = dict(os.environ)
    if mode:
        env["RUN_MODE"] = mode
    with open(log, "w") as fh:
        subprocess.Popen([sys.executable, *args], cwd=ROOT, env=env,
                         stdout=fh, stderr=subprocess.STDOUT)
    st.toast(f"Started. Progress goes to logs/{log.name}.")
