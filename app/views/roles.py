"""Roles ranked for the student. Opening one shows why it fits and a structured brief."""
import re
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import current_student, role_ranking

import pandas as pd
import streamlit as st
from sqlalchemy import select

from placecom import external_jobs, pipeline, progress, ui
from placecom.activity import Run
from placecom.agents import job_matcher, prep_agent
from placecom.clients import get_llm
from placecom.db import alumni, engine, prep_briefs
from placecom.roles import cohort_entries

LEVELS = {"graduate": "Graduate programme", "entry": "Entry", "mid": "Manager",
          "senior": "Senior", "staff": "Leadership", "unknown": "Unclear"}
A_ROLE = {"graduate": "a graduate programme", "entry": "an entry-level role",
          "mid": "a manager-level role", "senior": "a senior role",
          "staff": "a leadership role", "unknown": "a role of unclear level"}
GENERIC = {"and", "the", "for", "with", "applied", "applications", "management",
           "engineering", "data", "analysis", "skills", "development", "execution", "zero"}

sid, rec = current_student()
profile = rec["profile"]
first = ui.first_name(profile["full_name"])
entries = cohort_entries()
FOCUS, VERSION = f"focus-{sid}", f"roles-version-{sid}"


def label(key) -> str:
    if key in entries:
        term, domain = entries[key]
        return f"{term} in {domain}" if domain else term
    return str(key or "").replace("_", " ")


def skills_in(text: str) -> list[str]:
    """The student's own skill names that the description asks for."""
    t = (text or "").lower()
    found = []
    for s in profile.get("skills", []):
        words = [w for w in re.findall(r"[a-z][a-z0-9+#]+", s["name"].lower())
                 if len(w) > 2 and w not in GENERIC]
        if words and any(re.search(rf"(?<![a-z]){re.escape(w)}(?![a-z])", t) for w in words):
            found.append(s["name"])
    return found


def open_role(job_id: int) -> None:
    st.session_state[FOCUS] = int(job_id)


def close_role() -> None:
    st.session_state.pop(FOCUS, None)
    st.session_state[VERSION] = st.session_state.get(VERSION, 0) + 1


def toggle_topic(job_id: int, topic: str, key: str) -> None:
    progress.set_done(sid, job_id, topic, bool(st.session_state.get(key)))


def write_brief(job_id: int, title: str, company: str, research: bool) -> None:
    run = Run("prep", mode="full", llm_calls=4, tokens=40000)
    try:
        with st.spinner("Writing the brief. This takes about half a minute."):
            with run.step("prep_agent", "job", job_id) as note:
                prep_agent.build(job_id, sid, profile, llm=get_llm(run.budget),
                                 use_search=research)
                note["message"] = f"Brief for {title} at {company}."
        run.finish()
        st.rerun()
    except Exception as e:
        run.finish()
        st.error(f"The brief wasn't written: {ui.clean(e)}")


def run_resume_check(job_id: int) -> None:
    from placecom.agents import resume_advisor
    run = Run("resume", mode="full", llm_calls=4, tokens=30000)
    try:
        with st.spinner("Comparing the resume with the posting"):
            with run.step("resume_advisor", "job", job_id) as note:
                a = resume_advisor.build(job_id, sid, get_llm(run.budget))
                note["message"] = f"Resume check: {a['match_pct']}% of the posting's key terms found."
        run.finish()
        st.rerun()
    except Exception as e:
        run.finish()
        st.error(f"The resume check didn't finish: {ui.clean(e)}")


