"""My plan: who the student is and the roles they target."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import company_ranking, current_student, demand_for, demand_label, role_ranking

import pandas as pd
import streamlit as st

from placecom import ui
from placecom.activity import Run
from placecom.agents import role_advisor
from placecom.clients import get_llm
from placecom.roles import domain_mode, domain_phrase, normalise_title

MODES = {"Auto": None, "Required": "required", "Preferred": "preferred"}
LABELS = {v: k for k, v in MODES.items()}
RESULT = {"required": "Required", "preferred": "Preferred", None: "Broad"}

sid, rec = current_student()
profile = rec["profile"]


def describe(title: str, override=None):
    term = normalise_title(title)
    if not term:
        return None, "Not searched", ("Too generic to search. Add the function, for example "
                                      "'Program Manager, Public Health'.")
    mode, reason = domain_mode(title, profile, override)
    return term, RESULT[mode], reason


def refresh_rankings():
    company_ranking.clear()
    role_ranking.clear()


st.title(profile["full_name"])
ui.prose(ui.esc(profile.get("headline", "")))
months = int(profile.get("total_experience_months") or 0)
ui.quiet(f"{months // 12} years and {months % 12} months of experience, mainly in "
         f"{profile.get('primary_function', 'an unrecorded function')}.")

# ---------- target roles ----------
st.header("Target roles")
ui.quiet("These titles decide every search. A domain after a comma or dash is either "
         "required, which limits searches to postings that mention it, or preferred, which "
         "only raises scores. Auto decides from the profile.")

roles = role_advisor.get_roles(sid)
demand = st.session_state.setdefault(f"demand-{sid}", {})

if not roles:
    ui.empty("No target roles yet. Add one below, or ask for suggestions.")
else:
    table = []
    for r in roles:
        term, result, _ = describe(r["title"], r.get("domain_mode"))
        table.append({"Title": r["title"], "Searched as": term or "\u2014",
                      "Domain": domain_phrase(r["title"]) or "\u2014",
                      "Mode": LABELS.get(r.get("domain_mode"), "Auto"), "Result": result,
                      "Postings in India, 90 days": demand_label(demand.get(r["title"])),
                      "Remove": False})
    edited = st.data_editor(
        pd.DataFrame(table), key=f"roles-{sid}", width="stretch", hide_index=True,
        num_rows="fixed",
        disabled=["Searched as", "Domain", "Result", "Postings in India, 90 days"],
        column_config={
            "Title": st.column_config.TextColumn(width="large"),
            "Mode": st.column_config.SelectboxColumn(
                options=list(MODES), help="Only matters for titles with a domain."),
            "Remove": st.column_config.CheckboxColumn()})

    b1, b2, _ = st.columns([1, 1, 3])
    if b1.button("Save changes", type="primary"):
        new = []
        for orig, row in zip(roles, edited.to_dict("records")):
            title = " ".join(str(row["Title"]).split())
            if row["Remove"] or not title:
                continue
            item = {"title": title, "why": orig.get("why", ""),
                    "readiness": orig.get("readiness", "stretch")}
            if MODES[row["Mode"]]:
                item["domain_mode"] = MODES[row["Mode"]]
            new.append(item)
        role_advisor.save_roles(sid, new)
        refresh_rankings()
        st.toast("Saved. New search terms are counted at the next hourly check.")
        st.rerun()
    if b2.button("Check demand", help="Free. A few seconds per title."):
        with st.spinner("Checking postings in India"):
            for r in roles:
                demand[r["title"]] = demand_for(r["title"])
        st.rerun()

    with st.expander("Why each domain is required or preferred"):
        for r in roles:
            _, result, reason = describe(r["title"], r.get("domain_mode"))
            st.markdown(f"**{r['title']}**: {reason}")

# ---------- add a role ----------
st.subheader("Add a role")
key = f"new-{sid}"
new_title = st.text_input("Title", placeholder="Program Manager, Public Health", key=key)
if new_title.strip():
    term, result, reason = describe(new_title)
    ui.quiet(f"Searched as '{term}'. {result}: {reason}" if term else reason)
    a1, a2, a3 = st.columns([1, 1, 2])
    readiness = a3.selectbox("Readiness", ["ready_now", "stretch", "after_mba"], index=1,
                             format_func=lambda s: s.replace("_", " ").capitalize(),
                             label_visibility="collapsed")
    if a1.button("Check demand", key="new-check"):
        ui.quiet(f"Postings in India over 90 days: "
                 f"{demand_label(demand_for(new_title)) or 'none'}.")
    if a2.button("Add role", type="primary", disabled=not term):
        role_advisor.add_role(sid, new_title.strip(), readiness)
        refresh_rankings()
        st.session_state.pop(key, None)
        st.toast(f"Added {new_title.strip()}.")
        st.rerun()

# ---------- suggestions ----------
st.subheader("Suggestions")
ui.quiet("Asks the model for titles that suit this profile, keeping the pre-MBA domain. "
         "The cheap model is enough for this.")
s1, s2 = st.columns([1, 3])
model = s2.radio("Model", ["cheap", "full"], horizontal=True, label_visibility="collapsed",
                 key="suggest-model")
if s1.button("Suggest roles"):
    run = Run("roles", mode=model, llm_calls=3, tokens=25000)
    try:
        with st.spinner("Asking the model"):
            with run.step("role_advisor", "student", sid) as note:
                ideas = role_advisor.suggest(profile, llm=get_llm(run.budget),
                                             existing=[r["title"] for r in roles])
                note["message"] = f"Suggested {len(ideas)} titles."
        st.session_state[f"ideas-{sid}"] = ideas
    except Exception as e:
        st.error(f"No suggestions this time: {e}")
    finally:
        run.finish()

ideas = st.session_state.get(f"ideas-{sid}", [])
for i, idea in enumerate(ideas):
    term, result, _ = describe(idea["title"])
    k1, k2 = st.columns([6, 1])
    k1.markdown(f"**{idea['title']}**  \n{idea['why']}")
    k1.caption(f"Searched as '{term}', {result.lower()}." if term else "Too generic to search.")
    if k2.button("Keep", key=f"keep-{sid}-{i}", disabled=not term):
        role_advisor.add_role(sid, idea["title"], idea["readiness"], idea["why"])
        st.session_state[f"ideas-{sid}"] = [x for x in ideas if x["title"] != idea["title"]]
        refresh_rankings()
        st.rerun()

# ---------- documents ----------
if rec.get("conflicts"):
    st.header("Things to fix in the documents")
    for c in rec["conflicts"]:
        with st.expander(c["field"]):
            st.markdown(f"**Resume:** {c['resume_says']}  \n**One-pager:** {c['onepager_says']}")
            st.caption(c["note"])

st.header("Background")
rows = [[(ui.esc(r["title"]), "strong"), ui.esc(r["company"]),
         (ui.esc(f"{r['start']} to {r.get('end') or 'present'}"), "soft")]
        for r in profile.get("roles", [])]
if rows:
    ui.ledger(rows, "2fr 1.6fr 1.2fr")
skills = ", ".join(s["name"] for s in profile.get("skills", []))
ui.quiet(f"Skills: {skills}." if skills else "No skills recorded.")
