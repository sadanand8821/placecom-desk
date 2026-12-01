"""My day: a student's own morning view, and where they land."""
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import company_ranking, current_student, role_ranking

import pandas as pd
import streamlit as st
from sqlalchemy import select

from placecom import casecomps, cohort, news, programmes, progress, shortlist, signals, ui
from placecom import ui_rows as rows
from placecom.agents import job_matcher, prep_agent
from placecom.db import engine, job_listings, prep_briefs
from placecom.rankings import student_rankings
from placecom.roles import student_families

PPO = {"ppo": "PPO", "ppi": "PPI", "ppo_or_ppi": "PPO or PPI"}
STATUS = {"risk": "is at risk", "attention": "needs attention", "ready": "is in good shape"}
AREA_WORDS = [("product", ("product",)), ("marketing", ("marketing", "growth", "brand")),
              ("finance", ("finance", "fintech", "bank", "invest")),
              ("operations", ("operations", "supply", "logistics")),
              ("hr", ("hr ", "human resources", "people", "talent")),
              ("strategy", ("strategy", "consult", "business development", "program", "partnership")),
              ("tech", ("data", "analytics", " ai"))]
CSS = """
<style>
.mv-n{font-family:'Familjen Grotesk','Public Sans',sans-serif;font-size:1.6rem;font-weight:700;
color:var(--muted);line-height:1;font-variant-numeric:tabular-nums;}
.mv-n.first{color:var(--ink);}
.mv-t{font-family:'Familjen Grotesk','Public Sans',sans-serif;font-size:1.05rem;font-weight:600;
color:var(--ink);line-height:1.35;}
.mv-r{color:var(--muted);font-size:.91rem;line-height:1.45;margin:.12rem 0 .3rem;max-width:72ch;}
.sn{border-top:3px solid var(--ink);padding-top:.55rem;margin:1.3rem 0 .2rem;}
.sn-h{display:flex;align-items:baseline;gap:.5rem;}
.sn-h b{font-family:'Familjen Grotesk','Public Sans',sans-serif;font-size:1.1rem;color:var(--ink);}
.sn-h span{color:var(--muted);font-size:.86rem;}
.sn-i{display:flex;gap:.8rem;align-items:baseline;padding:.3rem 0;}
.sn-i .k{font-family:'Familjen Grotesk','Public Sans',sans-serif;font-weight:700;font-size:1.15rem;
min-width:2.4rem;font-variant-numeric:tabular-nums;color:var(--ink);}
.sn-i .k.good{color:var(--rise);}
.sn-i .k.warn{color:var(--fall);}
.sn-i .t{font-weight:600;color:var(--ink);line-height:1.3;}
.sn-i .s{color:var(--muted);font-size:.84rem;}
</style>
"""

sid, rec = current_student()
profile = rec["profile"]
first = ui.first_name(profile["full_name"])
years = (profile.get("total_experience_months") or 0) / 12
today, now = date.today(), datetime.now()


@st.cache_data(ttl=300, show_spinner=False)
def batch():
    from common import batch_readiness
    return batch_readiness()


@st.cache_data(ttl=120, show_spinner=False)
def comps():
    return casecomps.listing()


@st.cache_data(ttl=120, show_spinner=False)
def progs():
    return programmes.listing()


@st.cache_data(ttl=120, show_spinner=False)
def recent_signals(days: int):
    return signals.recent(days)


@st.cache_data(ttl=600, show_spinner=False)
def latest_news(company_ids: tuple) -> dict:
    """{company_id: its latest headline}, fetched side by side rather than one after another."""
    if not company_ids:
        return {}
    with ThreadPoolExecutor(max_workers=min(8, len(company_ids))) as pool:
        frames = list(pool.map(lambda c: news.for_company(c, limit=1), company_ids))
    return dict(zip(company_ids, frames))


