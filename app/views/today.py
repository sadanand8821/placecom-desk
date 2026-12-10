"""Today, for the placecom: what to do this morning, ranked, then what changed overnight."""
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common  # noqa: F401

import pandas as pd
import streamlit as st
from sqlalchemy import desc, select

from placecom import casecomps, cohort, news, pipeline, programmes, signals, students, targets, ui
from placecom import ui_rows as rows
from placecom.activity import agent_events
from placecom.agents.company_discovery import discoveries
from placecom.db import companies, engine
from placecom.rankings import student_rankings
from placecom.roles import cohort_entries, overview

PPO = {"ppo": "PPO", "ppi": "PPI", "ppo_or_ppi": "PPO or PPI"}
RISING = {"surge", "started_hiring"}
AG_CSS = """
<style>
.ag-n{font-family:'Familjen Grotesk','Public Sans',sans-serif;font-size:1.75rem;font-weight:700;
color:var(--muted);line-height:1;font-variant-numeric:tabular-nums;}
.ag-n.first{color:var(--ink);}
.ag-t{font-family:'Familjen Grotesk','Public Sans',sans-serif;font-size:1.08rem;font-weight:600;
color:var(--ink);line-height:1.35;}
.ag-r{color:var(--muted);font-size:.92rem;line-height:1.45;margin:.15rem 0 .35rem;max-width:78ch;}
.pulse{display:flex;flex-wrap:wrap;border-top:1px solid var(--rule);border-bottom:1px solid var(--rule);
margin:.5rem 0 1.2rem;}
.pulse div{padding:.75rem 1.4rem .75rem 0;margin-right:1.4rem;border-right:1px solid var(--rule);}
.pulse div:last-child{border-right:none;}
.pulse b{display:block;font-family:'Familjen Grotesk','Public Sans',sans-serif;font-size:1.55rem;
font-weight:700;color:var(--ink);font-variant-numeric:tabular-nums;line-height:1.1;}
.pulse .warn b{color:var(--fall);}
.pulse span{color:var(--muted);font-size:.84rem;}
</style>
"""


@st.cache_data(ttl=300, show_spinner="Preparing today")
def load() -> dict:
    with engine.connect() as conn:
        co_ids = dict(conn.execute(select(companies.c.name, companies.c.company_id)).all())
        disc = pd.read_sql(
            select(discoveries.c.discovered_on, discoveries.c.term, companies.c.name.label("company"))
            .select_from(discoveries.join(companies, discoveries.c.company_id == companies.c.company_id))
            .where(discoveries.c.discovered_on >= date.today() - timedelta(days=7)), conn)
        last = conn.execute(select(agent_events.c.at).where(
            agent_events.c.agent == "run", agent_events.c.event == "ok",
            agent_events.c.pipeline.like("scheduled%")).order_by(desc(agent_events.c.id)).limit(1)).scalar()
        ranks = pd.read_sql(select(student_rankings.c.student_id, student_rankings.c.item_id,
                                   student_rankings.c.label, student_rankings.c.rank,
                                   student_rankings.c.ranked_on)
                            .where(student_rankings.c.kind == "job",
                                   student_rankings.c.ranked_on >= date.today() - timedelta(days=7)), conn)
    return {"entries": cohort_entries(), "ov": overview(), "co_ids": co_ids, "disc": disc,
            "last": last, "ranks": ranks, "sig": signals.recent(3), "comps": casecomps.listing(),
            "progs": programmes.listing(), "due": pipeline.due_follow_ups(),
            "owners": pipeline.ownership_map(), "batch": common.batch_readiness(),
            "coord": cohort.coordinator_map(), "roster": students.listing()}

@st.cache_data(ttl=300, show_spinner=False)
def target_week() -> list[dict]:
    return targets.week_alerts()
def first_name(full) -> str:
    return ui.first_name(full) if full else ""


