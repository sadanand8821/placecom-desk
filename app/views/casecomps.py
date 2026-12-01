"""Case competitions: what's open, which offer a PPO or PPI, closing soonest first."""
import os
import re
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common  # noqa: F401

import pandas as pd
import streamlit as st
from sqlalchemy import desc, select

from placecom import casecomps as store
from placecom import ui
from placecom import ui_rows as rows
from placecom.activity import Run, agent_events
from placecom.budget import BudgetExceeded
from placecom.clients import get_llm
from placecom.db import engine
from placecom.graphs.casecomps import build_casecomp_graph

PPO = {"ppo": "PPO", "ppi": "PPI", "ppo_or_ppi": "PPO or PPI", "none": "None", "unclear": "Not stated"}
AREA = {"marketing": "Marketing", "finance": "Finance", "strategy": "Strategy",
        "operations": "Operations", "hr": "HR", "product": "Product", "tech": "Tech",
        "general": "General"}
FLAG = {"first_year_mba": "May be limited to first-year flagship MBAs",
        "no_working_professionals": "Excludes working professionals",
        "not_mba": "Not aimed at MBA students"}
BUCKETS = ["Closing this week", "Closing this month", "Later", "No deadline yet", "Closed"]
MODE = "mock" if os.environ.get("RUN_MODE") == "mock" else "full"
FOCUS = "cc-focus"


@st.cache_data(ttl=60, show_spinner=False)
def load():
    with engine.connect() as conn:
        last = conn.execute(select(agent_events.c.at).where(
            agent_events.c.agent == "run", agent_events.c.event == "ok",
            agent_events.c.pipeline.in_(["casecomps", "scheduled_casecomps", "unstop",
                                         "scheduled_unstop"]))
            .order_by(desc(agent_events.c.id)).limit(1)).scalar()
    return store.listing(), last


def prize_value(text) -> int:
    m = re.search(r"\u20b9([\d,]+) in cash prizes", str(text or ""))
    return int(m.group(1).replace(",", "")) if m else 0


def bucket(days, status) -> str:
    if status == "closed" or (days is not None and days < 0):
        return "Closed"
    if days is None:
        return "No deadline yet"
    return "Closing this week" if days <= 7 else "Closing this month" if days <= 31 else "Later"


def open_comp(comp_id: int) -> None:
    st.session_state[FOCUS] = int(comp_id)


def close_comp() -> None:
    st.session_state.pop(FOCUS, None)


def refresh_unstop() -> None:
    from placecom.agents import unstop_reader
    run = Run("unstop", mode="cheap", llm_calls=0, tokens=0, credits=0.0, steps=10)
    try:
        with st.spinner("Reading the open competitions on Unstop"):
            s = unstop_reader.run(run)
        st.session_state["comp-msg"] = (f"{s['kept']} business competitions read: "
                                        f"{s['added']} new, {s['updated']} updated.")
    except Exception as e:
        st.session_state["comp-msg"] = f"The refresh didn't finish: {ui.clean(e)}"
    finally:
        run.finish()
    load.clear()
    st.rerun()


def search_web(query: str) -> None:
    run = Run("casecomps", mode=MODE, llm_calls=4, tokens=60000)
    try:
        with st.spinner("Searching the web. This takes about a minute."):
            final = build_casecomp_graph(run, get_llm(run.budget)).invoke(
                {"user_query": query, "n_queries": 1, "verify_limit": 0})
        s = final.get("summary", {})
        st.session_state["comp-msg"] = f"{s.get('added', 0)} new, {s.get('updated', 0)} already known."
    except BudgetExceeded as e:
        st.session_state["comp-msg"] = f"Stopped at the search budget: {e}"
    except Exception as e:
        st.session_state["comp-msg"] = f"The search didn't finish: {ui.clean(e)}"
    finally:
        run.finish()
    load.clear()
    st.rerun()


def comp_row(r, n: int) -> None:
    d = r.days
    if d is None:
        left = rows.date_block("\u2014", "no deadline", "soft")
    elif d < 0 or r.status == "closed":
        left = rows.date_block(str(r.deadline.day), f"{r.deadline:%b}, closed", "past")
    elif d == 0:
        left = rows.date_block("0", "closes today", "urgent")
    else:
        left = rows.date_block(str(d), "day left" if d == 1 else "days left",
                               "urgent" if d <= 3 else "")
    url = str(r.url)
    tags = []
    if r.ppo_status in store.POSITIVE:
        tags.append((PPO[r.ppo_status], "good"))
    if r.is_new:
        tags.append(("New", "new"))
    tags.append((AREA.get(r.area, "General"), ""))
    if r.paid_entry == 1:
        tags.append(("Paid entry", "warn"))
    if r.eligibility_level in FLAG:
        tags.append(("Check eligibility", "warn"))
    if "unstop.com" in url:
        tags.append(("Unstop", "soft"))
    facts = []
    if r.cash:
        facts.append(f"<b>\u20b9{r.cash:,}</b> in prizes")
    elif ui.clean(r.prize):
        facts.append(ui.esc(ui.clean(r.prize))[:60])
    if ui.clean(r.team_size):
        facts.append(ui.esc(ui.clean(r.team_size)))
    if r.deadline is not None and d is not None and d >= 0:
        facts.append(f"Closes {r.deadline.day} {r.deadline:%b}")
    rows.row(left, rows.main_block(r.name, ui.clean(r.organiser) or "Organiser not stated", tags),
             rows.facts_block(facts), "Details", f"cc-open-{r.id}-{n}", open_comp, (int(r.id),),
             primary=r.ppo_status in store.POSITIVE)