def interest_areas() -> set[str]:
    text = " " + " ".join([r["title"] for r in rec["role_detail"]]
                          + [profile.get("primary_function") or ""]).lower() + " "
    return {area for area, words in AREA_WORDS if any(w in text for w in words)} | {"general"}


def qualifies(p) -> bool:
    lo, hi = p.experience_min, p.experience_max
    return (pd.isna(lo) or years >= lo) and (pd.isna(hi) or years <= hi)


def go(target: tuple) -> None:
    kind = target[0]
    if kind == "role":
        st.session_state[f"focus-{sid}"] = int(target[1])
        st.switch_page("views/roles.py")
    elif kind == "comp":
        st.session_state["cc-focus"] = int(target[1])
        st.switch_page("views/casecomps.py")
    elif kind == "prog":
        st.session_state["pg-focus"] = int(target[1])
        st.switch_page("views/programmes.py")
    elif kind == "company":
        st.session_state[f"co-focus-{sid}"] = int(target[1])
        st.switch_page("views/companies.py")
    elif kind == "plan":
        st.switch_page("views/plan.py")
    elif kind == "page":
        st.switch_page(target[1])


def days_to(value) -> int | None:
    return (pd.to_datetime(value).date() - today).days if pd.notna(value) else None


rows.inject()
st.markdown(CSS, unsafe_allow_html=True)
areas = interest_areas()
jobs = role_ranking(sid, profile)
grouped = job_matcher.deduplicate(jobs) if not jobs.empty else jobs
titles = ({int(j.job_id): (j.title, j.company) for j in jobs.itertuples()} if not jobs.empty else {})
cdf, pdf = comps(), progs()
b = batch()
me_row = b[b["student_id"] == sid].iloc[0] if not b.empty and (b["student_id"] == sid).any() else None

# ---------- next moves ----------
moves = []


def add(score, kind, title, reason, action):
    moves.append({"score": score, "kind": kind, "title": title, "reason": reason, "action": action})


with engine.connect() as conn:
    rk = pd.read_sql(select(student_rankings.c.item_id, student_rankings.c.label,
                            student_rankings.c.rank, student_rankings.c.ranked_on)
                     .where(student_rankings.c.student_id == sid, student_rankings.c.kind == "job",
                            student_rankings.c.ranked_on >= today - timedelta(days=7)), conn)
    briefed = [int(j) for (j,) in conn.execute(select(prep_briefs.c.job_id)
                                               .where(prep_briefs.c.student_id == sid)).all()]
new_roles = 0
if not rk.empty and rk["ranked_on"].nunique() >= 2:
    days = sorted(rk["ranked_on"].unique())
    cur, prev = rk[rk["ranked_on"] == days[-1]], rk[rk["ranked_on"] == days[-2]]
    for r in cur[(cur["rank"] <= 10) & ~cur["item_id"].isin(set(prev["item_id"]))].itertuples():
        new_roles += 1
        add(5 + (11 - r.rank) / 3, "New role", f"New in your top {r.rank}: {r.label}",
            "It entered your top 10 since yesterday.", ("role", r.item_id))

closing_ppo, comp_moves = None, 0
if not cdf.empty:
    open_c = cdf[(cdf["status"] != "closed") & cdf["area"].isin(areas)]
    for r in open_c.sort_values("deadline").itertuples():
        d = days_to(r.deadline)
        if d is None or d < 0 or d > 7 or comp_moves >= 3:
            continue
        ppo = r.ppo_status in PPO
        if not ppo and d > 3:
            continue
        if ppo and closing_ppo is None:
            closing_ppo = pd.to_datetime(r.deadline).date()
        comp_moves += 1
        add((5 if ppo else 3) + (7 - d) / 2, "Competition",
            f"{r.name} closes {'today' if d == 0 else 'tomorrow' if d == 1 else f'in {d} days'}",
            f"{r.organiser or 'Organiser not stated'}. "
            + (f"Offers a {PPO[r.ppo_status]}." if ppo else "No PPO mentioned."), ("comp", r.id))