def go(target: tuple) -> None:
    kind = target[0]
    if kind == "page":
        st.switch_page(target[1])
    elif kind == "company":
        st.session_state["student_id"] = target[1]
        st.session_state[f"co-focus-{target[1]}"] = int(target[2])
        st.switch_page("views/companies.py")
    elif kind == "target":
        st.session_state["tg-company"] = int(target[1])
        st.switch_page("views/targets.py")
    elif kind == "role":
        st.session_state["student_id"] = target[1]
        st.session_state[f"focus-{target[1]}"] = int(target[2])
        st.switch_page("views/roles.py")
    elif kind == "comp":
        st.session_state["cc-focus"] = int(target[1])
        st.switch_page("views/casecomps.py")
    elif kind == "prog":
        st.session_state["pg-focus"] = int(target[1])
        st.switch_page("views/programmes.py")
    elif kind == "plan":
        st.session_state["student_id"] = target[1]
        st.switch_page("views/plan.py")


rows.inject()
st.markdown(AG_CSS, unsafe_allow_html=True)
data = load()
entries, ov, roster = data["entries"], data["ov"], data["roster"]
names = dict(zip(roster["student_id"], roster["full_name"])) if not roster.empty else {}
today = date.today()


def label(key: str) -> str:
    if key in entries:
        term, domain = entries[key]
        return f"{term} in {domain}" if domain else term
    return key.replace("_", " ").capitalize()


# ---------- header and who is looking ----------
h1, h2 = st.columns([4, 1.4], vertical_alignment="bottom")
h1.title(f"{today:%A}, {today.day} {today:%B}")
members = pipeline.member_list()
member_names = list(members["name"]) if not members.empty else []
if st.session_state.get("member_locked") and st.session_state.get("member") in member_names:
    me = st.session_state["member"]
    h2.caption(f"Signed in as {me}")
else:
    choice = h2.selectbox("Viewing as", ["Whole placecom"] + member_names, key="today-me",
                          label_visibility="collapsed")
    me = None if choice == "Whole placecom" else choice

# ---------- build the agenda ----------
items = []


def add(score, kind, title, reason, action=None, mine=False):
    items.append({"score": score + (3 if mine else 0), "kind": kind, "title": title,
                  "reason": reason, "action": action, "mine": mine})


due = data["due"]
for r in (due.itertuples() if not due.empty else []):
    d = pd.to_datetime(r.next_action_date).date()
    late = (today - d).days
    when = "Due today" if late <= 0 else f"Overdue by {late} {'day' if late == 1 else 'days'}"
    nxt = f" Next step: {r.next_action}." if isinstance(r.next_action, str) and r.next_action else ""
    add(6 + min(late, 7), "Follow-up", f"Follow up with {r.contact or r.company}",
        f"{r.company}. {when}.{nxt}", ("Open pipeline", ("page", "views/pipeline.py")),
        mine=bool(me) and r.owner == me)

sig = data["sig"]
rising = sig[sig["kind"].isin(RISING)] if not sig.empty else sig
for company, group in (rising.groupby("company") if not rising.empty else []):
    delta = int((group["current"] - group["previous"]).sum())
    fams = list(group["role_family"])
    wanting = ov[ov["key"].isin(fams)] if not ov.empty else ov
    sids = list(dict.fromkeys(wanting["student_id"])) if not wanting.empty else []
    cid = data["co_ids"].get(company)
    owner = data["owners"].get(int(cid)) if cid else None
    who = ", ".join(first_name(names.get(s)) for s in sids[:4]) or "no student yet"
    ownership = (f" You own {company}." if me and owner == me else
                 f" Owner: {owner}." if owner else " No placecom owner yet.")
    add(5 + min(delta, 20) / 4 + len(sids), "Hiring up",
        f"{company} is hiring more: {delta} more {label(fams[0])} roles",
        f"Matters to {who}.{ownership}",
        ("Open company", ("company", sids[0], cid)) if sids and cid else None,
        mine=bool(me) and owner == me)

