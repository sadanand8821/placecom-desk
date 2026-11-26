from pathlib import Path

APP = Path(__file__).resolve().parents[1] / "app" / "dashboard.py"
lines = APP.read_text().splitlines(keepends=True)

start = next((i for i, l in enumerate(lines) if "Why the top roles fit" in l), None)
end = next((i for i, l in enumerate(lines) if l.startswith('elif page == "Company detail"')), None)
if start is None or end is None or end <= start:
    raise SystemExit("Could not find the block to replace. Nothing changed.")

NEW = '''    st.subheader("Prepare for a role")
    if view.empty:
        st.caption("No roles match the current filters.")
    else:
        picks = {f"{r['title']} — {r['company']} ({r['score']:.0f})": r
                 for _, r in view.head(40).iterrows()}
        label = st.selectbox("Role", list(picks), key="prep-pick")
        chosen_job = picks[label]

        if "job_id" in chosen_job:
            job_id = int(chosen_job["job_id"])
        else:
            same = jobs[(jobs["company"] == chosen_job["company"]) &
                        (jobs["title"] == chosen_job["title"])]
            job_id = int(same.iloc[0]["job_id"])

        saved_brief = prep_agent.cached(job_id, student_id)
        c1, c2 = st.columns([1, 3])
        with c1:
            use_search = st.checkbox("Research online", value=True, key="prep-search")
            go = st.button("Build brief" if not saved_brief else "Rebuild", key="prep-go")
        if saved_brief:
            c2.caption(f"Brief created {saved_brief['created_at']:%d %b %H:%M}")

        if go:
            with st.spinner("Researching and writing the brief..."):
                try:
                    saved_brief = prep_agent.build(job_id, student_id, profile,
                                                   use_search=use_search)
                except Exception as e:
                    st.error(f"{type(e).__name__}: {e}")
                    saved_brief = None

        if saved_brief:
            b = saved_brief["brief"]
            st.info(b["fit_summary"])

            st.markdown("**Lead with**")
            for s in b["strengths_to_lead_with"]:
                st.markdown(f"- {s}")

            st.markdown("**What the role needs**")
            icons = {"have": "OK", "partial": "PART", "gap": "GAP"}
            st.dataframe(
                pd.DataFrame([{"": icons.get(r["status"], ""),
                               "Requirement": r["requirement"],
                               "Where you stand": r["evidence"]}
                              for r in b["requirements"]]),
                use_container_width=True, hide_index=True)

            st.markdown("**Study plan**")
            total = sum(i["hours"] for i in b["study_plan"])
            st.caption(f"About {total} hours in total.")
            for i in b["study_plan"]:
                with st.expander(f"{i['topic']} - {i['hours']}h"):
                    st.write(f"**Why:** {i['why']}")
                    st.write(f"**How:** {i['how']}")

            st.markdown("**Likely questions**")
            for q in b["likely_questions"]:
                with st.expander(q["question"]):
                    st.write(q["angle"])

            st.markdown("**The process**")
            st.write(b["process_notes"])

            with st.expander("Raw research notes"):
                st.write(saved_brief["research"])

'''

APP.write_text("".join(lines[:start]) + NEW + "".join(lines[end:]))
print("Replaced lines", start + 1, "to", end)
