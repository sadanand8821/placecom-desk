"""Today: what changed since the previous count, in one place."""
import sys
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

import pandas as pd
import streamlit as st
from sqlalchemy import desc, select

from placecom import rankings, signals, students, ui
from placecom.activity import agent_events
from placecom.agents.company_discovery import discoveries
from placecom.db import companies, engine
from placecom.roles import cohort_entries, overview

RISING = {"surge", "started_hiring"}


@st.cache_data(ttl=60)
def load():
    since = date.today() - timedelta(days=14)
    with engine.connect() as conn:
        disc = pd.read_sql(
            select(discoveries.c.discovered_on, discoveries.c.term_key,
                   discoveries.c.postings, companies.c.name.label("company"))
            .select_from(discoveries.join(
                companies, discoveries.c.company_id == companies.c.company_id))
            .where(discoveries.c.discovered_on >= since)
            .order_by(desc(discoveries.c.postings)), conn)
        last = pd.read_sql(
            select(agent_events.c.at, agent_events.c.event)
            .where(agent_events.c.agent == "run",
                   agent_events.c.pipeline.like("scheduled%"),
                   agent_events.c.event != "started")
            .order_by(desc(agent_events.c.id)).limit(1), conn)
    return signals.recent(14), overview(), cohort_entries(), disc, last


@st.cache_data(ttl=60)
def student_changes(ids: tuple) -> dict:
    return {sid: (rankings.changes(sid, "job"), rankings.changes(sid, "company"))
            for sid in ids}


sig, ov, entries, disc, last = load()
roster = students.listing()
names = dict(zip(roster["student_id"], roster["full_name"])) if not roster.empty else {}
changes = student_changes(tuple(names)) if names else {}


def label(key: str) -> str:
    if key in entries:
        term, domain = entries[key]
        return f"{term} in {domain}" if domain else term
    return key.replace("_", " ").capitalize()


def wanted_by(key: str) -> str:
    if ov.empty:
        return ""
    who = ov.loc[ov["key"] == key, "student"].map(ui.first_name).unique()
    return ", ".join(who)


today = date.today()
st.title(f"{today:%A}, {today.day} {today:%B}")

# ---------- the briefing ----------
sentences = []
latest = sig[sig["detected_on"] == sig["detected_on"].max()] if not sig.empty else sig
rising = latest[latest["kind"].isin(RISING)] if not latest.empty else latest
if not rising.empty:
    rising = rising.assign(delta=rising["current"] - rising["previous"])
    top = rising.sort_values("delta", ascending=False).iloc[0]
    sentences.append(f"{ui.esc(top['company'])} posted {ui.mark(str(int(top['delta'])) + ' more')} "
                     f"{ui.esc(label(top['role_family']))} roles than at the previous count.")
    started = int((rising["kind"] == "started_hiring").sum())
    others = len(rising) - 1
    if started:
        noun = "company has" if started == 1 else "companies have"
        sentences.append(f"{ui.mark(started)} {noun} started hiring for roles the cohort targets.")
    elif others:
        noun = "company" if others == 1 else "companies"
        sentences.append(f"Hiring also rose at {others} other {noun}.")
falls = latest[latest["kind"] == "drop"] if not latest.empty else latest
if len(falls):
    sentences.append(f"{len(falls)} slowed down.")
if not disc.empty:
    n = disc["company"].nunique()
    noun = "company" if n == 1 else "companies"
    sentences.append(f"Discovery added {ui.mark(n)} {noun} for thinly covered roles.")
for sid, ((jobs, _, _), _) in changes.items():
    new = int((jobs["change"] == "new").sum()) if not jobs.empty else 0
    if new:
        noun = "role" if new == 1 else "roles"
        sentences.append(f"{ui.esc(ui.first_name(names[sid]))} has {ui.mark(new)} new {noun} "
                         f"in their top 20.")
if not sentences:
    sentences.append("Nothing has changed since the previous count. Hiring is counted every "
                     "hour, and changes appear here as soon as one is detected.")
ui.prose(" ".join(sentences))

# ---------- hiring changes ----------
st.header("Hiring changes")
view = ui.choice("Show", ["Rising", "Falling", "All"], "Rising", "sig-view")
shown = sig
if view == "Rising":
    shown = sig[sig["kind"].isin(RISING)]