ranks = data["ranks"]
if not ranks.empty:
    for sid, g in ranks.groupby("student_id"):
        days = sorted(g["ranked_on"].unique())
        if len(days) < 2:
            continue
        cur, prev = g[g["ranked_on"] == days[-1]], g[g["ranked_on"] == days[-2]]
        for r in cur[(cur["rank"] <= 10) & ~cur["item_id"].isin(set(prev["item_id"]))].itertuples():
            add(4 + (11 - r.rank) / 3, "New role",
                f"New top-{r.rank} role for {first_name(names.get(sid))}: {r.label}",
                "It entered their top 10 since yesterday.", ("Open role", ("role", sid, r.item_id)),
                mine=bool(me) and data["coord"].get(sid) == me)

comps = data["comps"]
if not comps.empty:
    for r in comps.itertuples():
        if r.status == "closed" or r.ppo_status not in PPO or pd.isna(r.deadline):
            continue
        d = (pd.to_datetime(r.deadline).date() - today).days
        if 0 <= d <= 5:
            add(5 + (5 - d), "Competition",
                f"{r.name} closes {'today' if d == 0 else f'in {d} days'} and offers a {PPO[r.ppo_status]}",
                f"{r.organiser or 'Organiser not stated'}. Worth sharing with students interested in "
                f"{(r.area or 'general').replace('_', ' ')}.", ("Open", ("comp", r.id)))

progs, batch = data["progs"], data["batch"]
years = list(batch["years"]) if not batch.empty else []
if not progs.empty:
    for r in progs.itertuples():
        when, d = None, None
        if r.status == "open" and pd.notna(r.window_close):
            d = (pd.to_datetime(r.window_close).date() - today).days
            when = "closes"
        elif r.status == "upcoming" and pd.notna(r.window_open):
            d = (pd.to_datetime(r.window_open).date() - today).days
            when = "opens"
        if when and d is not None and 0 <= d <= 7:
            lo, hi = r.experience_min, r.experience_max
            qualify = sum(1 for y in years if (pd.isna(lo) or y >= lo) and (pd.isna(hi) or y <= hi))
            add(4 + (7 - d) / 2 + qualify / 2, "Programme",
                f"{r.name} at {r.company} {when} {'today' if d == 0 else f'in {d} days'}",
                f"{qualify} of {len(years)} students qualify on experience.", ("Open", ("prog", r.id)))

if not batch.empty:
    for r in batch[batch["status"] == "risk"].itertuples():
        add(6, "Student", f"Help {r.name}",
            (r.reasons[0][:1].upper() + r.reasons[0][1:] + ".") if r.reasons else "At risk.",
            ("Open plan", ("plan", r.student_id)), mine=bool(me) and r.coordinator == me)

items.sort(key=lambda x: -x["score"])
agenda = items[:7]

# ---------- briefing ----------
parts = []
if not rising.empty:
    top = rising.assign(delta=rising["current"] - rising["previous"]).sort_values("delta").iloc[-1]
    parts.append(f"{ui.esc(top['company'])} posted {ui.mark(str(int(top['delta'])) + ' more')} "
                 f"{ui.esc(label(top['role_family']))} roles than before.")
if not due.empty:
    parts.append(f"{len(due)} {'follow-up is' if len(due) == 1 else 'follow-ups are'} due.")
closing = sum(1 for it in items if it["kind"] == "Competition")
if closing:
    parts.append(f"{closing} {'competition' if closing == 1 else 'competitions'} with a PPO or PPI "
                 "close within five days.")
risk_n = int((batch["status"] == "risk").sum()) if not batch.empty else 0
if risk_n:
    parts.append(f"{risk_n} {'student is' if risk_n == 1 else 'students are'} at risk.")
ui.prose(" ".join(parts) or "A quiet morning: nothing urgent changed overnight, and nothing is due.")