def detail(r) -> None:
    on_unstop = "unstop.com" in str(r["url"])
    b1, b2, _ = st.columns([1.5, 1.7, 4.3])
    b1.button("Back to competitions", on_click=close_comp, icon=":material/arrow_back:")
    b2.link_button("Open on Unstop" if on_unstop else "Open the competition page", r["url"],
                   icon=":material/open_in_new:")
    kind = {"corporate": "a company", "b_school": "an institute"}.get(r["organiser_type"])
    org = ui.clean(r["organiser"])
    ui.role_header(r["name"], (f"Run by {org}" + (f", {kind}" if kind else "") + ".")
                   if org else "Organiser not stated.")
    main, side = st.columns([2.2, 1], gap="large")
    with main:
        st.subheader("Pre-placement opportunity")
        if r["ppo_status"] in store.POSITIVE:
            st.markdown(f"**{PPO[r['ppo_status']]} on offer**")
            if ui.clean(r["ppo_evidence"]):
                ui.quote(r["ppo_evidence"])
            if r["verified"] == "listing":
                ui.quiet("From the organiser's own listing on Unstop.")
            elif r["verified"] == "checked" and pd.notna(r["checked_at"]):
                ui.quiet(f"Confirmed on the competition page on {pd.to_datetime(r['checked_at']):%d %B}.")
            else:
                ui.quiet("Quoted from search results; not yet confirmed on the competition page.")
        elif r["verified"] == "checked":
            ui.quiet("The competition page doesn't mention a PPO or PPI.")
        else:
            ui.quiet("No PPO or PPI is mentioned in the listing.")
        st.subheader("Who can enter")
        if r["eligibility_level"] in FLAG:
            st.markdown(f'<span class="late">{FLAG[r["eligibility_level"]]}</span>',
                        unsafe_allow_html=True)
        ui.quiet(ui.clean(r["eligibility"]) or "Eligibility not stated.")
        if r["paid_entry"] == 1:
            st.markdown('<span class="late">This competition charges a registration fee.</span>',
                        unsafe_allow_html=True)
    with side:
        st.subheader("Key facts")
        d = r["days"]
        if r["deadline"] is not None and d is not None:
            when = ("closed" if d < 0 else "today" if d == 0 else f"in {d} {'day' if d == 1 else 'days'}")
            ui.quiet(f"Registration closes on {r['deadline'].day} {r['deadline']:%B %Y}, {when}.")
        else:
            ui.quiet("No registration deadline found yet.")
        if ui.clean(r["prize"]):
            ui.quiet(f"Prize: {ui.clean(r['prize'])}.")
        if ui.clean(r["team_size"]):
            ui.quiet(f"Team size: {ui.clean(r['team_size'])}.")
        ui.quiet(f"Area: {AREA.get(r['area'], 'General')}.")
        if on_unstop:
            ui.quiet("Listed on Unstop, which hosts the competition and its registration.")
        source = r["source_query"]
        ui.quiet(f"First found {pd.to_datetime(r['first_seen']):%d %B}"
                 + (f", through a search for \u201c{source}\u201d." if source and source not in ("routine", "unstop") else "."))


rows.inject()
if msg := st.session_state.pop("comp-msg", None):
    st.toast(msg)

df, last = load()
today = date.today()
if not df.empty:
    df["deadline"] = df["deadline"].map(lambda v: pd.to_datetime(v).date() if pd.notna(v) else None)
    df["days"] = df["deadline"].map(lambda d: (d - today).days if d is not None else None)
    df["is_new"] = pd.to_datetime(df["first_seen"]) >= pd.Timestamp(datetime.now()) - pd.Timedelta(days=2)
    df["cash"] = df["prize"].map(prize_value)
    df["bucket"] = [bucket(d, s) for d, s in zip(df["days"], df["status"])]

if st.session_state.get(FOCUS) and not df.empty and (df["id"] == st.session_state[FOCUS]).any():
    detail(df[df["id"] == st.session_state[FOCUS]].iloc[0])
    st.stop()

