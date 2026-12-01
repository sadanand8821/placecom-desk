"""My plan: who the student is, the roles they target, and what to fix."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import company_ranking, current_student, demand_for, role_ranking

import streamlit as st

from placecom import ui
from placecom import ui_rows as rows
from placecom.activity import Run
from placecom.agents import role_advisor
from placecom.clients import get_llm
from placecom.roles import domain_mode, domain_phrase, normalise_title

MODES = {"Auto": None, "Required": "required", "Preferred": "preferred"}
LABELS = {v: k for k, v in MODES.items()}
RESULT = {"required": "Required", "preferred": "Preferred", None: "Broad"}
READY = {"ready_now": "Ready now", "stretch": "Stretch", "after_mba": "After the MBA"}

sid, rec = current_student()
profile = rec["profile"]
first = ui.first_name(profile["full_name"])
demand = st.session_state.setdefault(f"demand-{sid}", {})


def describe(title: str, override=None):
    term = normalise_title(title)
    if not term:
        return None, "Not searched", ("Too generic to search. Add the function, for example "
                                      "'Program Manager, Public Health'.")
    mode, reason = domain_mode(title, profile, override)
    return term, RESULT[mode], reason


def refresh() -> None:
    company_ranking.clear()
    role_ranking.clear()


def demand_count(title: str):
    d = demand.get(title)
    if not d or not d.get("term"):
        return None
    return d["domain_postings"] if d["domain"] else d["postings"]


def rule() -> None:
    st.markdown('<div class="rw-rule"></div>', unsafe_allow_html=True)


def static_row(left: str, main: str, facts: str = "") -> None:
    a, b, c = st.columns([0.85, 5.6, 1.6], vertical_alignment="center")
    a.markdown(left, unsafe_allow_html=True)
    b.markdown(main, unsafe_allow_html=True)
    if facts:
        c.markdown(facts, unsafe_allow_html=True)
    rule()


def save_role(i: int, title: str, mode_label: str, readiness: str) -> None:
    roles = role_advisor.get_roles(sid)
    item = {"title": " ".join(title.split()), "why": roles[i].get("why", ""), "readiness": readiness}
    if MODES[mode_label]:
        item["domain_mode"] = MODES[mode_label]
    roles[i] = item
    role_advisor.save_roles(sid, roles)
    refresh()
    st.toast("Saved. New search terms are counted at the next hourly check.")


def role_row(i: int, r: dict) -> None:
    term, result, reason = describe(r["title"], r.get("domain_mode"))
    n = demand_count(r["title"])
    if not term:
        left = rows.date_block("\u2014", "not searched", "soft")
    elif n is None:
        left = rows.date_block("?", "not checked", "soft")
    else:
        left = rows.date_block(f"{n:,}", "postings, 90 days", "urgent" if n == 0 else "")
    tags = [(result, "good" if result == "Required" else "warn" if result == "Not searched" else "")]
    dom = domain_phrase(r["title"])
    if dom and term:
        tags.append((f"in {dom}", "soft"))
    tags.append((READY.get(r.get("readiness"), "Stretch"), "soft"))
    where = f"Searched as \u2018{term}\u2019" if term else "Too generic to search"
    a, b, c = st.columns([0.85, 6.0, 1.15], vertical_alignment="center")
    a.markdown(left, unsafe_allow_html=True)
    b.markdown(rows.main_block(r["title"], where, tags), unsafe_allow_html=True)
    with c.popover("Edit"):
        st.caption(reason)
        new_title = st.text_input("Title", value=r["title"], key=f"pl-t-{sid}-{i}")
        current = LABELS.get(r.get("domain_mode"), "Auto")
        mode = st.radio("Domain", list(MODES), index=list(MODES).index(current), horizontal=True,
                        key=f"pl-m-{sid}-{i}", help="Only matters for titles with a domain.")
        ready_now = r.get("readiness") if r.get("readiness") in READY else "stretch"
        readiness = st.selectbox("Readiness", list(READY), index=list(READY).index(ready_now),
                                 format_func=READY.get, key=f"pl-r-{sid}-{i}")
        s1, s2 = st.columns(2)
        if s1.button("Save", type="primary", key=f"pl-save-{sid}-{i}",
                     disabled=not new_title.strip()):
            save_role(i, new_title, mode, readiness)
            st.rerun()
        if s2.button("Remove", key=f"pl-rm-{sid}-{i}"):
            role_advisor.remove_role(sid, r["title"])
            refresh()
            st.rerun()
    rule()


rows.inject()

# ---------- who they are ----------
st.title(profile["full_name"])
ui.prose(ui.esc(profile.get("headline", "")))
months = int(profile.get("total_experience_months") or 0)
ui.quiet(f"{months // 12} years and {months % 12} months of experience, mainly in "
         f"{profile.get('primary_function', 'an unrecorded function')}.")
if profile.get("industries"):
    ui.chips(profile["industries"], "domain")

# ---------- target roles ----------
st.header("Target roles")
roles = role_advisor.get_roles(sid)
if roles:
    described = [describe(r["title"], r.get("domain_mode")) for r in roles]
    searched = sum(1 for t, _, _ in described if t)
    required = sum(1 for _, res, _ in described if res == "Required")
    sentence = (f"{len(roles)} target roles. {searched} are searched, and {required} "
                f"{'limits' if required == 1 else 'limit'} searches to their domain.")
    dead = [r["title"] for r in roles if demand_count(r["title"]) == 0]
    if dead:
        sentence += (f" {len(dead)} {'has' if len(dead) == 1 else 'have'} no postings in India "
                     "in the last 90 days, so a different title would find more.")
    ui.prose(sentence, "quiet")

c1, c2, _ = st.columns([1.3, 1.4, 4])
if c1.button("Check demand", icon=":material/query_stats:", disabled=not roles,
             help="Free. Counts postings in India over 90 days for each title."):
    with st.spinner("Checking postings in India"):
        for r in roles:
            demand[r["title"]] = demand_for(r["title"])
    st.rerun()
with c2.popover("Suggest roles", icon=":material/auto_awesome:"):
    st.caption("Asks the model for titles that suit this profile, keeping the pre-MBA domain.")
    model = st.radio("Model", ["cheap", "full"], horizontal=True, key="pl-model")
    if st.button("Suggest", type="primary", key="pl-suggest"):
        run = Run("roles", mode=model, llm_calls=3, tokens=25000)
        try:
            with st.spinner("Asking the model"):
                with run.step("role_advisor", "student", sid) as note:
                    ideas = role_advisor.suggest(profile, llm=get_llm(run.budget),
                                                 existing=[r["title"] for r in roles])
                    note["message"] = f"Suggested {len(ideas)} titles."
            st.session_state[f"ideas-{sid}"] = ideas
        except Exception as e:
            st.error(f"No suggestions this time: {ui.clean(e)}")
        finally:
            run.finish()
        st.rerun()

if not roles:
    ui.empty("No target roles yet. Add one below, or ask for suggestions.")
for i, r in enumerate(roles):
    role_row(i, r)

# ---------- add a role ----------
st.subheader("Add a role")
key = f"new-{sid}"
new_title = st.text_input("Title", placeholder="Program Manager, Public Health", key=key,
                          label_visibility="collapsed")
if new_title.strip():
    term, result, reason = describe(new_title)
    ui.quiet(f"Searched as \u2018{term}\u2019. {result}: {reason}" if term else reason)
    a1, a2, a3 = st.columns([1, 1, 2])
    readiness = a3.selectbox("Readiness", list(READY), index=1, format_func=READY.get,
                             label_visibility="collapsed", key=f"new-ready-{sid}")
    if a1.button("Check demand", key="new-check"):
        d = demand_for(new_title)
        demand[new_title] = d
        n = demand_count(new_title)
        ui.quiet(f"Postings in India over 90 days: {n:,}." if n is not None else "Too generic to count.")
    if a2.button("Add role", type="primary", disabled=not term):
        role_advisor.add_role(sid, new_title.strip(), readiness)
        refresh()
        st.session_state.pop(key, None)
        st.toast(f"Added {new_title.strip()}.")
        st.rerun()

# ---------- suggested by the placecom ----------
from placecom import cohort as cohort_store
from_placecom = cohort_store.pending_for(sid)
if from_placecom:
    rows.group("Suggested by the placecom", f"{len(from_placecom)} to consider")


    def take(sug: dict) -> None:
        role_advisor.add_role(sid, sug["title"], "stretch", sug["why"] or "Suggested by the placecom.")
        cohort_store.resolve(sug["id"], "kept")
        refresh()


    def drop(sug: dict) -> None:
        cohort_store.resolve(sug["id"], "dismissed")


    for n, sug in enumerate(from_placecom):
        term, result, _ = describe(sug["title"])
        a, b, c, d = st.columns([0.85, 5.3, 1.0, 1.0], vertical_alignment="center")
        a.markdown(rows.date_block("+", "placecom", "soft"), unsafe_allow_html=True)
        b.markdown(rows.main_block(sug["title"], ui.clean(sug["why"]) or f"From {sug['from_member']}",
                                   [(result, "good" if result == "Required" else "warn" if result == "Not searched" else ""),
                                    (f"From {sug['from_member']}", "soft")]), unsafe_allow_html=True)
        c.button("Keep", key=f"pc-keep-{sug['id']}", on_click=take, args=(sug,), type="primary", width="stretch")
        d.button("Dismiss", key=f"pc-drop-{sug['id']}", on_click=drop, args=(sug,), width="stretch")
        rule()

# ---------- suggestions ----------
ideas = st.session_state.get(f"ideas-{sid}", [])
if ideas:
    rows.group("Suggestions", f"{len(ideas)} from the model")


    def keep(idea: dict) -> None:
        role_advisor.add_role(sid, idea["title"], idea["readiness"], idea["why"])
        st.session_state[f"ideas-{sid}"] = [x for x in ideas if x["title"] != idea["title"]]
        refresh()


    for n, idea in enumerate(ideas):
        term, result, _ = describe(idea["title"])
        tags = [(result, "good" if result == "Required" else "warn" if result == "Not searched" else ""),
                (READY.get(idea.get("readiness"), "Stretch"), "soft")]
        rows.row(rows.date_block("+", "suggested", "soft"),
                 rows.main_block(idea["title"], ui.clean(idea.get("why")), tags),
                 rows.facts_block([ui.esc(f"Searched as \u2018{term}\u2019") if term else "Too generic"]),
                 "Keep", f"keep-{sid}-{n}", keep, (idea,), primary=bool(term))

# ---------- things to fix ----------
if rec.get("conflicts"):
    st.header("Things to fix in the documents")
    ui.quiet("Where the resume and the one-pager disagree. Recruiters notice these.")
    for c in rec["conflicts"]:
        static_row(rows.date_block("!", "conflict", "urgent"),
                   rows.main_block(c["field"], ui.clean(c["note"]), []),
                   rows.facts_block([f"<b>Resume:</b> {ui.esc(ui.clean(c['resume_says']))}",
                                     f"<b>One-pager:</b> {ui.esc(ui.clean(c['onepager_says']))}"]))

# ---------- background ----------
st.header("Background")
for role in profile.get("roles", []):
    start = str(role.get("start") or "")
    static_row(rows.date_block(start[:4] or "\u2014", "from", "soft"),
               rows.main_block(role["title"], ui.clean(role.get("company")), []),
               rows.facts_block([ui.esc(f"{start} to {role.get('end') or 'present'}")]))
skills = [s["name"] for s in profile.get("skills", [])]
if skills:
    st.caption("Skills")
    ui.chips(skills)