# ---------- the agenda ----------
st.header("Today's agenda")
if not agenda:
    ui.empty("Nothing needs doing right now. New items appear here as hiring changes, deadlines "
             "approach and follow-ups fall due.")
for i, it in enumerate(agenda, 1):
    a, b, c = st.columns([0.45, 6.2, 1.35], vertical_alignment="center")
    a.markdown(f'<div class="ag-n{" first" if i == 1 else ""}">{i}</div>', unsafe_allow_html=True)
    tags = [(it["kind"], "soft")] + ([("Yours", "good")] if it["mine"] else [])
    chips = "".join(f'<span class="{cl}">{ui.esc(t)}</span>' for t, cl in tags)
    b.markdown(f'<div class="ag-t">{ui.esc(ui.clean(it["title"]))}</div>'
               f'<div class="ag-r">{ui.esc(ui.clean(it["reason"]))}</div>'
               f'<div class="rw-tags">{chips}</div>', unsafe_allow_html=True)
    if it["action"] and c.button(it["action"][0], key=f"ag-{i}", width="stretch",
                                 type="primary" if i == 1 else "secondary"):
        go(it["action"][1])
    st.markdown('<div class="rw-rule"></div>', unsafe_allow_html=True)
if len(items) > 7:
    ui.quiet(f"{len(items) - 7} more items are waiting; they move up as these are dealt with.")

# ---------- since yesterday ----------
st.header("Since yesterday")
tw = target_week()
if tw:
    rows.group("Target companies this week", f"{len(tw)} {'item' if len(tw) == 1 else 'items'}")
    for i, a in enumerate(tw[:8]):
        on = a["on"]
        left = rows.date_block(on.strftime("%d") if on else "-", on.strftime("%b") if on else "")
        main = rows.main_block(a["company"], a["text"],
                               [("Follow-up" if a["kind"] == "follow_up" else "Hiring",
                                 "soft" if a["kind"] == "follow_up" else "good")])
        c1, c2, c3 = st.columns([0.85, 5.3, 1.0], vertical_alignment="center")
        c1.markdown(left, unsafe_allow_html=True)
        c2.markdown(main, unsafe_allow_html=True)
        if c3.button("Open", key=f"tw-{i}"):
            go(("target", a["company_id"]))
t1, t2, t3, t4 = st.tabs(["Hiring changes", "New roles", "New opportunities", "Companies added"])
with t1:
    recent = sig[sig["detected_on"] >= today - timedelta(days=2)] if not sig.empty else sig
    if recent.empty:
        ui.empty("No hiring changes in the last two days. They appear once counts move by at "
                 "least three postings and half again.")
    else:
        recent = recent.assign(delta=recent["current"] - recent["previous"])
        scale = max(1, int(recent["delta"].abs().max()))
        ui.ledger([[(ui.esc(r.company), "strong"), ui.esc(label(r.role_family)),
                    f"{r.previous} \u2192 {r.current}",
                    (ui.bar(abs(r.delta) / scale, "fall" if r.delta < 0 else "rise"), "opt"),
                    ui.delta(r.delta),
                    (ui.esc(", ".join(first_name(n) for n in ov[ov["key"] == r.role_family]["student"].unique()) or "\u2014"), "opt soft")]
                   for r in recent.sort_values("delta", key=abs, ascending=False).itertuples()],
                  "1.3fr 1.9fr 5.5rem 1fr 3.5rem 1.2fr",
                  header=["Company", "Role", "Postings", "", "Change", "Matters to"])
with t2:
    new_by = [it for it in items if it["kind"] == "New role"]
    if not new_by:
        ui.empty("No new roles entered a student's top 10 since yesterday's ranking.")
    else:
        ui.ledger([[(ui.esc(it["title"].split(": ")[0]), "strong"),
                    (ui.esc(it["title"].split(": ", 1)[1] if ": " in it["title"] else ""), "wrap")]
                   for it in new_by], "1.2fr 3fr")