st.title("Case competitions")
if df.empty:
    ui.empty("No competitions yet. Use 'Find more' to read Unstop or search the web.")
    if st.button("Refresh from Unstop", type="primary"):
        refresh_unstop()
    st.stop()

open_df = df[df["bucket"] != "Closed"]
ppo_n = int(open_df["ppo_status"].isin(store.POSITIVE).sum())
week_n = int((open_df["bucket"] == "Closing this week").sum())
new_n = int(df["is_new"].sum())
sentence = (f"{len(open_df)} competitions are open. {ppo_n} offer a PPO or PPI, and {week_n} "
            f"close within a week")
sentence += f"; {ui.mark(f'{new_n} new')} in the last two days." if new_n else "."
ui.prose(sentence)
if last:
    ui.quiet(f"Last updated {pd.to_datetime(last):%d %B, %H:%M}.")

counts = {"all": len(open_df), "ppo": ppo_n, "week": week_n,
          "new": int(open_df["is_new"].sum())}
names = {"all": "All", "ppo": "PPO or PPI", "week": "Closing this week", "new": "New"}
pick = (st.segmented_control("Show", list(names), default="all", key="cc-pick",
                             format_func=lambda k: f"{names[k]} ({counts[k]})",
                             label_visibility="collapsed") or "all")

c1, c2, c3, c4 = st.columns([3, 1, 2, 1.25], vertical_alignment="center")
query = c1.text_input("Search", placeholder="Search competitions or organisers",
                      label_visibility="collapsed", key="cc-q")
areas = [a for a in AREA if a in set(df["area"].dropna())]
with c2.popover("Filters", icon=":material/tune:"):
    chosen = (st.pills("Area", areas, selection_mode="multi", default=areas,
                       format_func=AREA.get, key="cc-areas") if hasattr(st, "pills") else areas)
    free_only = st.toggle("Free entry only", key="cc-free")
    hide_flagged = st.toggle("Hide ones that may exclude MBA students", key="cc-flag")
    show_closed = st.toggle("Show closed ones", key="cc-closed")
with c3:
    sort = ui.choice("Sort", ["Closing soonest", "Newest", "Biggest prize"], "Closing soonest", "cc-sort")
with c4.popover("Find more", icon=":material/travel_explore:"):
    st.caption("Unstop lists most business and case competitions. Reading it is free.")
    if st.button("Refresh from Unstop", width="stretch", key="cc-refresh"):
        refresh_unstop()
    st.caption("Search the web for competitions run outside Unstop. Uses the model budget.")
    with st.form("cc-search", border=False):
        q = st.text_input("Web search", placeholder="e.g. marketing competitions with a PPO",
                          label_visibility="collapsed")
        if st.form_submit_button("Search the web", width="stretch") and q.strip():
            search_web(q.strip())

view = df if show_closed else df[df["bucket"] != "Closed"]
if pick == "ppo":
    view = view[view["ppo_status"].isin(store.POSITIVE)]
elif pick == "week":
    view = view[view["bucket"] == "Closing this week"]
elif pick == "new":
    view = view[view["is_new"]]
view = view[view["area"].isin(chosen or areas)]
if free_only:
    view = view[view["paid_entry"] != 1]
if hide_flagged:
    view = view[~view["eligibility_level"].isin(list(FLAG))]
if query:
    view = view[view["name"].str.contains(query, case=False, na=False)
                | view["organiser"].fillna("").str.contains(query, case=False)]
if view.empty:
    ui.empty("No competitions match these filters.")
    st.stop()

if sort == "Closing soonest":
    view = view.assign(order=[d if d is not None and d >= 0 else (100000 if d is None else 200000)
                              for d in view["days"]]).sort_values(["order", "name"])
elif sort == "Newest":
    view = view.sort_values("first_seen", ascending=False)
else:
    view = view.sort_values(["cash", "days"], ascending=[False, True])
view = view.reset_index(drop=True)

signature = f"{pick}|{query}|{sort}|{free_only}|{hide_flagged}|{show_closed}|{','.join(chosen or [])}"
size = rows.paging("cc-size", "cc-sig", signature)
shown = 0
if sort == "Closing soonest":
    for name in BUCKETS:
        part = view[view["bucket"] == name]
        if part.empty or shown >= size:
            continue
        rows.group(name, f"{len(part)}")
        for r in part.itertuples():
            if shown >= size:
                break
            comp_row(r, shown)
            shown += 1
else:
    rows.group("Newest first" if sort == "Newest" else "Biggest prizes first", f"{len(view)}")
    for r in view.head(size).itertuples():
        comp_row(r, shown)
        shown += 1
rows.more_button("cc-size", len(view) - shown, "cc-more")