elif view == "Falling":
    shown = sig[sig["kind"] == "drop"]

if sig.empty:
    ui.empty("No hiring changes yet. Counts run every hour; a change shows here once two "
             "days of counts can be compared.")
elif shown.empty:
    ui.empty(f"No {view.lower()} hiring in the last two weeks.")
else:
    shown = shown.assign(delta=shown["current"] - shown["previous"])
    scale = max(1, int(shown["delta"].abs().max()))
    first = True
    for day, group in shown.groupby("detected_on", sort=False):
        ui.day(f"{day:%A}, {day.day} {day:%B}")
        rows = []
        group = group.assign(size=group["delta"].abs()).sort_values("size", ascending=False)
        for r in group.itertuples():
            kind = "fall" if r.delta < 0 else "rise"
            note = " (started hiring)" if r.kind == "started_hiring" else ""
            rows.append([
                (ui.esc(r.company), "strong"),
                ui.esc(label(r.role_family)) + note,
                f"{r.previous} \u2192 {r.current}",
                (ui.bar(abs(r.delta) / scale, kind), "opt"),
                ui.delta(r.delta),
                (ui.esc(wanted_by(r.role_family)) or "\u2014", "opt soft"),
            ])
        ui.ledger(rows, "1.3fr 1.9fr 5.5rem 1fr 3.5rem 1.2fr",
                  header=["Company", "Role", "Postings", "", "Change", "Matters to"]
                  if first else None)
        first = False

# ---------- new companies ----------
st.header("New companies")
if disc.empty:
    ui.empty("Discovery hasn't added companies in the last two weeks. It runs every "
             "morning and looks for employers posting the roles the cohort targets.")
else:
    agg = (disc.groupby("company", as_index=False)
           .agg(term_key=("term_key", "first"), postings=("postings", "max")))
    rows = [[(ui.esc(r.company), "strong"), ui.esc(label(r.term_key)),
             (ui.esc(wanted_by(r.term_key)) or "\u2014", "opt soft"), str(r.postings)]
            for r in agg.sort_values("postings", ascending=False).itertuples()]
    ui.ledger(rows, "1.4fr 2fr 1.2fr 6rem",
              header=["Company", "Added for", "Matters to", "Seen in 90 days"])

# ---------- each student ----------
st.header("For each student")
if not names:
    ui.empty("No students yet. Import their documents to start.")
for sid, name in names.items():
    (jobs, jd0, jd1), (cos, _, _) = changes[sid]
    if jd1 is None:
        summary = "no ranking saved yet"
    elif jd0 is None:
        summary = f"first ranking saved on {jd1}; changes show from the next day"
    else:
        bits = []
        new = int((jobs["change"] == "new").sum()) if not jobs.empty else 0
        gone = int((jobs["change"] == "dropped out").sum()) if not jobs.empty else 0
        if new:
            bits.append(f"{new} new {'role' if new == 1 else 'roles'}")
        if gone:
            bits.append(f"{gone} dropped out")
        ups = cos[cos["change"] == "up"] if not cos.empty else cos
        if not ups.empty:
            best = ups.assign(move=ups["was"] - ups["now"]).sort_values("move").iloc[-1]
            bits.append(f"{best['item']} up {int(best['move'])} places")
        summary = ", ".join(bits) or f"no changes since {jd0}"
    with st.expander(f"{name}: {summary}"):
        if jobs.empty and cos.empty:
            st.caption("Nothing to show yet.")
        for df, heading in ((jobs, "Roles"), (cos, "Companies")):
            if not df.empty:
                st.markdown(f"**{heading}**")
                st.dataframe(df, width="stretch", hide_index=True)

# ---------- when it was last checked ----------
if last.empty:
    ui.quiet("Scheduled counting hasn't run yet.")
else:
    at, status = pd.to_datetime(last.iloc[0]["at"]), last.iloc[0]["event"]
    msg = f"Hiring was last counted at {at:%H:%M} on {at.day} {at:%B}."
    if status != "ok":
        msg += f" That run ended as '{status}'; the Agents page has the details."
    ui.quiet(msg)

st.session_state["_marks_drawn"] = True
