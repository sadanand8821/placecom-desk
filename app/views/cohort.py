"""Cohort: who is in the batch, what they target, and where coverage is thin."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import launch

import pandas as pd
import streamlit as st
from sqlalchemy import func, select

from placecom import students, ui
from placecom.db import engine, hiring_snapshots
from placecom.roles import overview


@st.cache_data(ttl=120, show_spinner=False)
def load():
    roster = students.listing()
    records = {sid: students.get(sid) for sid in roster["student_id"]}
    with engine.connect() as conn:
        day = conn.execute(select(func.max(hiring_snapshots.c.checked_on))).scalar()
        cov = pd.DataFrame(columns=["role_family", "companies", "postings"])
        if day is not None:
            cov = pd.read_sql(
                select(hiring_snapshots.c.role_family, func.count().label("companies"),
                       func.sum(hiring_snapshots.c.postings).label("postings"))
                .where(hiring_snapshots.c.checked_on == day, hiring_snapshots.c.postings > 0)
                .group_by(hiring_snapshots.c.role_family), conn)
    return roster, records, overview(), cov


roster, records, ov, cov = load()
st.title("Cohort")
if roster.empty:
    ui.empty("No students yet. Add them with the import below.")
coverage = {k: int(v) for k, v in zip(cov["role_family"], cov["companies"])}
postings = {k: int(v or 0) for k, v in zip(cov["role_family"], cov["postings"])}
keys = list(ov["key"].unique()) if not ov.empty else []
thin = [k for k in keys if coverage.get(k, 0) == 0]

if not roster.empty:
    largest = roster["primary_function"].value_counts().idxmax()
    ui.prose(f"{len(roster)} {'student' if len(roster) == 1 else 'students'}; the largest group "
             f"works in {ui.esc(largest)}. Of their {len(keys)} search terms, "
             f"{len(keys) - len(thin)} have postings at tracked companies and {len(thin)} "
             f"had none in the last 30 days.", "quiet")

    # ---------- students ----------
    rows = []
    for r in roster.itertuples():
        rec = records[r.student_id]
        fams = ov.loc[ov["student_id"] == r.student_id, "key"].tolist() if not ov.empty else []
        covered = sum(1 for k in fams if coverage.get(k, 0) > 0)
        rows.append({"student_id": r.student_id, "name": r.full_name,
                     "function": r.primary_function,
                     "years": round((r.total_experience_months or 0) / 12, 1),
                     "roles": len(rec["role_detail"]),
                     "covered": f"{covered} of {len(fams)}",
                     "conflicts": len(rec["conflicts"])})
    table = pd.DataFrame(rows)
    left, right = st.columns([3, 2], gap="large")
    with left:
        event = st.dataframe(
            table[["name", "function", "years", "roles", "covered", "conflicts"]],
            width="stretch", hide_index=True, on_select="rerun", selection_mode="single-row",
            key="cohort-table",
            column_config={"name": "Student", "function": "Function", "years": "Years",
                           "roles": "Target roles", "covered": "Terms with postings",
                           "conflicts": "Document conflicts"})
    with right:
        picked = event.selection.rows
        if not picked:
            ui.empty("Select a student to see which of their search terms have postings.")
        else:
            row = table.iloc[picked[0]]
            st.subheader(row["name"])
            mine = ov[ov["student_id"] == row["student_id"]]
            lines = [[(ui.esc(t.term), "strong wrap"),
                      (str(coverage.get(t.key, 0)), "late" if coverage.get(t.key, 0) == 0 else ""),
                      str(postings.get(t.key, 0))] for t in mine.itertuples()]
            if lines:
                ui.ledger(lines, "2fr 5.5rem 5rem", header=["Term", "Companies", "Postings"])
            if st.button("Open their plan", type="primary"):
                st.session_state["student_id"] = row["student_id"]
                st.switch_page("views/plan.py")

    # ---------- functions ----------
    st.header("Functions")
    mix = roster["primary_function"].value_counts()
    ui.ledger([[ui.esc(fn), str(n), (ui.bar(n / mix.max()), "opt")] for fn, n in mix.items()],
              "1.6fr 3rem 2fr")

    # ---------- search terms ----------
    st.header("Search terms")
    ui.quiet("Every term the cohort searches, thinnest first. A term with no postings needs a "
             "different title, or more companies tracked.")
    if not ov.empty:
        terms = (ov.groupby("key")
                 .agg(term=("term", "first"),
                      who=("student", lambda s: ", ".join(sorted({ui.first_name(x) for x in s}))))
                 .reset_index())
        terms["companies"] = terms["key"].map(lambda k: coverage.get(k, 0))
        terms["postings"] = terms["key"].map(lambda k: postings.get(k, 0))
        terms = terms.sort_values(["companies", "postings"])
        ui.ledger([[(ui.esc(t.term), "strong"), (ui.esc(t.who), "soft opt"),
                    (str(t.companies), "late" if t.companies == 0 else ""), str(t.postings)]
                   for t in terms.itertuples()],
                  "2fr 1.4fr 6rem 6rem", header=["Term", "Wanted by", "Companies", "Postings"])

with st.expander("Add students"):
    ui.quiet("Put each student's resume and one-pager in a folder named like "
             "39BM38_firstname_lastname inside data/students, then start the import. It builds "
             "a profile for each new student with the model, about 10,000 tokens each, and "
             "skips students already imported.")
    if st.button("Import new students"):
        launch(["scripts/import_students.py"], "import")
        load.clear()
