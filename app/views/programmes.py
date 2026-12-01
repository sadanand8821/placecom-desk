"""Off-campus programmes: one list for the whole cohort, with fit for the student being viewed."""
import os
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common  # noqa: F401

import pandas as pd
import streamlit as st
from sqlalchemy import desc, select

from placecom import programmes as store
from placecom import students, ui
from placecom import ui_rows as rows
from placecom.activity import Run, agent_events
from placecom.agents import programme_scout
from placecom.budget import BudgetExceeded
from placecom.clients import get_llm
from placecom.db import engine
from placecom.graphs.scout import build_scout_graph

TYPE = {"leadership": "Leadership programme", "rotational": "Rotational programme",
        "mba_track": "MBA hiring track", "trainee": "Trainee programme",
        "lateral": "Lateral MBA hiring", "other": "Other"}
STATUS = {"open": "Open now", "upcoming": "Opening soon", "closed": "Closed",
          "unknown": "Dates not known"}
MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August",
          "September", "October", "November", "December"]
MODE = "mock" if os.environ.get("RUN_MODE") == "mock" else "full"
FOCUS = "pg-focus"


@st.cache_data(ttl=60, show_spinner=False)
def load():
    with engine.connect() as conn:
        last = conn.execute(select(agent_events.c.at).where(
            agent_events.c.agent == "run", agent_events.c.event == "ok",
            agent_events.c.pipeline.in_(["programmes", "scheduled_programmes", "programme_finder",
                                         "scheduled_programme_finder"]))
            .order_by(desc(agent_events.c.id)).limit(1)).scalar()
    return store.listing(), last


def viewer():
    sid = st.session_state.get("student_id")
    if not sid:
        return None, None
    rec = students.get(sid)
    return rec["profile"]["full_name"], (rec["profile"].get("total_experience_months") or 0) / 12


def fit(row, years) -> str:
    if years is None:
        return ""
    lo, hi = row["experience_min"], row["experience_max"]
    if pd.isna(lo) and pd.isna(hi):
        return "Not stated"
    if pd.notna(lo) and years < lo:
        return f"Needs {int(lo)}+ years"
    if pd.notna(hi) and years > hi:
        return f"Up to {int(hi)} years"
    grads = str(row["graduation_years"] or "")
    if grads and "2028" not in grads and any(y in grads for y in ("2025", "2026", "2027")):
        return "Check graduation year"
    return "You qualify"


def expected(row):
    for col in ("window_open", "window_close"):
        if pd.notna(row[col]):
            d = pd.to_datetime(row[col]).date()
            return (d.year, d.month, False)
    if pd.notna(row.get("usual_month")):
        m, today = int(row["usual_month"]), date.today()
        return (today.year if m >= today.month else today.year + 1, m, True)
    return None


def experience_text(lo, hi) -> str:
    has_lo, has_hi = pd.notna(lo), pd.notna(hi)
    if has_lo and has_hi:
        return f"{int(lo)}\u2013{int(hi)} yrs experience"
    if has_lo:
        return f"{int(lo)}+ yrs experience"
    if has_hi:
        return f"Up to {int(hi)} yrs experience"
    return "Experience not stated"


def source_tag(row) -> tuple[str, str]:
    if row["source_query"] == "crustdata":
        return ("Company posting", "soft")
    if row["verified"] == "manual":
        return ("Added by placecom", "soft")
    return ("Found online", "soft")


def open_prog(pid: int) -> None:
    st.session_state[FOCUS] = int(pid)


def close_prog() -> None:
    st.session_state.pop(FOCUS, None)


def search_web(query: str) -> None:
    run = Run("programmes", mode=MODE, llm_calls=4, tokens=60000)
    try:
        with st.spinner("Searching the web. This takes about a minute."):
            final = build_scout_graph(run, get_llm(run.budget), programme_scout, store,
                                      "programme").invoke(
                {"user_query": query, "n_queries": 1, "verify_limit": 0})
        s = final.get("summary", {})
        st.session_state["prog-msg"] = f"{s.get('added', 0)} new, {s.get('updated', 0)} already known."
    except BudgetExceeded as e:
        st.session_state["prog-msg"] = f"Stopped at the search budget: {e}"
    except Exception as e:
        st.session_state["prog-msg"] = f"The search didn't finish: {ui.clean(e)}"
    finally:
        run.finish()
    load.clear()
    st.rerun()


