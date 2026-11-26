"""Companies ranked for the student. Selecting one shows why, the trend and who is there."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import company_ranking, crust, current_student, role_ranking

import pandas as pd
import streamlit as st
from sqlalchemy import insert, select

from placecom import pipeline, ui
from placecom.db import alumni, companies, engine, hiring_snapshots
from placecom.roles import cohort_entries, student_families

PARTS = {"role_demand_pts": "postings for these roles",
         "role_focus_pts": "how much of its hiring is in these roles",
         "industry_fit_pts": "fit with the student's industries",
         "activity_pts": "overall hiring activity"}

sid, rec = current_student()
profile = rec["profile"]
first = ui.first_name(profile["full_name"])
entries = cohort_entries()
families = student_families(sid)


def label(key: str) -> str:
    if key in entries:
        term, domain = entries[key]
        return f"{term} in {domain}" if domain else term
    return key.replace("_", " ")


st.title("Companies")
try:
    ranked = company_ranking(sid, profile)
except ValueError as e:
    ui.empty(str(e))
    st.stop()
ui.quiet(f"Ranked for {first} from current hiring for their target roles. "
         "Select a company to see why it ranks where it does.")

f1, f2 = st.columns([2, 1])
query = f1.text_input("Search", placeholder="Search companies", label_visibility="collapsed")
sectors = ["All sectors"] + sorted(ranked["group"].dropna().unique())
sector = f2.selectbox("Sector", sectors, label_visibility="collapsed")
view = ranked
if query:
    view = view[view["company"].str.contains(query, case=False, na=False)]
if sector != "All sectors":
    view = view[view["group"] == sector]
view = view.reset_index(drop=True)


def detail(row) -> None:
    cid = int(row["company_id"])
    rank = int(ranked.index[ranked["company_id"] == cid][0]) + 1
    st.subheader(row["company"])
    parts = sorted(((float(row[k]), v) for k, v in PARTS.items() if k in row.index),
                   reverse=True)
    ui.prose(f"Ranked {rank} of {len(ranked)} for {ui.esc(first)}. Most of its score comes "
             f"from {ui.esc(parts[0][1])}, then {ui.esc(parts[1][1])}.", "quiet")

    rows = [[ui.esc(label(f)), str(int(row[f"n_{f}"]))]
            for f in families if f"n_{f}" in row.index]
    if rows:
        ui.ledger(rows, "1fr 6rem", header=["Role", "Last 30 days"])

    with engine.connect() as conn:
        hist = pd.read_sql(select(hiring_snapshots.c.checked_on, hiring_snapshots.c.role_family,
                                  hiring_snapshots.c.postings)
                           .where(hiring_snapshots.c.company_id == cid,
                                  hiring_snapshots.c.role_family.in_(families)), conn)
        people = pd.read_sql(select(alumni.c.full_name, alumni.c.current_title)
                             .where(alumni.c.company_id == cid), conn)
    if hist["checked_on"].nunique() >= 2:
        chart = (hist.assign(role=hist["role_family"].map(label))
                 .pivot_table(index="checked_on", columns="role", values="postings",
                              aggfunc="first"))
        st.line_chart(chart, height=180)
    else:
        ui.quiet("One day of counts so far; the trend appears after a second day.")

    st.markdown("**Open roles here**")
    jobs = role_ranking(sid, profile)
    here = jobs[jobs["company_id"] == cid].drop_duplicates("title") if not jobs.empty else jobs
    if here.empty:
        ui.quiet("No stored roles here for this student yet.")
    for r in here.head(5).itertuples():
        st.markdown(f"[{r.title}]({r.url})" if isinstance(r.url, str) else r.title)

    st.markdown("**People**")
    owner = pipeline.ownership_map().get(cid)
    ui.quiet((f"Placecom owner: {owner}. " if owner else "No placecom owner yet. ")
             + (f"{len(people)} MDI alumni found here." if len(people)
                else "No MDI alumni found here yet."))
    if len(people):
        st.dataframe(people.rename(columns={"full_name": "Name", "current_title": "Title"}),
                     hide_index=True, width="stretch")


left, right = st.columns([3, 2], gap="large")
with left:
    event = st.dataframe(
        view[["company", "group", "score", "relevant", "share_pct"]],
        width="stretch", hide_index=True, height=560, on_select="rerun",
        selection_mode="single-row", key=f"companies-{sid}",
        column_config={
            "company": "Company", "group": "Sector",
            "score": st.column_config.ProgressColumn("Score", min_value=0, max_value=100,
                                                     format="%.0f"),
            "relevant": st.column_config.NumberColumn("Postings for these roles"),
            "share_pct": st.column_config.NumberColumn("Share of its hiring", format="%.1f%%")})
with right:
    picked = event.selection.rows
    if picked:
        detail(view.iloc[picked[0]])
    else:
        ui.empty("Select a company to see why it ranks here, its hiring over time, its open "
                 "roles and the people there.")

with st.expander("Track another company"):
    ui.quiet("Looks the company up by its website and adds it to the hourly counts. "
             "The lookup uses about 0.2 credits.")
    t1, t2, t3 = st.columns([2, 1, 1])
    site = t1.text_input("Website", placeholder="example.com", label_visibility="collapsed")
    group = t2.selectbox("Sector", ["consulting", "bfsi", "fintech", "tech_media", "ecommerce",
                                    "fmcg", "pharma_health", "conglomerate", "other"],
                         label_visibility="collapsed")
    if t3.button("Look up") and site.strip():
        try:
            st.session_state["lookup"] = crust().identify([site.strip().lower()]).get(
                site.strip().lower(), [])
            st.session_state["lookup_site"], st.session_state["lookup_group"] = site, group
        except Exception as e:
            st.error(f"Lookup failed: {e}")
    found = st.session_state.get("lookup")
    if found == []:
        ui.quiet("No company found for that website.")
    for m in found or []:
        c1, c2 = st.columns([4, 1])
        c1.write(f"{m['name']}, {m.get('headcount_range') or 'size unknown'}")
        if c2.button("Add", key=f"add-{m['crustdata_company_id']}"):
            with engine.begin() as conn:
                if not conn.execute(select(companies.c.company_id).where(
                        companies.c.company_id == m["crustdata_company_id"])).first():
                    conn.execute(insert(companies).values(
                        company_id=m["crustdata_company_id"], name=m["name"],
                        domain=st.session_state["lookup_site"].strip().lower(),
                        grp=st.session_state["lookup_group"]))
            st.session_state.pop("lookup", None)
            st.toast(f"Added {m['name']}. It's counted at the next hourly check.")
            st.rerun()