def show_resume(job_id: int) -> None:
    from placecom.agents import resume_advisor
    a = resume_advisor.cached(sid, job_id)
    if not a:
        ui.quiet("Compares the resume with this posting the way applicant tracking systems do: "
                 "which key terms it already has, which are missing, and honest ways to close the gap.")
        if st.button("Check my resume for this role", type="primary", key=f"ats-{job_id}",
                     icon=":material/fact_check:"):
            run_resume_check(job_id)
        return
    found, total = len(a["found"]), len(a["terms"])
    ui.meter([(found, "have"), (total - found, "gap")])
    ui.quiet(f"{found} of {total} key terms from the posting are already in the resume "
             f"({a['match_pct']}%).")
    if a["found"]:
        st.caption("Already there")
        ui.chips(a["found"])
    groups = [("likely", "have", "Add these: the experience is already in the resume"),
              ("maybe", "partial", "Add only if you've genuinely done it"),
              ("unlikely", "gap", "Don't add these yet: build them first")]
    for verdict, status, heading in groups:
        items = [{"requirement": m["term"], "evidence": m["advice"]}
                 for m in a["missing"] if m["verdict"] == verdict]
        if items:
            ui.req_group(heading, status, items)
    if a["rewrites"]:
        st.caption("Reword these lines in the posting's language")
        for r in a["rewrites"]:
            ui.quote(r["original"])
            st.markdown(f"**Could read:** {ui.clean(r['rewritten'])}")
    if a.get("title_note"):
        st.caption("Job title wording")
        ui.quiet(ui.clean(a["title_note"]))
    st.caption("Format checks")
    ui.ledger([[("Pass" if c["ok"] else "Fix", "soft" if c["ok"] else "strong"),
                ui.esc(c["label"]), (ui.esc(c["note"]), "wrap soft")] for c in a["checks"]],
              "3.5rem 1.2fr 2.6fr")
    ui.quiet("Never add a skill, tool or result you don't have. Recruiters check, and a false "
             "claim can cost an offer.")
    ui.quiet(f"Checked {a['created_at']:%d %B, %H:%M}.")
    if st.button("Check again", key=f"ats-again-{job_id}"):
        run_resume_check(job_id)


def show_brief(saved: dict, job_id: int, title: str, company: str) -> None:
    b = saved["brief"]
    reqs = b["requirements"]
    n = {k: sum(1 for r in reqs if r["status"] == k) for k in ("have", "partial", "gap")}
    ui.meter([(n["have"], "have"), (n["partial"], "partial"), (n["gap"], "gap")])
    ui.quiet(f"{n['have']} of {len(reqs)} requirements met, {n['partial']} partly, "
             f"{n['gap']} missing.")
    ui.summary(b["fit_summary"])
    st.caption("Lead with")
    ui.chips(b["strengths_to_lead_with"], "lead")

    stand, resume_tab, plan_tab, questions, process = st.tabs(
        ["Where you stand", "Your resume", "Study plan", "Questions", "Interview process"])
    with resume_tab:
        show_resume(job_id)
    with stand:
        for status, heading in (("gap", "Missing"), ("partial", "Partly there"),
                                ("have", "Already strong")):
            items = [r for r in reqs if r["status"] == status]
            if items:
                ui.req_group(heading, status, items)
    with plan_tab:
        plan = b["study_plan"]
        total = sum(i["hours"] for i in plan)
        done = progress.done_topics(sid, job_id)
        hours_done = sum(i["hours"] for i in plan if i["topic"] in done)
        ui.meter([(hours_done, "have"), (total - hours_done, "rest")])
        ui.quiet(f"{hours_done} of {total} hours done. Tick a topic when you've covered it.")
        for i, item in enumerate(plan):
            key = f"study-{job_id}-{i}"
            st.checkbox(f"{ui.clean(item['topic'])} ({item['hours']}h)",
                        value=item["topic"] in done, key=key,
                        on_change=toggle_topic, args=(job_id, item["topic"], key))
            ui.how(item["how"])
    with questions:
        for q in b["likely_questions"]:
            with st.expander(ui.clean(q["question"])):
                ui.quiet(ui.clean(q["angle"]))
    with process:
        stages = b.get("process_stages") or []
        if stages:
            ui.steps(stages)
        if ui.clean(b.get("process_notes")):
            ui.quiet(ui.clean(b["process_notes"]))

    ui.quiet(f"Written {saved['created_at']:%d %B, %H:%M}.")
    with st.expander("Rewrite this brief"):
        research = st.toggle("Also research the interview process online",
                             help="Uses about ten times more of the model budget.",
                             key=f"re-research-{job_id}")
        if st.button("Rewrite the brief", key=f"rewrite-{job_id}"):
            write_brief(job_id, title, company, research)


