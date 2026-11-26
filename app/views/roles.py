"""Roles ranked for the student. Selecting one shows why it fits and a preparation brief."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import current_student, role_ranking

import streamlit as st

from placecom import ui
from placecom.activity import Run
from placecom.agents import job_matcher, prep_agent
from placecom.clients import get_llm
from placecom.roles import cohort_entries

LEVELS = {"graduate": "Graduate programme", "entry": "Entry", "mid": "Manager",
          "senior": "Senior", "staff": "Leadership", "unknown": "Unclear"}
STATUS = {"have": "Have", "partial": "Partly", "gap": "Missing"}

sid, rec = current_student()
profile = rec["profile"]
first = ui.first_name(profile["full_name"])
entries = cohort_entries()


def label(key) -> str:
    if key in entries:
        term, domain = entries[key]
        return f"{term} in {domain}" if domain else term
    return str(key or "").replace("_", " ")


def render_brief(saved: dict) -> None:
    b = saved["brief"]
    ui.prose(ui.esc(b["fit_summary"]), "quiet")
    st.markdown("**Lead with**")
    for s in b["strengths_to_lead_with"]:
        st.markdown(f"- {s}")
    rows = [[(STATUS.get(r["status"], r["status"]), "strong" if r["status"] == "gap" else ""),
             (ui.esc(r["requirement"]), "wrap"), (ui.esc(r["evidence"]), "wrap soft")]
            for r in b["requirements"]]
    ui.ledger(rows, "4.5rem 1.3fr 2fr", header=["", "The role needs", "Where you stand"])
    total = sum(i["hours"] for i in b["study_plan"])
    st.markdown(f"**Study plan**, about {total} hours")
    rows = [[(ui.esc(i["topic"]), "strong wrap"), f"{i['hours']}h", (ui.esc(i["how"]), "wrap soft")]
            for i in b["study_plan"]]
    ui.ledger(rows, "1.3fr 3rem 2.4fr")
    st.markdown("**Likely questions**")
    for q in b["likely_questions"]:
        with st.expander(q["question"]):
            st.write(q["angle"])
    ui.quiet(b["process_notes"])
    ui.quiet(f"Written {saved['created_at']:%d %B, %H:%M}.")


st.title("Roles")
jobs = role_ranking(sid, profile)
if jobs.empty:
    ui.empty(f"No roles stored for {first} yet. On the Agents page, re-rank {first} with "
             "fetching switched on.")
    st.stop()
grouped = job_matcher.deduplicate(jobs)
ui.quiet(f"Open roles for {first}'s target roles, best fit first. The same role posted in "
         "several cities appears once.")

f1, f2 = st.columns([2, 3])
query = f1.text_input("Search", placeholder="Search titles or companies",
                      label_visibility="collapsed")
present = [lv for lv in LEVELS if lv in set(grouped["band"])]
if hasattr(st, "pills"):
    chosen = f2.pills("Level", present, selection_mode="multi", default=present,
                      format_func=lambda lv: LEVELS[lv], label_visibility="collapsed")
else:
    chosen = f2.multiselect("Level", present, default=present,
                            format_func=lambda lv: LEVELS[lv], label_visibility="collapsed")
view = grouped[grouped["band"].isin(chosen or present)]
if query:
    view = view[view["title"].str.contains(query, case=False, na=False)
                | view["company"].str.contains(query, case=False, na=False)]
view = view.reset_index(drop=True).assign(level=lambda d: d["band"].map(LEVELS))

left, right = st.columns([3, 2], gap="large")
with left:
    event = st.dataframe(
        view[["title", "company", "score", "level", "openings", "cities"]],
        width="stretch", hide_index=True, height=600, on_select="rerun",
        selection_mode="single-row", key=f"roles-{sid}",
        column_config={
            "title": st.column_config.TextColumn("Role", width="large"),
            "company": "Company",
            "score": st.column_config.ProgressColumn("Fit", min_value=0, max_value=100,
                                                     format="%.0f"),
            "level": "Level", "openings": "Openings", "cities": "Cities"})
with right:
    picked = event.selection.rows
    if not picked:
        ui.empty("Select a role to see why it fits, open the posting, and get a "
                 "preparation brief.")
    else:
        row = view.iloc[picked[0]]
        job_id = int(row["job_id"])
        full = jobs[jobs["job_id"] == job_id].iloc[0]
        st.subheader(row["title"])
        n = int(row["openings"])
        ui.quiet(f"{row['company']}, {row['cities']}. "
                 f"{n} {'opening' if n == 1 else 'openings'}.")
        reasons = [f"It's a {LEVELS.get(row['band'], 'unclear').lower()}-level role "
                   f"for the target role {label(full['role_family'])}."]
        if full.get("matched"):
            reasons.append(f"It mentions {full['matched']}.")
        if full.get("domain_matched"):
            reasons.append(f"It covers {full['domain_matched']}.")
        ui.prose(ui.esc(" ".join(reasons)), "quiet")
        if isinstance(row["url"], str):
            st.link_button("Open the posting", row["url"])

        st.markdown("**Preparation brief**")
        saved = prep_agent.cached(job_id, sid)
        research = st.checkbox("Also research the interview process online "
                               "(uses about ten times more model budget)", key=f"res-{job_id}")
        if st.button("Rewrite the brief" if saved else "Write the brief", key=f"brief-{job_id}"):
            run = Run("prep", mode="full", llm_calls=4, tokens=40000)
            try:
                with st.spinner("Writing the brief"):
                    with run.step("prep_agent", "job", job_id) as note:
                        saved = prep_agent.build(job_id, sid, profile,
                                                 llm=get_llm(run.budget), use_search=research)
                        note["message"] = f"Brief for {row['title']} at {row['company']}."
            except Exception as e:
                st.error(f"The brief wasn't written: {e}")
            finally:
                run.finish()
        if saved:
            render_brief(saved)
        else:
            ui.quiet("A brief covers what the role needs, where you stand, what to study and "
                     "the questions you're likely to get.")