prog_open = 0
if not pdf.empty:
    for r in pdf.itertuples():
        if r.status == "closed" or not qualifies(r):
            continue
        prog_open += 1
        dc, do = days_to(r.window_close), days_to(r.window_open)
        fresh = pd.to_datetime(r.first_seen) >= pd.Timestamp(now - timedelta(days=2))
        if r.status == "open" and dc is not None and 0 <= dc <= 14:
            add(4 + (14 - dc) / 4, "Programme", f"{r.name} at {r.company} closes in {dc} days",
                "You qualify on experience.", ("prog", r.id))
        elif r.status == "upcoming" and do is not None and 0 <= do <= 14:
            add(4 + (14 - do) / 4, "Programme", f"{r.name} at {r.company} opens in {do} days",
                "You qualify on experience.", ("prog", r.id))
        elif fresh:
            add(3.5, "Programme", f"New: {r.name} at {r.company}", "You qualify on experience.",
                ("prog", r.id))

for jid in briefed:
    saved = prep_agent.cached(jid, sid)
    if not saved or jid not in titles:
        continue
    plan = saved["brief"].get("study_plan") or []
    total = sum(i["hours"] for i in plan)
    done_topics = progress.done_topics(sid, jid)
    done = sum(i["hours"] for i in plan if i["topic"] in done_topics)
    if total and done < total:
        t, c = titles[jid]
        add(3 + 2 * done / total, "Preparation", f"Keep preparing for {t} at {c}",
            f"{done} of {total} study hours done.", ("role", jid))

pending = cohort.pending_for(sid)
if pending:
    add(4.5, "From the placecom",
        f"The placecom suggested {len(pending)} {'title' if len(pending) == 1 else 'titles'} for you",
        ", ".join(p["title"] for p in pending[:2]) + ".", ("plan",))
if me_row is not None:
    if me_row["dead"]:
        dead = me_row["dead"]
        add(4, "Your plan", "Rethink a title",
            f"{', '.join(dead[:2])} {'has' if len(dead) == 1 else 'have'} no postings at tracked companies.",
            ("plan",))
    if me_row["conflicts"] >= 3:
        add(3, "Your plan", "Fix your documents",
            f"{me_row['conflicts']} places where your resume and one-pager disagree.", ("plan",))
# ---------- shortlist ----------
def within(value, days: int) -> bool:
    if value is None or pd.isna(value):
        return False
    ts = pd.to_datetime(value)
    if ts.tzinfo is not None:
        ts = ts.tz_convert(datetime.now().astimezone().tzinfo).tz_localize(None)
    return ts >= pd.Timestamp(datetime.now() - timedelta(days=days))


picks = shortlist.get(sid)
try:
    ranked_all = company_ranking(sid, profile).reset_index(drop=True)
except ValueError:
    ranked_all = pd.DataFrame()
sl_moves = []
if picks and not ranked_all.empty:
    names = {int(c): n for c, n in zip(ranked_all["company_id"], ranked_all["company"])}
    order = {c: i for i, c in enumerate(picks)}
    sig3 = recent_signals(3)
    if not sig3.empty:
        risen = set(sig3[sig3["kind"].isin(["surge", "started_hiring"])
                         & sig3["role_family"].isin(set(student_families(sid)))]["company"])
        for cid in picks:
            if names.get(cid) in risen:
                sl_moves.append((5.5 - order[cid] / 10, f"{names[cid]} is hiring more for your roles",
                                 "Its postings for your roles rose in the last few days.",
                                 ("company", cid)))
    here = jobs[jobs["company_id"].isin(picks)] if not jobs.empty else jobs
    if not here.empty:
        with engine.connect() as conn:
            seen = dict(conn.execute(select(job_listings.c.job_id, job_listings.c.first_seen)
                                     .where(job_listings.c.job_id.in_(
                                         [int(j) for j in here["job_id"]]))).all())
        for cid in picks:
            fresh = [j for j in here[here["company_id"] == cid].drop_duplicates("title").itertuples()
                     if within(seen.get(int(j.job_id)), 2)]
            if fresh:
                more = f", and {len(fresh) - 1} more" if len(fresh) > 1 else ""
                sl_moves.append((5.2 - order[cid] / 10,
                                 f"New at {names.get(cid, fresh[0].company)}: {fresh[0].title}{more}",
                                 "A new role at a company on your shortlist.",
                                 ("role", int(fresh[0].job_id))))
    heads = latest_news(tuple(picks))
    for cid in picks:
        item = heads.get(cid, pd.DataFrame())
        if not item.empty and within(item.iloc[0]["published"], 2):
            sl_moves.append((3.6 - order[cid] / 10,
                             f"{names.get(cid, 'A shortlisted company')} in the news",
                             str(item.iloc[0]["title"]), ("company", cid)))
