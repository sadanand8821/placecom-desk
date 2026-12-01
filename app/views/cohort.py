"""Cohort: the batch board for coordinators. Who is ready, who needs help, where students
compete for the same scarce roles, and who coordinates whom."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import batch_readiness, demand_for, launch

import altair as alt
import pandas as pd
import streamlit as st

from placecom import cohort, pipeline, shortlist, ui
from sqlalchemy import select
from placecom.db import companies, engine
from placecom import ui_rows as rows
from placecom.activity import Run
from placecom.clients import get_crustdata, get_llm

STATUS = {"risk": ("At risk", "warn"), "attention": ("Needs attention", ""), "ready": ("Ready", "good")}
QUADRANTS = ["Crowded", "Busy", "Open ground", "Niche"]
QUADRANT_COLOURS = ["#B3412E", "#15233A", "#1E7A4C", "#8A97A8"]


def load():
    return batch_readiness()


def refresh() -> None:
    batch_readiness.clear()   # shared with Today and My day, so they see changes too


rows.inject()
st.title("Cohort")
df = load()
if df.empty:
    ui.empty("No students yet. Put their folders in data/students and import them below.")

members = pipeline.member_list()
names = list(members["name"]) if not members.empty else []
member_ids = dict(zip(members["name"], members["member_id"])) if names else {}
me = st.session_state.get("member") if st.session_state.get("member_locked") else None

scopes = (["My students"] if me else []) + ["Everyone"] + names + ["Unassigned"]
scope = st.selectbox("Showing", scopes, key="cohort-scope", label_visibility="collapsed")
if df.empty:
    scoped = df
elif scope == "My students":
    scoped = df[df["coordinator"] == me]
elif scope == "Unassigned":
    scoped = df[df["coordinator"].isna()]
elif scope in names:
    scoped = df[df["coordinator"] == scope]
else:
    scoped = df

if not scoped.empty:
    n = {k: int((scoped["status"] == k).sum()) for k in STATUS}
    who = "students" if scope in ("Everyone", "Unassigned") else f"students in {scope if scope != 'My students' else 'your'} group".replace("in your", "in your")
    ui.prose(f"{len(scoped)} {who}. {n['ready']} ready, {n['attention']} "
             f"{'needs' if n['attention'] == 1 else 'need'} attention and {n['risk']} at risk.")
    ui.meter([(n["ready"], "have"), (n["attention"], "partial"), (n["risk"], "gap")])
with st.expander("How readiness is judged"):
    ui.quiet("At risk: none of their titles has postings at tracked companies, or fewer than 5 "
             "open roles match them. Needs attention: fewer than 3 titles with postings, fewer than "
             "20 matching roles, a title with no postings or too generic to search, 3 or more "
             "document conflicts, or not set up yet. Ready: none of these. Postings come from the "
             "latest hourly count; matching roles include Crustdata and Adzuna.")

students_tab, map_tab, short_tab, todo_tab, coord_tab = st.tabs(
    ["Students", "Demand map", "Shortlisted", "To do", "Coordinators"])
from placecom.agents.contact_brief import CAMPUS_THRESHOLD as CAMPUS

# ---------- students ----------
with students_tab:
    if scoped.empty:
        ui.empty("No students in this view.")
    else:
        c1, c2 = st.columns([2.5, 3], vertical_alignment="center")
        query = c1.text_input("Search", placeholder="Search students", label_visibility="collapsed",
                              key="cohort-q")
        counts = {"all": len(scoped), **{k: int((scoped["status"] == k).sum()) for k in STATUS}}
        labels = {"all": "All", **{k: v[0] for k, v in STATUS.items()}}
        with c2:
            pick = (st.segmented_control("Status", list(labels), default="all", key="cohort-status",
                                         format_func=lambda k: f"{labels[k]} ({counts[k]})",
                                         label_visibility="collapsed") or "all")
        view = scoped if pick == "all" else scoped[scoped["status"] == pick]
        if query:
            view = view[view["name"].str.contains(query, case=False, na=False)]
        order = {"risk": 0, "attention": 1, "ready": 2}
        view = view.assign(o=view["status"].map(order)).sort_values(["o", "matching"])
        for i, r in enumerate(view.itertuples()):
            tag_text, tag_cls = STATUS[r.status]
            tags = [(tag_text, tag_cls)]
            for lab in r.labels[:4]:
                tags.append((lab, "warn" if lab in r.dead else ""))
            if len(r.labels) > 4:
                tags.append((f"and {len(r.labels) - 4} more", "soft"))
            where = (f"{r.function}, {r.years:.0f} years. "
                     + (f"Coordinator: {r.coordinator}." if r.coordinator else "No coordinator yet."))
            facts = [ui.esc(x[:1].upper() + x[1:]) for x in r.reasons[:2]]
            if r.top_company:
                facts.append(f"Top company: <b>{ui.esc(r.top_company)}</b>")
            a, b, c, d = st.columns([0.85, 5.0, 2.0, 1.0], vertical_alignment="center")
            a.markdown(rows.date_block(str(r.matching), "matching roles",
                                       "urgent" if r.status == "risk" else ""), unsafe_allow_html=True)
            b.markdown(rows.main_block(r.name, where, tags), unsafe_allow_html=True)
            c.markdown(rows.facts_block(facts), unsafe_allow_html=True)
            if d.button("Open plan", key=f"cohort-open-{r.student_id}-{i}", width="stretch"):
                st.session_state["student_id"] = r.student_id
                st.switch_page("views/plan.py")
            st.markdown('<div class="rw-rule"></div>', unsafe_allow_html=True)

    with st.expander("Add students"):
        ui.quiet("Put each student's resume and one-pager in a folder named like "
                 "39BM12_firstname_lastname inside data/students, then start the import. Each new "
                 "student uses about 10,000 tokens, and is set up automatically within the hour.")
        if st.button("Import new students"):
            launch(["scripts/import_students.py"], "import")
            refresh()

# ---------- demand map ----------
QUAD_CSS = """
<style>
.qd{border-top:3px solid var(--rule);padding-top:.55rem;margin:1.1rem 0 .3rem;}
.qd-crowded{border-color:var(--fall);}
.qd-busy{border-color:var(--ink);}
.qd-open{border-color:var(--rise);}
.qd-niche{border-color:#8A97A8;}
.qd-h{display:flex;align-items:baseline;gap:.5rem;}
.qd-h b{font-family:'Familjen Grotesk','Public Sans',sans-serif;font-size:1.12rem;color:var(--ink);}
.qd-crowded .qd-h b{color:var(--fall);}
.qd-open .qd-h b{color:var(--rise);}
.qd-h span{color:var(--muted);font-size:.9rem;}
.qd-m{color:var(--muted);font-size:.86rem;line-height:1.45;margin:.15rem 0 .45rem;max-width:52ch;}
.qd-row{padding:.4rem 0;}
.qd-t{font-weight:600;color:var(--ink);font-size:.97rem;line-height:1.35;}
.qd-f{color:var(--muted);font-size:.84rem;font-variant-numeric:tabular-nums;margin-top:.1rem;}
.qd-f .dots{color:var(--ink);letter-spacing:.12em;margin-right:.4rem;}
.qd-rule{border-bottom:1px solid var(--rule);}
</style>
"""
QUAD_CELLS = [
    ("Open ground", "open", "Few students, many postings. Worth steering more students here."),
    ("Busy", "busy", "Many students and many postings. Healthy, but keep an eye on it."),
    ("Niche", "niche", "Few students and few postings. Fine for the right person."),
    ("Crowded", "crowded", "Many students chasing few postings. Find more companies, or suggest "
                           "adjacent titles to some of them."),
]


def quad_row(r) -> str:
    dots = "\u25cf" * min(int(r.students), 6) + (f"+{int(r.students) - 6}" if r.students > 6 else "")
    return (f'<div class="qd-row"><div class="qd-t">{ui.esc(r.label)}</div>'
            f'<div class="qd-f"><span class="dots">{dots}</span>{int(r.students)} '
            f'{"student" if r.students == 1 else "students"}, {int(r.postings)} '
            f'{"posting" if r.postings == 1 else "postings"} at {int(r.companies)} '
            f'{"company" if r.companies == 1 else "companies"}</div></div>')


with map_tab:
    ids = None if scoped is df else list(scoped["student_id"])
    d, x_mid, y_mid = cohort.demand_table(ids)
    if d.empty:
        ui.empty("No target roles in this view yet.")
    else:
        st.markdown(QUAD_CSS, unsafe_allow_html=True)
        crowded_n = int((d["quadrant"] == "Crowded").sum())
        ui.prose(f"{len(d)} target roles. {crowded_n} {'is' if crowded_n == 1 else 'are'} crowded. "
                 f"Here, many students means {x_mid:g} or more, and many postings means {y_mid:g} "
                 "or more at tracked companies in the last 30 days.", "quiet")
        grid = [st.columns(2, gap="large"), st.columns(2, gap="large")]
        for (name, slug, meaning), col in zip(QUAD_CELLS, [grid[0][0], grid[0][1], grid[1][0], grid[1][1]]):
            part = d[d["quadrant"] == name]
            part = part.sort_values(["students", "postings"],
                                    ascending=[False, name in ("Crowded", "Niche")])
            with col:
                st.markdown(f'<div class="qd qd-{slug}"><div class="qd-h"><b>{name}</b>'
                            f'<span>{len(part)}</span></div><div class="qd-m">{meaning}</div></div>',
                            unsafe_allow_html=True)
                if part.empty:
                    ui.quiet("None right now.")
                for r in part.itertuples():
                    a, b = st.columns([5, 1.1], vertical_alignment="center")
                    a.markdown(quad_row(r), unsafe_allow_html=True)
                    if b.button("Act", key=f"act-{r.key}", width="stretch",
                                type="primary" if name == "Crowded" else "secondary"):
                        st.session_state["cohort-act-role"] = r.key
                    st.markdown('<div class="qd-rule"></div>', unsafe_allow_html=True)

        st.subheader("Act on a role")
        order = {q: i for i, q in enumerate(["Crowded", "Busy", "Niche", "Open ground"])}
        d = d.assign(o=d["quadrant"].map(order)).sort_values(["o", "students"], ascending=[True, False])
        lookup = d.set_index("key")
        if st.session_state.get("cohort-act-role") not in set(d["key"]):
            st.session_state.pop("cohort-act-role", None)
        key = st.selectbox("Role", list(d["key"]), key="cohort-act-role",
                           format_func=lambda k: f"{lookup.loc[k, 'label']} ({lookup.loc[k, 'quadrant'].lower()})")
        row = lookup.loc[key]
        ui.quiet(f"Wanted by {row['who']}. {int(row['postings'])} postings at {int(row['companies'])} "
                 "tracked companies in the last 30 days.")
        a1, a2, _ = st.columns([1.6, 1.6, 3])
        if a1.button("Suggest adjacent titles", icon=":material/alt_route:",
                     help="Uses the small model, then checks each title's demand for free."):
            run = Run("cohort", mode="cheap", llm_calls=2, tokens=12000)
            try:
                with st.spinner("Finding adjacent titles and checking their demand"):
                    ideas = cohort.adjacent_titles(get_llm(run.budget), row["label"])
                    for it in ideas:
                        dm = demand_for(it["title"])
                        it["demand"] = ((dm["domain_postings"] if dm.get("domain") else dm.get("postings"))
                                        if dm.get("term") else None)
                st.session_state[f"adj-{key}"] = ideas
            except Exception as e:
                st.error(f"No suggestions this time: {ui.clean(e)}")
            finally:
                run.finish()
        if a2.button("Find more companies", icon=":material/travel_explore:",
                     help="Free. Looks for large companies in India posting this title."):
            run = Run("cohort_discovery", mode="full", llm_calls=0, tokens=0, credits=0.0, steps=5)
            try:
                with st.spinner("Looking for companies posting this title"):
                    added, found = cohort.discover_for(get_crustdata(run.budget), key)
                st.toast(f"{found} companies post it; added {len(added)}: "
                         f"{', '.join(added[:5]) or 'none new'}. They're counted at the next hourly check.")
            except Exception as e:
                st.error(f"Discovery didn't finish: {ui.clean(e)}")
            finally:
                run.finish()
        ideas = st.session_state.get(f"adj-{key}", [])
        if ideas:
            chosen = []
            for i, it in enumerate(ideas):
                demand = it.get("demand")
                text = (f"{it['title']} (too generic)" if demand is None
                        else f"{it['title']} ({demand:,} postings in India, 90 days)")
                if st.checkbox(text, value=bool(demand), key=f"adj-pick-{key}-{i}", help=it["why"]):
                    chosen.append(it)
            if st.button(f"Send {len(chosen)} to {int(row['students'])} students", type="primary",
                         disabled=not chosen, key=f"adj-send-{key}"):
                sent = cohort.send_suggestions(list(row["student_ids"]), chosen, me or "the placecom")
                st.toast(f"Sent {sent} suggestions. Students see them on their plan to keep or dismiss.")
                st.session_state.pop(f"adj-{key}", None)

# ---------- to do ----------
with todo_tab:
    if scoped.empty:
        ui.empty("Nothing here.")
    else:
        groups = [
            ("Titles with no postings", [(r.name, ", ".join(r.dead)) for r in scoped.itertuples() if r.dead]),
            ("Titles too generic to search", [(r.name, ", ".join(r.generic)) for r in scoped.itertuples() if r.generic]),
            ("Document conflicts to resolve", [(r.name, f"{r.conflicts} conflicts") for r in scoped.itertuples() if r.conflicts >= 3]),
            ("Not set up yet", [(r.name, "Set up runs automatically within the hour") for r in scoped.itertuples() if not r.set_up]),
            ("No coordinator", [(r.name, "Assign one on the Coordinators tab") for r in scoped.itertuples() if not r.coordinator]),
        ]
        any_items = False
        for heading, items in groups:
            if items:
                any_items = True
                rows.group(heading, f"{len(items)}")
                ui.ledger([[(ui.esc(n), "strong"), (ui.esc(t), "wrap soft")] for n, t in items], "1.2fr 3fr")
        if not any_items:
            ui.empty("Nothing to do: every student in this view is in good shape.")

# ---------- shortlisted companies ----------
with short_tab:
    tot = shortlist.totals()
    if not tot:
        ui.empty("No student has shortlisted a company yet. Students add companies from "
                 "their Companies page.")
    else:
        with engine.connect() as conn:
            co_names = dict(conn.execute(select(companies.c.company_id, companies.c.name)
                                         .where(companies.c.company_id.in_(list(tot)))).all())
        owners = pipeline.ownership_map()
        cl = pipeline.contact_list()
        people = (cl.groupby("company_id").size().to_dict()
                  if not cl.empty and "company_id" in cl.columns else {})
        items = sorted(tot.items(), key=lambda x: (-x[1], co_names.get(x[0], "")))
        enough = [c for c, n in items if n >= CAMPUS]
        gaps = [c for c in enough if not owners.get(int(c))]
        sentence = (f"{len(items)} {'company is' if len(items) == 1 else 'companies are'} on at "
                    f"least one student's shortlist. {len(enough)} "
                    f"{'has' if len(enough) == 1 else 'have'} {CAMPUS} or more students")
        sentence += (f", and {ui.mark(f'{len(gaps)} of those have no placecom owner')}."
                     if gaps else ".")
        ui.prose(sentence)
        ui.quiet("Counts only: which student shortlisted what stays with that student. These "
                 "totals always cover the whole batch, whatever Showing is set to.")
        for i, (cid, n) in enumerate(items[:40]):
            owner = owners.get(int(cid))
            pc = int(people.get(cid, 0))
            tags = [(f"Owner: {owner}", "soft")] if owner else [("No placecom owner", "warn")]
            if n >= CAMPUS:
                tags.insert(0, ("Enough for a campus ask", "good"))
            where = (f"{pc} {'contact' if pc == 1 else 'contacts'} on the Outreach desk."
                     if pc else "No contacts on the Outreach desk yet.")
            a, b, d = st.columns([0.85, 6.0, 1.4], vertical_alignment="center")
            a.markdown(rows.date_block(str(n), "student" if n == 1 else "students",
                                       "urgent" if n >= CAMPUS and not owner else ""),
                       unsafe_allow_html=True)
            b.markdown(rows.main_block(co_names.get(int(cid), f"Company {cid}"), where, tags),
                       unsafe_allow_html=True)
            if d.button("Outreach desk", key=f"sl-out-{cid}-{i}", width="stretch"):
                st.switch_page("views/outreach.py")
            st.markdown('<div class="rw-rule"></div>', unsafe_allow_html=True)
        if len(items) > 40:
            ui.quiet(f"Showing the 40 most shortlisted of {len(items)}.")

# ---------- coordinators ----------
with coord_tab:
    if df.empty:
        ui.empty("No students yet.")
    else:
        stats = []
        for name in names + [None]:
            group = df[df["coordinator"] == name] if name else df[df["coordinator"].isna()]
            if group.empty:
                continue
            k = {s: int((group["status"] == s).sum()) for s in STATUS}
            stats.append([(ui.esc(name or "No coordinator"), "strong"), str(len(group)),
                          str(k["ready"]), str(k["attention"]),
                          (str(k["risk"]), "late" if k["risk"] else "")])
        ui.ledger(stats, "1.6fr 5rem 5rem 7rem 5rem",
                  header=["Coordinator", "Students", "Ready", "Attention", "At risk"])
        st.subheader("Assign students")
        if not names:
            ui.quiet("Add placecom members on the Pipeline page first.")
        else:
            table = df[["student_id", "name", "coordinator"]].assign(
                coordinator=df["coordinator"].fillna("Unassigned"))
            edited = st.data_editor(
                table, key="cohort-assign", hide_index=True, width="stretch",
                column_order=["name", "coordinator"], disabled=["name"],
                column_config={"name": "Student",
                               "coordinator": st.column_config.SelectboxColumn(
                                   "Coordinator", options=["Unassigned"] + names)})
            if st.button("Save assignments", type="primary"):
                changed = 0
                for (_, before), (_, after) in zip(table.iterrows(), edited.iterrows()):
                    if after["coordinator"] != before["coordinator"]:
                        cohort.assign(after["student_id"], member_ids.get(after["coordinator"]))
                        changed += 1
                refresh()
                st.toast(f"Updated {changed} {'assignment' if changed == 1 else 'assignments'}.")
                st.rerun()