@st.dialog("Add a programme", width="large")
def add_dialog() -> None:
    ui.quiet("A source link is required, so anyone can check it. It's marked as added by hand.")
    a1, a2 = st.columns(2)
    company = a1.text_input("Company")
    name = a2.text_input("Programme name")
    a3, a4 = st.columns(2)
    kind = a3.selectbox("Type", list(TYPE), format_func=TYPE.get)
    url = a4.text_input("Source link", placeholder="https://...")
    elig = st.text_area("Who can apply, as the source says it", height=80)
    a5, a6, a7, a8 = st.columns(4)
    lo = a5.number_input("Min years", 0, 30, value=None)
    hi = a6.number_input("Max years", 0, 30, value=None)
    opens = a7.date_input("Opens", value=None)
    closes = a8.date_input("Closes", value=None)
    tracks = st.text_input("Tracks or functions", placeholder="Strategy, Operations, Marketing")
    ok = company.strip() and name.strip() and url.strip().lower().startswith("http")
    if st.button("Add programme", type="primary", disabled=not ok):
        store.add_manual(company.strip(), name.strip(), kind, url.strip(),
                         added_by=st.session_state.get("member") or viewer_name or "placecom",
                         eligibility=elig.strip() or None,
                         experience_min=int(lo) if lo is not None else None,
                         experience_max=int(hi) if hi is not None else None,
                         window_open=opens, window_close=closes, tracks=tracks.strip() or None)
        st.session_state["prog-msg"] = f"Added {name.strip()}."
        load.clear()
        st.rerun()


def prog_row(r, n: int) -> None:
    today = date.today()
    if pd.notna(r.window_open):
        d = pd.to_datetime(r.window_open).date()
        posted = r.source_query == "crustdata"
        left = rows.date_block(str(d.day), f"{d:%b}, " + ("posted" if posted and d <= today
                                                          else "opens" if d > today else "opened"))
    elif pd.notna(r.window_close):
        d = pd.to_datetime(r.window_close).date()
        left = rows.date_block(str(d.day), f"{d:%b}, closes", "urgent" if 0 <= (d - today).days <= 7 else "")
    elif pd.notna(r.usual_month):
        left = rows.date_block(MONTHS[int(r.usual_month) - 1][:3], "usually opens", "soft")
    else:
        left = rows.date_block("\u2014", "no dates", "soft")
    tags = [(TYPE.get(r.programme_type, "Programme"), "")]
    if r.fit:
        tags.append((r.fit, "good" if r.fit == "You qualify" else
                     "soft" if r.fit == "Not stated" else "warn"))
    if r.status == "upcoming":
        tags.append(("Opening soon", "good"))
    if r.is_new:
        tags.append(("New", "new"))
    tags.append(source_tag(r._asdict()))
    place = str(r.locations or "").split(",")[0].strip()
    where = ui.clean(r.company) + (f", {place}" if place else "")
    facts = [ui.esc(experience_text(r.experience_min, r.experience_max))]
    if pd.notna(r.window_close):
        d = pd.to_datetime(r.window_close).date()
        facts.append(f"<b>Closes {d.day} {d:%b}</b>")
    rows.row(left, rows.main_block(r.name, where, tags), rows.facts_block(facts), "Details",
             f"pg-open-{r.id}-{n}", open_prog, (int(r.id),), primary=r.fit == "You qualify")


