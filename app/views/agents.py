"""Agents: what ran, what it did, and buttons to run them."""
import os
import subprocess
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

import pandas as pd
import streamlit as st
from sqlalchemy import desc, select

from placecom import runlog, students, ui
from placecom.activity import agent_events

ON_MOCK = os.environ.get("RUN_MODE") == "mock"
WORDS = {"finished": "Done", "ok": "Done", "failed": "Failed",
         "budget_reached": "Stopped at a cap", "started": "Started"}

st.title("Agents")
ui.prose("Everything the agents did, newest first. A run you start here appears "
         "within seconds." + (" Mock mode: nothing here is real." if ON_MOCK else ""),
         "quiet")


def events(limit: int = 150, run_id: str | None = None) -> pd.DataFrame:
    stmt = select(agent_events).order_by(desc(agent_events.c.id)).limit(limit)
    if run_id:
        stmt = (select(agent_events).where(agent_events.c.run_id == run_id)
                .order_by(agent_events.c.id))
    with engine_connect() as conn:
        return pd.read_sql(stmt, conn)


def engine_connect():
    from placecom.db import engine
    return engine.connect()


def show(ev: pd.DataFrame, height: int = 520) -> None:
    ev = ev.assign(outcome=ev["event"].map(WORDS).fillna(ev["event"]))
    cols = ["at", "outcome", "agent", "subject_id", "message"]
    if ev["credits"].sum() or ev["tokens"].sum():
        cols += ["tokens", "credits"]
    st.dataframe(ev[cols], width="stretch", hide_index=True, height=height,
                 column_config={
                     "at": st.column_config.DatetimeColumn("When", format="D MMM, HH:mm:ss"),
                     "outcome": "Outcome", "agent": "Agent", "subject_id": "About",
                     "message": st.column_config.TextColumn("What happened", width="large")})


def live() -> None:
    ev = events()
    if ev.empty:
        ui.empty("Nothing has run yet. Start a run from the 'Run an agent' tab.")
        return
    show(ev)


if hasattr(st, "fragment"):
    live = st.fragment(run_every="10s")(live)


def launch(args: list[str], label: str, mode: str) -> None:
    logs = ROOT / "logs"
    logs.mkdir(exist_ok=True)
    log = logs / f"{label}_{datetime.now():%Y%m%d_%H%M%S}.log"
    with open(log, "w") as fh:
        subprocess.Popen([sys.executable, *args], cwd=ROOT,
                         env={**os.environ, "RUN_MODE": mode},
                         stdout=fh, stderr=subprocess.STDOUT)
    st.toast(f"Started in {mode} mode. It will appear in Live.")
    ui.quiet(f"Full output is written to logs/{log.name}.")


tabs = st.tabs(["Live", "Runs", "Scheduled jobs", "Run an agent"])

with tabs[0]:
    live()

with tabs[1]:
    with engine_connect() as conn:
        rr = pd.read_sql(select(agent_events).where(agent_events.c.agent == "run")
                         .order_by(desc(agent_events.c.id)).limit(400), conn)
    if rr.empty:
        ui.empty("No runs yet.")
    else:
        starts = (rr[rr["event"] == "started"][["run_id", "at", "pipeline", "message"]]
                  .rename(columns={"at": "started", "message": "mode"}))
        ends = (rr[rr["event"] != "started"][["run_id", "event", "message"]]
                .rename(columns={"event": "status", "message": "used"}))
        runs = starts.merge(ends, on="run_id", how="left")
        runs["status"] = runs["status"].map(WORDS).fillna("Still running, or stopped early")
        options = {f"{r.started:%d %b %H:%M}, {r.pipeline}, {r.status.lower()}": r.run_id
                   for r in runs.head(40).itertuples()}
        pick = st.selectbox("Run", list(options))
        row = runs[runs["run_id"] == options[pick]].iloc[0]
        ui.quiet(f"{row['mode']}. Used: {row['used'] if isinstance(row['used'], str) else 'not finished'}.")
        show(events(run_id=options[pick]), height=360)

with tabs[2]:
    hist = runlog.history(40)
    if hist.empty:
        ui.empty("The scheduled jobs haven't run yet. The hourly job counts hiring; "
                 "the daily job at 9:15 also discovers companies.")
    else:
        st.dataframe(hist[["job", "started_at", "finished_at", "status", "credits", "detail"]],
                     width="stretch", hide_index=True,
                     column_config={"started_at": st.column_config.DatetimeColumn(
                         "Started", format="D MMM, HH:mm"),
                         "finished_at": st.column_config.DatetimeColumn(
                         "Finished", format="HH:mm"),
                         "detail": st.column_config.TextColumn("Summary", width="large")})

with tabs[3]:
    if ON_MOCK:
        mode = "mock"
        ui.quiet("The dashboard is on the mock database, so agents run in mock mode.")
    else:
        mode = ui.choice("Mode", ["full", "cheap"], "full", "run-mode")
        ui.quiet("Full uses the large model. Cheap uses the small model with tighter caps "
                 "and no web search. Re-ranking and discovery cost nothing in either.")

    st.subheader("Re-rank a student")
    roster = students.listing()
    if not roster.empty:
        ids = list(roster["student_id"])
        names = dict(zip(roster["student_id"], roster["full_name"]))
        current = st.session_state.get("student_id", ids[0])
        sid = st.selectbox("Student", ids, index=ids.index(current) if current in ids else 0,
                           format_func=lambda s: names[s], key="run-student")
        refresh = st.checkbox("Rebuild the profile from their documents (uses the model)")
        fetch = st.checkbox("Fetch roles for top companies with none stored (uses credits)",
                            key="student-fetch")
        cap = st.number_input("Credit cap", 0.5, 20.0, 2.0, 0.5, key="student-cap",
                              disabled=not fetch)
        if st.button("Re-rank", type="primary"):
            args = ["scripts/run_student_pipeline.py", sid]
            if refresh:
                args.append("--refresh-profile")
            if fetch:
                args += ["--fetch", "--max-credits", str(cap)]
            launch(args, f"student_{sid}", mode)

    st.subheader("Check every company")
    ui.quiet("Counts hiring, detects changes and re-ranks the students affected.")
    discover = st.checkbox("Also find companies for thinly covered roles (free)")
    cfetch = st.checkbox("Fetch roles where hiring rose (uses credits)", key="co-fetch")
    ccap = st.number_input("Credit cap", 0.5, 20.0, 2.0, 0.5, key="co-cap",
                           disabled=not cfetch)
    if st.button("Check companies"):
        args = ["scripts/run_company_pipeline.py"]
        if discover:
            args.append("--discover")
        if cfetch:
            args += ["--fetch", "--max-credits", str(ccap)]
        launch(args, "company", mode)