with t3:
    cutoff = pd.Timestamp(datetime.now() - timedelta(days=2))
    new_c = comps[pd.to_datetime(comps["first_seen"]) >= cutoff] if not comps.empty else comps
    new_p = progs[pd.to_datetime(progs["first_seen"]) >= cutoff] if not progs.empty else progs
    if new_c.empty and new_p.empty:
        ui.empty("No new competitions or programmes in the last two days.")
    if not new_c.empty:
        rows.group("Competitions", f"{len(new_c)} new")
        ui.ledger([[(ui.esc(r.name), "strong wrap"), (ui.esc(r.organiser or ""), "soft wrap"),
                    (PPO.get(r.ppo_status, ""), "")] for r in new_c.head(10).itertuples()],
                  "2fr 2fr 6rem")
    if not new_p.empty:
        rows.group("Programmes", f"{len(new_p)} new")
        ui.ledger([[(ui.esc(r.name), "strong wrap"), (ui.esc(r.company or ""), "soft")]
                   for r in new_p.head(10).itertuples()], "2.5fr 1.5fr")
with t4:
    disc = data["disc"]
    if disc.empty:
        ui.empty("Discovery hasn't added companies this week.")
    else:
        ui.ledger([[(ui.esc(r.company), "strong"), (ui.esc(r.term), "soft"),
                    (f"{r.discovered_on.day} {r.discovered_on:%b}", "soft")]
                   for r in disc.sort_values("discovered_on", ascending=False).itertuples()],
                  "1.5fr 2fr 5rem", header=["Company", "Added for", "When"])

# ---------- the cohort pulse ----------
st.header("Cohort pulse")
n = {k: int((batch["status"] == k).sum()) for k in ("ready", "attention", "risk")} if not batch.empty else {"ready": 0, "attention": 0, "risk": 0}
open_c = comps[comps["status"] != "closed"] if not comps.empty else comps
week_c = sum(1 for r in open_c.itertuples() if pd.notna(r.deadline)
             and 0 <= (pd.to_datetime(r.deadline).date() - today).days <= 7) if not open_c.empty else 0
prog_open = int((progs["status"] == "open").sum()) if not progs.empty else 0
pulse = [(n["ready"], "ready", ""), (n["attention"], "need attention", ""),
         (n["risk"], "at risk", "warn" if n["risk"] else ""), (len(open_c), "competitions open", ""),
         (week_c, "close this week", ""), (prog_open, "programmes open", "")]
st.markdown('<div class="pulse">' + "".join(f'<div class="{c}"><b>{v}</b><span>{ui.esc(t)}</span></div>'
                                            for v, t, c in pulse) + "</div>", unsafe_allow_html=True)
p1, p2, _ = st.columns([1.2, 1.4, 4])
if p1.button("Open cohort", key="pulse-cohort"):
    st.switch_page("views/cohort.py")
if p2.button("Open competitions", key="pulse-comps"):
    st.switch_page("views/casecomps.py")

# ---------- news, last ----------
st.header("In the news")
top_news = news.top(hours=36, limit=5)
if top_news.empty:
    ui.empty("No hiring news collected in the last day and a half.")
else:
    ui.ledger([[(f'<a href="{ui.esc(r.url)}" target="_blank" rel="noopener">{ui.esc(r.title)}</a>', "wrap strong"),
                (ui.esc(f"{r.source}, {news.when_label(r.when)}"), "soft wrap")]
               for r in top_news.itertuples()], "4fr 1.4fr")
if st.button("All hiring news", key="today-news"):
    st.switch_page("views/news.py")

if data["last"]:
    ui.quiet(f"The agents last ran at {pd.to_datetime(data['last']):%H:%M} on "
             f"{pd.to_datetime(data['last']).day} {pd.to_datetime(data['last']):%B}. "
             "This page refreshes every five minutes.")