def detail(r) -> None:
    b1, b2, _ = st.columns([1.5, 1.8, 4.2])
    b1.button("Back to programmes", on_click=close_prog, icon=":material/arrow_back:")
    b2.link_button("Open the programme page", r["url"], icon=":material/open_in_new:")
    ui.role_header(r["name"], f"{ui.clean(r['company'])}. {TYPE.get(r['programme_type'], 'Programme')}.")
    main, side = st.columns([2.2, 1], gap="large")
    with main:
        st.subheader("When")
        if pd.notna(r["window_open"]) or pd.notna(r["window_close"]):
            bits = []
            if pd.notna(r["window_open"]):
                d = pd.to_datetime(r["window_open"]).date()
                bits.append(f"{'Posted' if r['source_query'] == 'crustdata' else 'Applications open'} "
                            f"on {d.day} {d:%B %Y}.")
            if pd.notna(r["window_close"]):
                d = pd.to_datetime(r["window_close"]).date()
                bits.append(f"Applications close on {d.day} {d:%B %Y}.")
            ui.quiet(" ".join(bits) + f" {STATUS.get(r['status'], '')}.")
            if ui.clean(r["window_evidence"]):
                ui.quote(r["window_evidence"])
        elif pd.notna(r.get("usual_month")):
            yrs = " and ".join(str(y) for y in r["window_years"])
            ui.quiet(f"No dates for this cycle yet. It usually opens in "
                     f"{MONTHS[int(r['usual_month']) - 1]}, based on {yrs}.")
        else:
            ui.quiet("No application dates found yet.")
        st.subheader("Who can apply")
        if r["fit"]:
            cls = "late" if r["fit"].startswith(("Needs", "Up to", "Check")) else ""
            st.markdown(f'<span class="{cls}">{ui.esc(r["fit"])}'
                        f'{" for " + ui.esc(viewer_first) if viewer_first else ""}</span>',
                        unsafe_allow_html=True)
        if ui.clean(r["eligibility_evidence"]):
            ui.quote(r["eligibility_evidence"])
        elif ui.clean(r["eligibility"]):
            ui.quiet(ui.clean(r["eligibility"]))
        else:
            ui.quiet("Eligibility not confirmed yet.")
        if r["verified"] == "checked" and pd.notna(r["checked_at"]):
            ui.quiet(f"Confirmed on the programme page on {pd.to_datetime(r['checked_at']):%d %B}.")
        elif r["verified"] == "listing":
            ui.quiet("From the company's own job posting.")
        elif r["verified"] == "manual":
            ui.quiet(f"Added by hand by {r['added_by'] or 'the placecom'}.")
        else:
            ui.quiet("Quoted from search results; not yet confirmed on the programme page.")
    with side:
        st.subheader("Key facts")
        ui.quiet(experience_text(r["experience_min"], r["experience_max"]) + ".")
        ui.quiet(f"Status: {STATUS.get(r['status'], 'Dates not known')}.")
        if ui.clean(r["tracks"]):
            st.caption("Tracks")
            ui.chips([t.strip() for t in str(r["tracks"]).split(",")])
        if ui.clean(r["locations"]):
            st.caption("Locations")
            ui.chips([t.strip() for t in str(r["locations"]).split(",")], "domain")
        ui.quiet(f"{source_tag(r)[0]}. First found {pd.to_datetime(r['first_seen']):%d %B}.")


rows.inject()
if msg := st.session_state.pop("prog-msg", None):
    st.toast(msg)

df, last = load()
viewer_name, years = viewer()
viewer_first = ui.first_name(viewer_name) if viewer_name else None
today = date.today()
if not df.empty:
    df["fit"] = df.apply(lambda r: fit(r, years), axis=1)
    df["expected"] = df.apply(expected, axis=1)
    df["is_new"] = pd.to_datetime(df["first_seen"]) >= pd.Timestamp(datetime.now()) - pd.Timedelta(days=2)

if st.session_state.get(FOCUS) and not df.empty and (df["id"] == st.session_state[FOCUS]).any():
    detail(df[df["id"] == st.session_state[FOCUS]].iloc[0])
    st.stop()

st.title("Programmes")
if df.empty:
    ui.empty("No programmes yet. Use 'Find more' to search the web or add one you know about.")
    if st.button("Add a programme", type="primary"):
        add_dialog()
    st.stop()

live = df[df["status"] != "closed"]
open_n = int((live["status"] == "open").sum())
soon_n = int((live["status"] == "upcoming").sum())
qualify_n = int((live["fit"] == "You qualify").sum())
new_n = int(df["is_new"].sum())
sentence = f"{len(live)} programmes. {open_n} are open now and {soon_n} open soon."
if viewer_first:
    sentence += f" {ui.esc(viewer_first)} qualifies on experience for {qualify_n}."
