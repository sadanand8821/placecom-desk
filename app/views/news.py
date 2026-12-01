"""Hiring news: headlines from public feeds about hiring that matters to MBA students."""
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common  # noqa: F401

import pandas as pd
import streamlit as st
from sqlalchemy import desc, select

from placecom import news, ui
from placecom.activity import Run, agent_events
from placecom.budget import BudgetExceeded
from placecom.clients import get_llm
from placecom.db import engine
from placecom.graphs.news import build_news_graph

KIND = {"hiring_plans": "Hiring plans", "campus": "Campus placements", "programme": "Programmes",
        "freeze_or_layoffs": "Freezes and layoffs", "appointment": "Leadership moves",
        "other": "Other"}
MODE = "mock" if os.environ.get("RUN_MODE") == "mock" else "cheap"


@st.cache_data(ttl=60, show_spinner=False)
def load(days: int):
    with engine.connect() as conn:
        last = conn.execute(select(agent_events.c.at).where(
            agent_events.c.agent == "run", agent_events.c.event == "ok",
            agent_events.c.pipeline.in_(["news", "scheduled_news"]))
            .order_by(desc(agent_events.c.id)).limit(1)).scalar()
    return news.listing(days), last


if msg := st.session_state.pop("news-msg", None):
    st.toast(msg)

st.title("Hiring news")
c1, c2 = st.columns([4, 1.2])
period = c1.selectbox("Period", ["Today", "Last 3 days", "Last 7 days"], index=1,
                      label_visibility="collapsed")
days = {"Today": 1, "Last 3 days": 3, "Last 7 days": 7}[period]
if c2.button("Check feeds now", width="stretch"):
    run = Run("news", mode=MODE, llm_calls=6, tokens=30000)
    try:
        with st.spinner("Reading the news feeds and sorting the headlines"):
            final = build_news_graph(run, get_llm(run.budget)).invoke({"max_batches": 4})
        st.session_state["news-msg"] = f"{final.get('new', 0)} new headlines, {final.get('scored', 0)} sorted."
    except BudgetExceeded as e:
        st.session_state["news-msg"] = f"Stopped at the budget: {e}"
    except Exception as e:
        st.session_state["news-msg"] = f"The check didn't finish: {ui.clean(e)}"
    finally:
        run.finish()
    load.clear()
    st.rerun()

df, last = load(days)
if df.empty:
    ui.empty("No hiring news yet for this period. Feeds are checked every three hours, or use "
             "'Check feeds now'.")
    st.stop()

ui.prose(f"{len(df)} items from {df['source'].nunique()} sources."
         + (f" Last checked {pd.to_datetime(last):%d %B, %H:%M}." if last else ""), "quiet")

f1, f2, f3 = st.columns([3, 1.3, 1.6])
kinds = [k for k in KIND if k in set(df["kind"].dropna())]
chosen = (f1.pills("Kind", kinds, selection_mode="multi", default=kinds, format_func=KIND.get,
                   label_visibility="collapsed") if hasattr(st, "pills") else kinds)
tracked = f2.toggle("Tracked companies")
show_low = f2.toggle("Less relevant too")
query = f3.text_input("Search", placeholder="Search headlines", label_visibility="collapsed")

view = df[df["kind"].isin(chosen or kinds)]
if tracked:
    view = view[view["company_id"].notna()]
if not show_low:
    view = view[view["mba_relevance"] != "low"]
if query:
    view = view[view["title"].str.contains(query, case=False, na=False)
                | view["company_name"].fillna("").str.contains(query, case=False)]
if view.empty:
    ui.empty("No headlines match these filters.")
    st.stop()

view = view.sort_values(["when", "rank"], ascending=[False, False])
for day, group in view.groupby(view["when"].dt.date, sort=False):
    ui.day(f"{day:%A}, {day.day} {day:%B}")
    rows = []
    for r in group.sort_values("rank", ascending=False).itertuples():
        link = f'<a href="{ui.esc(r.url)}" target="_blank" rel="noopener">{ui.esc(r.title)}</a>'
        more = f", and {int(r.also_covered)} more" if r.also_covered else ""
        rows.append([(link, "wrap strong"), (ui.esc(r.summary or ""), "wrap soft opt"),
                     (ui.esc(KIND.get(r.kind, "")), "soft opt"),
                     (ui.esc(f"{r.source}{more}, {news.when_label(r.when)}"), "soft wrap")])
    ui.ledger(rows, "2.3fr 2.4fr 1.1fr 1.3fr")
ui.quiet("Headlines link to the original articles. Each summary is written by the model from "
         "the headline and the feed's short description, not from the article itself.")
