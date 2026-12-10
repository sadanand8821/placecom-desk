"""Companies ranked for the student: who is hiring for their target roles, and why."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import company_ranking, crust, current_student, role_ranking

import pandas as pd
import streamlit as st
from streamlit_sortables import sort_items
from sqlalchemy import func, insert, select

from placecom import news, pipeline, shortlist, signals, ui
from placecom.agents import job_lister
from placecom import ui_rows as rows
from placecom.db import alumni, companies, engine, hiring_snapshots
from placecom.roles import cohort_entries, student_families

SECTOR = {"consulting": "Consulting", "bfsi": "Banking and finance", "fintech": "Fintech",
          "tech_media": "Tech and media", "ecommerce": "E-commerce", "fmcg": "FMCG",
          "pharma_health": "Pharma and health", "conglomerate": "Conglomerate",
          "discovered": "Discovered", "other": "Other"}
PARTS = {"role_demand_pts": "postings for these roles",
         "role_focus_pts": "how much of its hiring is in these roles",
         "industry_fit_pts": "fit with the student's industries",
         "activity_pts": "overall hiring activity"}

sid, rec = current_student()
profile = rec["profile"]
first = ui.first_name(profile["full_name"])
entries = cohort_entries()
families = student_families(sid)
FOCUS = f"co-focus-{sid}"


def label(key: str) -> str:
    if key in entries:
        term, domain = entries[key]
        return f"{term} in {domain}" if domain else term
    return key.replace("_", " ")


def clean_domain(text: str) -> str:
    import re
    t = re.sub(r"^https?://", "", (text or "").strip().lower())
    return t.split("/")[0].split("?")[0].removeprefix("www.")


def open_co(cid: int) -> None:
    st.session_state[FOCUS] = int(cid)


def close_co() -> None:
    st.session_state.pop(FOCUS, None)


def role_counts(row) -> list[tuple[str, int]]:
    found = [(label(f), int(row[f"n_{f}"])) for f in families
             if f"n_{f}" in row.index and row[f"n_{f}"] and row[f"n_{f}"] == row[f"n_{f}"]]
    return sorted(found, key=lambda x: -x[1])


def co_row(r, n: int) -> None:
    row = ranked.loc[r.Index]
    tags = []
    if r.pin >= 0:
        tags.append(("On your shortlist", "soft"))
    if r.rising:
        tags.append(("Hiring more this week", "good"))
    for name, count in role_counts(row)[:2]:
        tags.append((f"{name} {count}", ""))
    if r.alumni:
        tags.append((f"{r.alumni} MDI {'alumnus' if r.alumni == 1 else 'alumni'}", "soft"))
    if r.owner:
        tags.append((f"Owner: {r.owner}", "soft"))
    where = (f"{SECTOR.get(r.group, 'Other')}. {int(r.relevant)} postings for "
             f"{first}'s roles in the last 30 days.")
    facts = [f"<b>{r.share_pct:.0f}%</b> of its hiring"]
    if r.open_roles:
        facts.append(f"{r.open_roles} open roles stored")
    score = int(round(r.score))
    rows.row(rows.date_block(str(score), "match"), rows.main_block(r.company, where, tags),
             rows.facts_block(facts), "Details", f"co-open-{r.company_id}-{n}", open_co,
             (int(r.company_id),), primary=score >= 80)


def fetch_offer(r, cid: int) -> None:
    from placecom.roles import cohort_terms
    terms = cohort_terms()
    live = [f for f in families if f in terms and f"n_{f}" in r.index
            and r[f"n_{f}"] == r[f"n_{f}"] and r[f"n_{f}"]]
    counted = int(r["relevant"])
    if not live or counted <= 0:
        ui.quiet("No roles stored here for this student yet.")
        return
    limit = min(counted, 30)
    cost = limit * 0.03
    ui.quiet(f"{counted} postings counted for {first}'s roles, none fetched yet. "
             f"Fetching reads up to {limit} of them, about {cost:.2f} credits.")
    if st.button("Fetch these roles", key=f"co-fetch-{cid}", icon=":material/download:"):
        client = crust()
        before = client.credits_used()
        with st.spinner("Fetching roles"):
            try:
                result = job_lister.run([cid], families=live, client=client,
                                        per_request=limit, credit_cap=before + cost + 0.01)
            except Exception as e:
                st.error(f"Fetch failed: {ui.clean(e)}")
                return
        for fn in (role_ranking, company_ranking):
            getattr(fn, "clear", lambda: None)()
        st.session_state[f"co-fetched-{cid}"] = (result["added"] + result["updated"],
                                                 client.credits_used() - before,
                                                 result["errors"])
        st.rerun()


SORT_CSS = """
.sortable-component { border: 0; padding: 0; background: transparent; }
.sortable-container { background: transparent; counter-reset: item; margin: 0; }
.sortable-container-body { background: transparent; padding: 0; }
.sortable-item, .sortable-item:hover {
  background: #FFFFFF; color: #15233A; border: 1px solid #C9D3DE; border-radius: 8px;
  padding: 14px 18px; margin: 0 0 8px 0; font-family: 'Public Sans', -apple-system, sans-serif;
  font-size: 16px; font-weight: 500; cursor: grab; }
