"""My paths: for the student chosen in the sidebar, the companies where they could get a role
and their own ways in at each. Shows only this student's paths; contact details and other
students' fit stay with the committee."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import current_student

import pandas as pd
import streamlit as st
import streamlit.components.v1 as components

from placecom import my_paths, ui
from placecom.flow_ui import Flow

FILTERS = {"All": None, "Committee targets": "target", "Your shortlist": "shortlist",
           "Top ranked": "ranked"}

sid, rec = current_student()
first = ui.first_name(rec["profile"].get("full_name") or "")
PICK, VERSION = f"mp-pick-{sid}", f"mp-ver-{sid}"


@st.cache_data(ttl=900, show_spinner="Working out the paths")
def load(student_id: str) -> list[dict]:
    return my_paths.paths(student_id)


def why_parts(c: dict) -> list[str]:
    parts = []
    if c["worked_there"]:
        parts.append("You worked here")
    if c["rank"]:
        parts.append(f"Number {c['rank']} in your ranking")
    if c["shortlisted"]:
        parts.append("On your shortlist")
    if "target" in c["tags"]:
        parts.append("A committee target company")
    return parts


def flow_for(c: dict) -> Flow:
    f = Flow(["Why you fit", "Company", "Your ways in", "Roles for you"],
             ["", "", "No way in yet. Ask the placement committee.",
              "No stored open role matches your target roles yet."])
    for i, part in enumerate(why_parts(c)):
        f.add(0, f"w{i}", part)
    if c["peer_programmes"]:
        f.add(0, "wp", f"Recruits at {c['peer_programmes']} peer programmes",
              "Executive programmes like yours", c["programmes"])
    if c["roles"]:
        f.add(0, "wr", f"{len(c['roles'])} open roles match your target roles")
    f.add(1, "co", c["name"],
          f"{c['postings']} postings in 30 days" if c["postings"] is not None else "",
          c["hiring"] or ["No hiring jump this week."], center=True)
    for i, w in enumerate(c["ways"]):
        f.add(2, f"y{i}", w["who"], w["kind"], [w["detail"]],
              [{"href": w["url"], "label": "Open profile"}] if w["url"] else [])
    for i, r in enumerate(c["roles"]):
        f.add(3, f"r{i}", r["title"], f"From {r['source']}",
              ["Matches your target roles."],
              [{"href": r["url"], "label": "Open the posting"}] if r.get("url") else [])
        for j, w in enumerate(c["ways"]):
            if w["tier"] <= 3:
                f.link(f"r{i}", f"y{j}")
        f.link(f"r{i}", "wr")
    for nid in list(f.nodes):
        f.link("co", nid)
    return f


def refresh() -> None:
    load.clear()


data = load(sid)
st.title("My paths")
if not data:
    ui.empty(f"No paths for {first} yet. They appear once {first}'s rankings are worked out "
             "or companies are added to the shortlist.")
    st.stop()

ui.prose(f"{len(data)} companies where {first} could get a role, with the ways in at each. "
         "Select one to see its flow.", "quiet")
pick = ui.choice("Show", list(FILTERS), "All", f"mp-filter-{sid}")
shown = [c for c in data if FILTERS[pick] is None or FILTERS[pick] in c["tags"]]
if not shown:
    ui.empty("No companies in this view.")
    st.stop()

rows = [{"company_id": c["company_id"], "Company": c["name"],
         "Why you fit": "; ".join(why_parts(c)) or "Open roles match you",
         "Best way in": (f"{c['ways'][0]['who']} ({c['ways'][0]['kind'].lower()})"
                         if c["ways"] else "None yet"),
         "Roles for you": len(c["roles"]),
         "Hiring now": "Yes" if c["hiring"] else ""} for c in shown]
df = pd.DataFrame(rows)
key = f"mp-table-{sid}-{pick}-{st.session_state.get(VERSION, 0)}"


def chosen() -> None:
    picked = st.session_state[key]["selection"]["rows"]
    if picked:
        st.session_state[PICK] = int(df.iloc[picked[0]]["company_id"])


st.dataframe(df, key=key, hide_index=True, width="stretch", on_select=chosen,
             selection_mode="single-row", column_config={"company_id": None})
st.button("Refresh", on_click=refresh, icon=":material/refresh:",
          help="The page also refreshes on its own every 15 minutes.")

current = next((c for c in shown if c["company_id"] == st.session_state.get(PICK)), shown[0])
st.subheader(current["name"])
html, height = flow_for(current).html()
components.html(html, height=height, scrolling=False)
ui.quiet("Contact details stay with the placement committee. To be put forward, ask them, "
         "or reach out to a batchmate or alumnus listed here.")