def detail(job_id: int) -> None:
    match = jobs[jobs["job_id"] == job_id]
    if match.empty:
        close_role()
        st.rerun()
    full = match.iloc[0]
    job = external_jobs.get(job_id) if job_id < 0 else prep_agent.job_record(job_id)
    same = jobs[(jobs["company"] == full["company"]) & (jobs["title"] == full["title"])]
    cities = ", ".join(sorted({c for c in same["city"] if isinstance(c, str)})) or "location not stated"
    openings = len(same)
    order = grouped.reset_index(drop=True)
    rank = int(order.index[(order["company"] == full["company"])
                           & (order["title"] == full["title"])][0]) + 1

    b1, b2, _ = st.columns([1.1, 1.4, 5])
    b1.button("Back to roles", on_click=close_role, icon=":material/arrow_back:")
    if isinstance(job.get("url"), str):
        b2.link_button("Open on Adzuna" if job_id < 0 else "Open the posting", job["url"],
                       icon=":material/open_in_new:")
    ui.role_header(full["title"], f"{full['company']}, {cities}. "
                                  f"{openings} {'opening' if openings == 1 else 'openings'}.")

    if job_id < 0:
        ui.quiet("Jobs by Adzuna. The posting opens on Adzuna's site.")
    main, side = st.columns([2.3, 1], gap="large")
    with side:
        st.subheader("How it matches")
        ui.quiet(f"Number {rank} of {len(order)} open roles for {first}: "
                 f"{A_ROLE.get(full['band'], 'a role')} for the target role "
                 f"{label(full['role_family'])}.")
        skills = skills_in(job.get("description"))
        if skills:
            st.caption("Skills it asks for that you have")
            ui.chips(skills)
        domains = [d.strip() for d in str(full.get("domain_matched") or "").split(",") if d.strip()]
        if domains:
            st.caption("Your domains it covers")
            ui.chips(domains, "domain")

        st.subheader(f"At {full['company']}")
        cid = int(full["company_id"])
        with engine.connect() as conn:
            n_alumni = len(conn.execute(select(alumni.c.id).where(alumni.c.company_id == cid)).all())
        owner = pipeline.ownership_map().get(cid)
        ui.quiet((f"Placecom owner: {owner}. " if owner else "No placecom owner yet. ")
                 + (f"{n_alumni} MDI alumni found here." if n_alumni else "No MDI alumni found here yet."))
        others = (jobs[(jobs["company_id"] == cid) & (jobs["title"] != full["title"])]
                  .drop_duplicates("title").head(4))
        if not others.empty:
            st.caption("Other roles here")
            for r in others.itertuples():
                st.button(ui.clean(r.title), key=f"other-{r.job_id}", type="tertiary",
                          on_click=open_role, args=(int(r.job_id),))
    with main:
        if job_id < 0:
            st.subheader("Preparation brief")
            ui.empty("Adzuna shares only a short extract of each posting, which isn't enough "
                     "for a preparation brief. Open the posting on Adzuna for the full description.")
            return
        saved = prep_agent.cached(job_id, sid)
        if saved:
            show_brief(saved, job_id, full["title"], full["company"])
        else:
            st.subheader("Preparation brief")
            ui.empty("No brief yet. A brief shows what this role needs, where you already "
                     "stand, a study plan sized in hours, and the questions you're likely to get.")
            research = st.toggle("Also research the interview process online",
                                 help="Uses about ten times more of the model budget.",
                                 key=f"research-{job_id}")
            if st.button("Write the brief", type="primary", icon=":material/edit_note:"):
                write_brief(job_id, full["title"], full["company"], research)


jobs = role_ranking(sid, profile)
if jobs.empty:
    st.title("Roles")
    ui.empty(f"No roles stored for {first} yet. On the Agents page, re-rank {first} with "
             "fetching switched on.")
    st.stop()
grouped = job_matcher.deduplicate(jobs)

if st.session_state.get(FOCUS):
    detail(st.session_state[FOCUS])
    st.stop()

STRONG = 85
ROLE_CSS = """
<style>
.rl-fit{display:flex;flex-direction:column;gap:.2rem;padding-top:.1rem;}
.rl-fit b{font-family:'Familjen Grotesk','Public Sans',sans-serif;font-size:1.85rem;line-height:1;
font-variant-numeric:tabular-nums;color:var(--ink);font-weight:700;}
.rl-fit.strong b{color:var(--rise);}
.rl-fit .bar{width:3rem;}
.rl-fit em{font-style:normal;font-size:.72rem;color:var(--muted);}
.rl-role .t{font-family:'Familjen Grotesk','Public Sans',sans-serif;font-size:1.1rem;font-weight:600;
line-height:1.3;color:var(--ink);margin-bottom:.12rem;}
.rl-role .w{color:var(--muted);font-size:.92rem;margin-bottom:.4rem;}
.rl-tags span{display:inline-block;font-size:.75rem;line-height:1.55;padding:0 .55rem;margin:0 .3rem .2rem 0;
border:1px solid var(--rule);border-radius:999px;background:#fff;color:var(--ink);}
.rl-tags span.new{background:var(--mark);border-color:var(--mark);}
.rl-tags span.brief{border-color:var(--rise);color:var(--rise);}
.rl-tags span.src{color:var(--muted);}
.rl-facts{font-size:.85rem;color:var(--muted);line-height:1.6;font-variant-numeric:tabular-nums;}
.rl-facts b{color:var(--ink);font-weight:600;}
.rl-rule{border-bottom:1px solid var(--rule);margin:.5rem 0 .6rem;}
.rl-group{display:flex;align-items:baseline;gap:.6rem;margin:1.7rem 0 .5rem;}
.rl-group b{font-family:'Familjen Grotesk','Public Sans',sans-serif;font-size:1.05rem;font-weight:600;
color:var(--ink);}
.rl-group span{font-size:.85rem;color:var(--muted);}
</style>
"""