.sortable-item:hover { border-color: #15233A; }
.sortable-item::before { counter-increment: item; content: counter(item);
  display: inline-block; width: 2.2em; color: #5B6B7F; font-weight: 700; }
"""


def pin_co(cid: int) -> None:
    try:
        shortlist.add(sid, cid)
    except shortlist.ShortlistFull:
        pass


def unpin_co(cid: int) -> None:
    shortlist.remove(sid, cid)


def sl_row(r, n: int) -> None:
    where = (f"{SECTOR.get(r.group, 'Other')}. Ranked {r.Index + 1} of {len(ranked)} "
             f"for {first}'s roles.")
    tags = [("Hiring more this week", "good")] if r.rising else []
    facts = [f"<b>{int(r.relevant)}</b> postings in 30 days"]
    if r.open_roles:
        facts.append(f"{r.open_roles} open roles stored")
    rows.row(rows.date_block(str(n + 1), "your pick"), rows.main_block(r.company, where, tags),
             rows.facts_block(facts), "Details", f"sl-open-{r.company_id}", open_co,
             (int(r.company_id),))


def detail(r) -> None:
    cid = int(r["company_id"])
    rank = int(ranked.index[ranked["company_id"] == cid][0]) + 1
    st.button("Back to companies", on_click=close_co, icon=":material/arrow_back:")
    ui.role_header(r["company"], f"{SECTOR.get(r['group'], 'Other')}. Ranked {rank} of "
                                 f"{len(ranked)} for {first}.")
    picks_now = shortlist.get(sid)
    if cid in picks_now:
        st.button(f"Remove from my shortlist (number {picks_now.index(cid) + 1})",
                  icon=":material/bookmark_remove:", on_click=unpin_co, args=(cid,),
                  key=f"co-unpin-{cid}")
    else:
        full = len(picks_now) >= shortlist.LIMIT
        st.button("Add to my shortlist", icon=":material/bookmark_add:", on_click=pin_co,
                  args=(cid,), key=f"co-pin-{cid}", disabled=full,
                  help=(f"The shortlist has {shortlist.LIMIT} companies. Remove one first."
                        if full else None))
    main, side = st.columns([2.2, 1], gap="large")
    with main:
        parts = sorted(((float(r[k]), v) for k, v in PARTS.items() if k in r.index), reverse=True)
        ui.prose(f"Most of its score comes from {ui.esc(parts[0][1])}, then "
                 f"{ui.esc(parts[1][1])}.", "summary")
        counts = role_counts(r)
        if counts:
            st.subheader("Hiring for these roles")
            ui.ledger([[ui.esc(name), f"{count}"] for name, count in counts], "1fr 7rem",
                      header=["Role", "Last 30 days"])
        with engine.connect() as conn:
            hist = pd.read_sql(select(hiring_snapshots.c.checked_on, hiring_snapshots.c.role_family,
                                      hiring_snapshots.c.postings)
                               .where(hiring_snapshots.c.company_id == cid,
                                      hiring_snapshots.c.role_family.in_(families)), conn)
        if hist["checked_on"].nunique() >= 2:
            import altair as alt
            h = hist.assign(role=hist["role_family"].map(label),
                            day=pd.to_datetime(hist["checked_on"]).dt.normalize())
            h = (h.sort_values("checked_on")
                 .groupby(["day", "role"], as_index=False)["postings"].last())
            h = h[h.groupby("role")["postings"].transform("max") > 0]
            if not h.empty and h["day"].nunique() >= 2:
                st.subheader("Over time")
                top = max(4, int(h["postings"].max() * 1.3) + 1)
                base = alt.Chart(h).encode(
                    x=alt.X("day:T", title=None,
                            axis=alt.Axis(format="%d %b", grid=False, labelColor="#5B6B7F")),
                    y=alt.Y("postings:Q", title=None, scale=alt.Scale(domain=[0, top]),
                            axis=alt.Axis(tickMinStep=1, labelColor="#5B6B7F",
                                          gridColor="#C9D3DE", domain=False)),
                    color=alt.Color("role:N", title=None,
                                    scale=alt.Scale(range=["#15233A", "#1E7A4C", "#B3412E",
                                                           "#B08A2E", "#5B6B7F"]),
                                    legend=alt.Legend(orient="bottom", labelLimit=260)))
                line = base.mark_line(interpolate="step-after", strokeWidth=2.5)
                ends = base.transform_window(
                    rank="rank()", sort=[alt.SortField("day", order="descending")],
                    groupby=["role"]).transform_filter("datum.rank == 1")
                chart = (line + ends.mark_circle(size=70, opacity=1)
                         + ends.mark_text(align="left", dx=8, fontSize=14, fontWeight="bold")
                         .encode(text="postings:Q"))
                st.altair_chart(chart.properties(height=220).configure_view(strokeWidth=0),
                                use_container_width=True)
        here = jobs[jobs["company_id"] == cid].drop_duplicates("title") if not jobs.empty else jobs
        st.subheader("Open roles here")
        done = st.session_state.pop(f"co-fetched-{cid}", None)
        if done:
            found_n, spent, errs = done
            msg = f"Fetched {found_n} roles for {spent:.2f} credits."
            if errs:
                msg += f" Problems: {ui.clean('; '.join(errs))}"
            if here.empty:
                msg += " None matched these titles exactly, so nothing new shows here."
            ui.quiet(msg)
        if here.empty:
            fetch_offer(r, cid)
        for i, j in enumerate(here.head(8).itertuples()):
            a, b = st.columns([6, 1], vertical_alignment="center")
            a.markdown(rows.main_block(j.title, str(j.city or ""), []), unsafe_allow_html=True)
            if b.button("Open", key=f"co-role-{cid}-{i}"):
                st.session_state[f"focus-{sid}"] = int(j.job_id)
                st.switch_page("views/roles.py")
        in_news = news.for_company(cid, limit=3)
        if not in_news.empty:
            st.subheader("In the news")
            for item in in_news.itertuples():
                st.markdown(f"[{item.title}]({item.url})  \n{news.when_label(item.published)}, "
                            f"{item.source or ''}")
    with side:
        st.subheader("People")
        ui.quiet(f"Placecom owner: {r['owner']}." if r["owner"] else "No placecom owner yet.")
        with engine.connect() as conn:
            people = pd.read_sql(select(alumni.c.full_name, alumni.c.current_title)
                                 .where(alumni.c.company_id == cid), conn)
        if people.empty:
            ui.quiet("No MDI alumni found here yet.")
        elif st.session_state.get("role") == "student":
            n = len(people)
            ui.quiet(f"{n} MDI {'alumnus works' if n == 1 else 'alumni work'} here. "
                     "The placement committee can introduce you.")
        else:
            for p in people.head(8).itertuples():
                st.markdown(rows.main_block(p.full_name, ui.clean(p.current_title) or "", []),
                            unsafe_allow_html=True)
        st.subheader("Key facts")
        ui.quiet(f"{int(r['relevant'])} postings for {first}'s roles in the last 30 days, "
                 f"{r['share_pct']:.1f}% of its hiring.")
        if r["rising"]:
            ui.quiet("Hiring for these roles rose this week.")


rows.inject()
try:
    ranked = company_ranking(sid, profile).reset_index(drop=True)
except ValueError as e:
    st.title("Companies")
    ui.empty(str(e))
    st.stop()

jobs = role_ranking(sid, profile)
with engine.connect() as conn:
    alumni_n = dict(conn.execute(select(alumni.c.company_id, func.count())
                                 .group_by(alumni.c.company_id)).all())
owners = pipeline.ownership_map()
recent = signals.recent(7)
rising_names = set(recent[recent["kind"].isin(["surge", "started_hiring"])
                          & recent["role_family"].isin(families)]["company"]) if not recent.empty else set()
open_counts = (jobs.drop_duplicates(["company_id", "title"]).groupby("company_id").size()
               if not jobs.empty else pd.Series(dtype=int))
ranked = ranked.assign(
    alumni=[int(alumni_n.get(c, 0)) for c in ranked["company_id"]],
    owner=[owners.get(int(c)) for c in ranked["company_id"]],
    rising=ranked["company"].isin(rising_names),
    open_roles=[int(open_counts.get(c, 0)) for c in ranked["company_id"]])
_pos = {c: i for i, c in enumerate(shortlist.get(sid))}
ranked["pin"] = [_pos.get(int(c), -1) for c in ranked["company_id"]]

if st.session_state.get(FOCUS) and (ranked["company_id"] == st.session_state[FOCUS]).any():
    detail(ranked[ranked["company_id"] == st.session_state[FOCUS]].iloc[0])
    st.stop()

st.title("Companies")
hiring_n = int((ranked["relevant"] > 0).sum())
rising_n = int(ranked["rising"].sum())
sentence = (f"{len(ranked)} companies ranked for {ui.esc(first)}. {hiring_n} are hiring for "
            f"{first}'s target roles right now")
sentence += f", and {ui.mark(f'{rising_n} hiring more')} this week." if rising_n else "."
ui.prose(sentence)

pinned = ranked[ranked["pin"] >= 0].sort_values("pin")
REORDER = f"co-reorder-{sid}"
rows.group("My shortlist", f"{len(pinned)} of {shortlist.LIMIT}")
if pinned.empty:
    ui.quiet("Open any company and choose Add to my shortlist, then drag them into your "
             "own order. The ranking below stays as the market sees it.")
elif st.session_state.get(REORDER):
    labels = [f"{r.company}  (ranked {r.Index + 1})" for r in pinned.itertuples()]
    by_label = dict(zip(labels, pinned["company_id"].astype(int)))
    new = sort_items(labels, direction="vertical", key=f"co-sortable-{sid}",
                     custom_style=SORT_CSS)
    if new and new != labels:
        shortlist.reorder(sid, [by_label[x] for x in new])
        st.rerun()
    if st.button("Done", type="primary", key=f"co-reorder-done-{sid}"):
        st.session_state[REORDER] = False
        st.rerun()
else:
    for n, r in enumerate(pinned.itertuples()):
        sl_row(r, n)
    if len(pinned) > 1 and st.button("Reorder", icon=":material/drag_indicator:",
                                     key=f"co-reorder-btn-{sid}"):
        st.session_state[REORDER] = True
        st.rerun()

counts = {"all": len(ranked), "hiring": hiring_n, "rising": rising_n,
          "alumni": int((ranked["alumni"] > 0).sum())}
names = {"all": "All", "hiring": "Hiring for my roles", "rising": "Hiring more this week",
         "alumni": "MDI alumni there"}
pick = (st.segmented_control("Show", list(names), default="all", key=f"co-pick-{sid}",
                             format_func=lambda k: f"{names[k]} ({counts[k]})",
                             label_visibility="collapsed") or "all")

c1, c2, c3, c4 = st.columns([3, 1, 2, 1.35], vertical_alignment="center")
query = c1.text_input("Search", placeholder="Search companies", label_visibility="collapsed",
                      key=f"co-q-{sid}")
sectors = [g for g in SECTOR if g in set(ranked["group"].dropna())]
with c2.popover("Filters", icon=":material/tune:"):
    chosen = (st.pills("Sector", sectors, selection_mode="multi", default=sectors,
                       format_func=SECTOR.get, key=f"co-sec-{sid}") if hasattr(st, "pills") else sectors)
    with_roles = st.toggle("Only companies with roles stored", key=f"co-roles-{sid}")
with c3:
    sort = ui.choice("Sort", ["Best match", "Most postings", "Rising first"], "Best match",
                     f"co-sort-{sid}")
with c4.popover("Track a company", icon=":material/add_business:"):
    st.caption("Looks the company up by its website and adds it to the hourly counts. "
               "The lookup uses about 0.2 credits.")
    site = st.text_input("Website", placeholder="example.com", key="co-site")
    group = st.selectbox("Sector", list(SECTOR), format_func=SECTOR.get, key="co-group")
    if st.button("Look up", width="stretch") and site.strip():
        import re
        d = clean_domain(site)
        stem = re.sub(r"[^a-z0-9]", "", d.split(".")[0])
        with engine.connect() as conn:
            tracked = conn.execute(select(companies.c.company_id, companies.c.name,
                                          companies.c.domain)).all()
        known = [(cid, name) for cid, name, dom in tracked
                 if (dom and clean_domain(dom) == d)
                 or (len(stem) >= 4 and stem in re.sub(r"[^a-z0-9]", "", str(name).lower()))]
        st.session_state["lookup_known"], st.session_state["lookup"] = known, None
        st.session_state["lookup_site"] = d
        if not known:
            try:
                st.session_state["lookup"] = crust().identify([d]).get(d, [])
            except Exception as e:
                st.error(f"Lookup failed: {ui.clean(e)}")
    for cid, name in st.session_state.get("lookup_known") or []:
        ui.quiet(f"Already tracked as {name}, so there's nothing to add.")
        if st.button(f"Open {name}", key=f"known-{cid}", width="stretch"):
            st.session_state.pop("lookup_known", None)
            open_co(cid)
            st.rerun()
    found = st.session_state.get("lookup")
    if found == []:
        ui.quiet(f"No company found for {st.session_state.get('lookup_site', 'that website')}. "
                 "Try the company's main website, for example its .com rather than a regional "
                 "or careers site.")
    for m in found or []:
        if st.button(f"Add {m['name']} ({m.get('headcount_range') or 'size unknown'})",
                     key=f"add-{m['crustdata_company_id']}", width="stretch"):
            with engine.begin() as conn:
                if not conn.execute(select(companies.c.company_id).where(
                        companies.c.company_id == m["crustdata_company_id"])).first():
                    conn.execute(insert(companies).values(
                        company_id=m["crustdata_company_id"], name=m["name"],
                        domain=clean_domain(site), grp=group))
            st.session_state.pop("lookup", None)
            st.toast(f"Added {m['name']}. It's counted at the next hourly check.")
            st.rerun()

view = ranked
if pick == "hiring":
    view = view[view["relevant"] > 0]
elif pick == "rising":
    view = view[view["rising"]]
elif pick == "alumni":
    view = view[view["alumni"] > 0]
view = view[view["group"].isin(chosen or sectors)]
if with_roles:
    view = view[view["open_roles"] > 0]
if query:
    view = view[view["company"].str.contains(query, case=False, na=False)]
if view.empty:
    ui.empty("No companies match these filters.")
    st.stop()
if sort == "Most postings":
    view = view.sort_values(["relevant", "score"], ascending=False)
elif sort == "Rising first":
    view = view.sort_values(["rising", "score"], ascending=False)

signature = f"{pick}|{query}|{sort}|{with_roles}|{','.join(chosen or [])}"
size = rows.paging(f"co-size-{sid}", f"co-sig-{sid}", signature)
top = view.head(min(10, size))
rows.group("Best matches" if sort == "Best match" else "Most postings" if sort == "Most postings"
           else "Hiring more this week first", f"the top {len(top)} of {len(view)}")
for n, r in enumerate(top.itertuples()):
    co_row(r, n)
rest = view.iloc[10:size]
if len(rest):
    rows.group("More companies", f"{len(view) - 10} more")
    for n, r in enumerate(rest.itertuples(), start=100):
        co_row(r, n)
rows.more_button(f"co-size-{sid}", len(view) - max(size, min(10, len(view))), f"co-more-{sid}")