for score, title, reason, action in sorted(sl_moves, key=lambda m: -m[0])[:3]:
    add(score, "Your shortlist", title, reason, action)
moves.sort(key=lambda m: -m["score"])

# ---------- greeting and opening ----------
part = "morning" if now.hour < 12 else "afternoon" if now.hour < 17 else "evening"
st.title(f"Good {part}, {first}")
clauses = []
if new_roles:
    clauses.append(f"{ui.mark(f'{new_roles} new ' + ('role' if new_roles == 1 else 'roles'))} "
                   f"{'fits' if new_roles == 1 else 'fit'} you")
if closing_ppo:
    clauses.append(f"a competition with a PPO closes on {closing_ppo:%A}")
if prog_open:
    clauses.append(f"{prog_open} {'programme' if prog_open == 1 else 'programmes'} you qualify for "
                   f"{'is' if prog_open == 1 else 'are'} open or coming up")
if clauses:
    sentence = (clauses[0] if len(clauses) == 1 else
                ", ".join(clauses[:-1]) + ", and " + clauses[-1])
    ui.prose(sentence[:1].upper() + sentence[1:] + ".")
else:
    ui.prose("A quiet day: nothing new since yesterday. Your roles, competitions and programmes are below.")

if me_row is not None:
    reason = (f": {me_row['reasons'][0]}" if me_row["reasons"] else "")
    s1, s2 = st.columns([5, 1.3], vertical_alignment="center")
    s1.markdown(f'<p class="quiet">Your plan {STATUS[me_row["status"]]}{ui.esc(reason)}.</p>',
                unsafe_allow_html=True)
    if me_row["status"] != "ready" and s2.button("Open my plan", key="md-plan", width="stretch"):
        go(("plan",))

# ---------- next moves ----------
st.header("Your next moves")
if not moves:
    ui.empty("Nothing needs doing today. New moves appear here as roles, deadlines and "
             "programmes come up.")
for i, m in enumerate(moves[:6], 1):
    a, bcol, c = st.columns([0.45, 6.2, 1.3], vertical_alignment="center")
    a.markdown(f'<div class="mv-n{" first" if i == 1 else ""}">{i}</div>', unsafe_allow_html=True)
    bcol.markdown(f'<div class="mv-t">{ui.esc(ui.clean(m["title"]))}</div>'
                  f'<div class="mv-r">{ui.esc(ui.clean(m["reason"]))}</div>'
                  f'<div class="rw-tags"><span class="soft">{ui.esc(m["kind"])}</span></div>',
                  unsafe_allow_html=True)
    if c.button("Open", key=f"md-move-{i}", width="stretch", type="primary" if i == 1 else "secondary"):
        go(m["action"])
    st.markdown('<div class="rw-rule"></div>', unsafe_allow_html=True)

# ---------- snapshots ----------