def _seen(dt) -> str:
    if dt is None or pd.isna(dt):
        return ""
    days = (datetime.now() - pd.to_datetime(dt).to_pydatetime()).days
    return "Seen today" if days <= 0 else "Seen yesterday" if days == 1 else f"Seen {days} days ago"


def _pay(lo, hi) -> str:
    vals = [v for v in (lo, hi) if v and v == v]
    if not vals:
        return ""
    lakh = lambda v: f"{v / 100000:.0f}"
    spread = f"\u2013{lakh(vals[-1])}" if len(vals) > 1 and vals[0] != vals[-1] else ""
    return f"\u20b9{lakh(vals[0])}{spread} lakh"


def _cities(text) -> str:
    places = [c.strip() for c in str(text or "").split(",")
              if c.strip() and c.strip() != "not stated"]
    if len(places) > 2:
        return f"{places[0]}, {places[1]} and {len(places) - 2} more"
    return ", ".join(places)


def _group(title: str, note: str = "") -> None:
    st.markdown(f'<div class="rl-group"><b>{ui.esc(title)}</b><span>{ui.esc(note)}</span></div>',
                unsafe_allow_html=True)


def _row(r, n: int) -> None:
    job_id, fit = int(r.job_id), int(round(r.score))
    tags = [f"<span>{ui.esc(LEVELS.get(r.band, 'Unclear'))}</span>"]
    if r.is_new:
        tags.append('<span class="new">New</span>')
    if job_id in briefed:
        tags.append('<span class="brief">Brief ready</span>')
    if job_id < 0:
        tags.append('<span class="src">Jobs by Adzuna</span>')
    place = _cities(r.cities)
    where = ui.esc(r.company) + (f", {ui.esc(place)}" if place else "")
    facts = [f"<b>{int(r.openings)}</b> {'opening' if r.openings == 1 else 'openings'}"]
    if _seen(r.first_seen):
        facts.append(_seen(r.first_seen))
    if job_id in pay and _pay(*pay[job_id]):
        facts.append(f"<b>{_pay(*pay[job_id])}</b>")
    a, b, c, d = st.columns([0.8, 5.4, 1.6, 1.0], vertical_alignment="center")
    a.markdown(f'<div class="rl-fit{" strong" if fit >= STRONG else ""}"><b>{fit}</b>'
               f'{ui.bar(fit / 100)}<em>fit</em></div>', unsafe_allow_html=True)
    b.markdown(f'<div class="rl-role"><div class="t">{ui.esc(ui.clean(r.title))}</div>'
               f'<div class="w">{where}</div><div class="rl-tags">{"".join(tags)}</div></div>',
               unsafe_allow_html=True)
    c.markdown('<div class="rl-facts">' + "<br>".join(facts) + "</div>", unsafe_allow_html=True)
    d.button("Open", key=f"open-{sid}-{job_id}-{n}", on_click=open_role, args=(job_id,),
             type="primary" if fit >= STRONG else "secondary", width="stretch")
    st.markdown('<div class="rl-rule"></div>', unsafe_allow_html=True)


st.markdown(ROLE_CSS, unsafe_allow_html=True)

# ---------- what the list needs beyond the ranking ----------
with engine.connect() as conn:
    briefed = {int(j) for (j,) in conn.execute(select(prep_briefs.c.job_id)
                                               .where(prep_briefs.c.student_id == sid)).all()}
    ext_ids = [-int(j) for j in grouped["job_id"] if int(j) < 0]
    pay = {}
    if ext_ids:
        t = external_jobs.external_jobs
        pay = {-int(i): (lo, hi) for i, lo, hi in conn.execute(
            select(t.c.id, t.c.salary_min, t.c.salary_max).where(t.c.id.in_(ext_ids))).all()}
seen_first = jobs.groupby(["company", "title"])["first_seen"].min()
grouped = grouped.assign(first_seen=[seen_first.get((c, t)) for c, t in
                                     zip(grouped["company"], grouped["title"])])