if new_n:
    sentence += f" {ui.mark(f'{new_n} new')} in the last two days."
ui.prose(sentence)
if last:
    ui.quiet(f"Last updated {pd.to_datetime(last):%d %B, %H:%M}.")

counts = {"all": len(live), "qualify": qualify_n, "open": open_n, "soon": soon_n}
names = {"all": "All", "qualify": "I qualify", "open": "Open now", "soon": "Opening soon"}
pick = (st.segmented_control("Show", list(names), default="all", key="pg-pick",
                             format_func=lambda k: f"{names[k]} ({counts[k]})",
                             label_visibility="collapsed") or "all")

c1, c2, c3, c4 = st.columns([3, 1, 1.6, 1.25], vertical_alignment="center")
query = c1.text_input("Search", placeholder="Search programmes or companies",
                      label_visibility="collapsed", key="pg-q")
types = [t for t in TYPE if t in set(df["programme_type"].dropna())]
with c2.popover("Filters", icon=":material/tune:"):
    chosen = (st.pills("Type", types, selection_mode="multi", default=types,
                       format_func=TYPE.get, key="pg-types") if hasattr(st, "pills") else types)
    source = st.radio("Where from", ["All", "Company postings", "Found online", "Added by placecom"],
                      key="pg-src")
    show_closed = st.toggle("Show closed ones", key="pg-closed")
with c3:
    sort = ui.choice("Sort", ["By month", "Newest"], "By month", "pg-sort")
with c4.popover("Find more", icon=":material/travel_explore:"):
    st.caption("Search the web for programmes announced on career pages. Uses the model budget.")
    with st.form("pg-search", border=False):
        q = st.text_input("Web search", placeholder="e.g. leadership programmes for experienced MBAs",
                          label_visibility="collapsed")
        if st.form_submit_button("Search the web", width="stretch") and q.strip():
            search_web(q.strip())
    st.caption("Know a programme that isn't here?")
    if st.button("Add a programme", width="stretch", key="pg-add"):
        add_dialog()

view = df if show_closed else live
if pick == "qualify":
    view = view[view["fit"] == "You qualify"]
elif pick == "open":
    view = view[view["status"] == "open"]
elif pick == "soon":
    view = view[view["status"] == "upcoming"]
view = view[view["programme_type"].isin(chosen or types)]
if source != "All":
    view = view[[source_tag(r)[0] == source.rstrip("s").replace("Company posting", "Company posting")
                 or (source == "Company postings" and source_tag(r)[0] == "Company posting")
                 for _, r in view.iterrows()]]
if query:
    view = view[view["name"].str.contains(query, case=False, na=False)
                | view["company"].fillna("").str.contains(query, case=False)]
if view.empty:
    ui.empty("No programmes match these filters.")
    st.stop()

signature = f"{pick}|{query}|{sort}|{source}|{show_closed}|{','.join(chosen or [])}"
size = rows.paging("pg-size", "pg-sig", signature)
shown = 0
if sort == "By month":
    dated = view[view["expected"].notna()]
    undated = view[view["expected"].isna()]
    keys = sorted({(e[0], e[1]) for e in dated["expected"]}, reverse=True)
    for y, m in keys:
        part = dated[[(e[0], e[1]) == (y, m) for e in dated["expected"]]]
        if shown >= size:
            break
        predicted = all(e[2] for e in part["expected"])
        rows.group(f"{MONTHS[m - 1]} {y}", f"{len(part)}" + (", expected from past years" if predicted else ""))
        for r in part.itertuples():
            if shown >= size:
                break
            prog_row(r, shown)
            shown += 1
    if len(undated) and shown < size:
        rows.group("Dates not known yet", f"{len(undated)}")
        for r in undated.itertuples():
            if shown >= size:
                break
            prog_row(r, shown)
            shown += 1
else:
    view = view.sort_values("first_seen", ascending=False)
    rows.group("Newest first", f"{len(view)}")
    for r in view.head(size).itertuples():
        prog_row(r, shown)
        shown += 1
rows.more_button("pg-size", len(view) - shown, "pg-more")