def snapshot(title: str, note: str, items: list, see_all: tuple, key: str) -> None:
    st.markdown(f'<div class="sn"><div class="sn-h"><b>{ui.esc(title)}</b><span>{ui.esc(note)}</span>'
                f'</div></div>', unsafe_allow_html=True)
    if not items:
        ui.quiet("Nothing here yet.")
    for n, (k, cls, t, s, action) in enumerate(items):
        a, bcol = st.columns([5, 1], vertical_alignment="center")
        a.markdown(f'<div class="sn-i"><span class="k {cls}">{ui.esc(k)}</span><div>'
                   f'<div class="t">{ui.esc(ui.clean(t))}</div><div class="s">{ui.esc(s)}</div>'
                   f'</div></div>', unsafe_allow_html=True)
        if bcol.button("Open", key=f"{key}-{n}", type="tertiary"):
            go(action)
    if st.button("See all", key=f"{key}-all", icon=":material/arrow_forward:"):
        go(see_all)


st.header("At a glance")
left, right = st.columns(2, gap="large")
with left:
    top = grouped.head(3) if not grouped.empty else grouped
    snapshot("Your top roles", f"{len(grouped)} open" if not grouped.empty else "",
             [(str(int(round(r.score))), "good" if r.score >= 85 else "", r.title, r.company,
               ("role", r.job_id)) for r in top.itertuples()] if not top.empty else [],
             ("page", "views/roles.py"), "md-roles")
    if not cdf.empty:
        soon = cdf[(cdf["status"] != "closed") & cdf["area"].isin(areas)].sort_values("deadline")
        soon = soon[[d is not None and d >= 0 for d in soon["deadline"].map(days_to)]].head(3)
    else:
        soon = cdf
    snapshot("Competitions closing soon", "in your areas",
             [(f"{days_to(r.deadline)}d", "warn" if days_to(r.deadline) <= 3 else "", r.name,
               (PPO.get(r.ppo_status, "") + ", " if r.ppo_status in PPO else "") + (r.organiser or ""),
               ("comp", r.id)) for r in soon.itertuples()] if not soon.empty else [],
             ("page", "views/casecomps.py"), "md-comps")
with right:
    try:
        ranked = company_ranking(sid, profile)
    except ValueError:
        ranked = pd.DataFrame()
    fams = set(student_families(sid))
    sig = recent_signals(7)
    up = (set(sig[sig["kind"].isin(["surge", "started_hiring"]) & sig["role_family"].isin(fams)]["company"])
          if not sig.empty else set())
    if picks and not ranked_all.empty:
        pos = {int(c): i for i, c in enumerate(ranked_all["company_id"])}
        mine_c = [ranked_all.iloc[pos[c]] for c in picks if c in pos][:3]
        snapshot("Your shortlist", f"{len(picks)} of {shortlist.LIMIT}",
                 [(f"#{n}", "good" if r["company"] in up else "", r["company"],
                   f"Ranked {pos[int(r['company_id'])] + 1} for your roles, "
                   f"{int(r['relevant'])} postings" + (", rising" if r["company"] in up else ""),
                   ("company", int(r["company_id"]))) for n, r in enumerate(mine_c, 1)],
                 ("page", "views/companies.py"), "md-cos")
    else:
        topc = ranked.head(3) if not ranked.empty else ranked
        snapshot("Companies hiring for you", "hiring more this week" if up else "best matches",
                 [(str(int(round(r.score))), "good" if r.company in up else "", r.company,
                   f"{int(r.relevant)} postings for your roles" + (", rising" if r.company in up else ""),
                   ("company", r.company_id)) for r in topc.itertuples()] if not topc.empty else [],
                 ("page", "views/companies.py"), "md-cos")
    if not pdf.empty:
        mine = [r for r in pdf.itertuples() if r.status != "closed" and qualifies(r)]
        mine.sort(key=lambda r: (r.status != "open", -(pd.to_datetime(r.first_seen).value)))
    else:
        mine = []
    snapshot("Programmes you qualify for", f"{len(mine)} open or coming up",
             [("\u2713", "good", r.name, r.company or "", ("prog", r.id)) for r in mine[:3]],
             ("page", "views/programmes.py"), "md-progs")