grouped["is_new"] = (pd.to_datetime(grouped["first_seen"])
                     >= pd.Timestamp(datetime.now()) - pd.Timedelta(days=2))

# ---------- the opening sentence ----------
strong_n, new_n = int((grouped["score"] >= STRONG).sum()), int(grouped["is_new"].sum())
st.title("Roles")
sentence = (f"{len(grouped)} open roles for {ui.esc(first)}. {strong_n} "
            f"{'is' if strong_n == 1 else 'are'} a strong fit")
sentence += f", and {ui.mark(f'{new_n} new')} in the last two days." if new_n else "."
ui.prose(sentence)

# ---------- target roles, then the quiet controls ----------
counts = grouped["role_family"].value_counts()
options = ["all"] + list(counts.index)


def _fam(f) -> str:
    return f"All ({len(grouped)})" if f == "all" else f"{label(f)} ({counts[f]})"


if hasattr(st, "segmented_control"):
    pick = st.segmented_control("Target role", options, default="all", format_func=_fam,
                                key=f"rl-fam-{sid}", label_visibility="collapsed") or "all"
else:
    pick = st.radio("Target role", options, format_func=_fam, horizontal=True,
                    key=f"rl-fam-{sid}", label_visibility="collapsed")

c1, c2, c3 = st.columns([3.4, 1, 1.8], vertical_alignment="center")
query = c1.text_input("Search", placeholder="Search roles or companies",
                      label_visibility="collapsed", key=f"rl-q-{sid}")
present = [lv for lv in LEVELS if lv in set(grouped["band"])]
with c2.popover("Filters", icon=":material/tune:"):
    levels = (st.pills("Level", present, selection_mode="multi", default=present,
                       format_func=lambda lv: LEVELS[lv], key=f"rl-lv-{sid}")
              if hasattr(st, "pills") else present)
    source = st.radio("Where from", ["All", "Company postings", "Jobs by Adzuna"],
                      key=f"rl-src-{sid}")
    brief_only = st.toggle("Brief ready only", key=f"rl-brief-{sid}")
with c3:
    sort = ui.choice("Sort", ["Best fit", "Newest"], "Best fit", f"rl-sort-{sid}")

view = grouped if pick == "all" else grouped[grouped["role_family"] == pick]
view = view[view["band"].isin(levels or present)]
if source == "Company postings":
    view = view[view["job_id"] > 0]
elif source == "Jobs by Adzuna":
    view = view[view["job_id"] < 0]
if brief_only:
    view = view[view["job_id"].astype(int).isin(briefed)]
if query:
    view = view[view["title"].str.contains(query, case=False, na=False)
                | view["company"].str.contains(query, case=False, na=False)]
view = (view.sort_values(["score", "first_seen"], ascending=[False, False], na_position="last")
        if sort == "Best fit" else
        view.sort_values("first_seen", ascending=False, na_position="last")).reset_index(drop=True)
if view.empty:
    ui.empty("No roles match these filters. Try another target role, or clear the search.")
    st.stop()

# ---------- the list, in groups, 20 more at a time ----------
signature = f"{pick}|{query}|{sort}|{source}|{brief_only}|{','.join(levels or [])}"
size_key, sig_key = f"rl-size-{sid}", f"rl-sig-{sid}"
if st.session_state.get(sig_key) != signature:
    st.session_state[sig_key], st.session_state[size_key] = signature, 20


def _more() -> None:
    st.session_state[size_key] = st.session_state.get(size_key, 20) + 20


size = st.session_state.get(size_key, 20)
if sort == "Best fit":
    top, rest = view.head(10), view.iloc[10:]
    _group("Strongest fit", f"the top {len(top)} of {len(view)}")
    for n, r in enumerate(top.itertuples()):
        _row(r, n)
    if len(rest):
        _group("More roles", f"{len(rest)} more")
        for n, r in enumerate(rest.head(size).itertuples(), start=100):
            _row(r, n)
    remaining = len(rest) - size
else:
    _group("Newest first", f"{len(view)} roles")
    for n, r in enumerate(view.head(size + 10).itertuples()):
        _row(r, n)
    remaining = len(view) - (size + 10)
if remaining > 0:
    st.button(f"Show {min(20, remaining)} more of {remaining}", on_click=_more,
              key=f"rl-more-{sid}")
ui.quiet("The fit number shows where a role sits among this student's open roles: 90 means "
         "it fits better than 90% of them. The same role posted in several cities appears once.")
