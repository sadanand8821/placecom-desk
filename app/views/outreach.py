"""Outreach desk: contacts added by hand from LinkedIn profiles, each with a research brief.
The app never contacts LinkedIn; people look at profiles and share what they see."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common  # noqa: F401

import pandas as pd
import streamlit as st
from sqlalchemy import select

from placecom import contact_profiles as cp
from placecom import news as news_store
from placecom import pipeline, ui
from placecom import ui_rows as rows
from placecom.activity import Run
from placecom.agents import contact_brief, contact_intake
from placecom.clients import get_llm
from placecom.db import companies, engine

KINDS = {"recruiter": "Recruiter", "hr_leader": "HR leader", "hiring_manager": "Hiring manager",
         "alumnus": "Alumnus", "other": "Other"}
ASK = {"campus": "Get MDI on the campus list", "placement": "Place students", "relationship": "Build the relationship"}
FOCUS = "od-focus"


@st.cache_data(ttl=60, show_spinner=False)
def load():
    with engine.connect() as conn:
        cos = dict(conn.execute(select(companies.c.company_id, companies.c.name)).all())
    return cp.listing(), cos


@st.cache_data(ttl=300, show_spinner="Putting the brief together")
def brief_for(contact_id: int, _contact: dict):
    return contact_brief.build(_contact)


def open_contact(contact_id: int) -> None:
    st.session_state[FOCUS] = int(contact_id)


def close_contact() -> None:
    st.session_state.pop(FOCUS, None)


def who_am_i(members: list[str]) -> str:
    if st.session_state.get("member_locked") and st.session_state.get("member") in members:
        return st.session_state["member"]
    return st.session_state.get("od-me") or (members[0] if members else "placecom")


def detail(c: dict) -> None:
    b = brief_for(int(c["contact_id"]), c)
    first = (c["full_name"] or "").split()[0]
    b1, b2, _ = st.columns([1.5, 1.6, 4.4])
    b1.button("Back to contacts", on_click=close_contact, icon=":material/arrow_back:")
    if isinstance(c.get("profile_url"), str) and c["profile_url"]:
        b2.link_button("Open profile", c["profile_url"], icon=":material/open_in_new:")
    ui.role_header(c["full_name"], f"{c.get('title') or 'Title not recorded'} at {b['company']}.")
    main, side = st.columns([2.2, 1], gap="large")
    with main:
        st.subheader("The ask")
        st.markdown(f'<div class="rw-tags"><span class="good">{ASK[b["kind"]]}</span></div>',
                    unsafe_allow_html=True)
        ui.summary(b["ask"])
        st.subheader("Who to put forward")
        if not b["fit"]:
            ui.quiet(f"No student has {b['company']} in their top 30 yet.")
        else:
            ui.ledger([[(ui.esc(f["name"]), "strong"), f"Number {f['rank']}",
                        (ui.esc(", ".join(f["roles"]) or "No open role stored here for them"), "wrap soft")]
                       for f in b["fit"][:8]], "1.3fr 6rem 3fr",
                      header=["Student", "Ranks it", "Matching open roles here"])
        st.subheader(f"{b['company']} now")
        facts = []
        if b["rising"]:
            facts.append("Hiring is rising: " + "; ".join(f"{l} {p} to {q}" for l, p, q in b["rising"]) + ".")
        facts.append(f"{b['open_roles']} open roles stored here.")
        if b["programmes"]:
            facts.append("Programmes: " + ", ".join(b["programmes"]) + ".")
        ui.quiet(" ".join(facts))
        if b["hiring"]:
            ui.ledger([[ui.esc(l), str(n)] for l, n in b["hiring"][:6]], "1fr 7rem",
                      header=["The cohort's roles", "Last 30 days"])
        if not b["news"].empty:
            st.caption("In the news")
            for item in b["news"].itertuples():
                st.markdown(f"[{item.title}]({item.url})  \n{news_store.when_label(item.published)}, "
                            f"{item.source or ''}")
        st.subheader("History with this company")
        ui.quiet(f"Placecom owner: {b['owner']}." if b["owner"] else "No placecom owner yet.")
        if b["history"].empty:
            ui.quiet("No outreach recorded yet.")
        else:
            ui.ledger([[ui.esc(str(r.contact or "")), ui.esc(str(r.status)), (ui.esc(str(r.owner)), "soft")]
                       for r in b["history"].itertuples()], "2fr 1fr 1fr", header=["Contact", "Status", "By"])
    with side:
        st.subheader(f"About {first}")
        for line in b["shared"]:
            ui.quiet(line)
        if isinstance(c.get("summary"), str) and c["summary"]:
            ui.quiet(c["summary"])
        if c.get("roles"):
            st.caption("Career")
            for r in c["roles"][:6]:
                st.markdown(rows.main_block(r.get("title", ""), " ".join(x for x in (r.get("company"), r.get("period")) if x), []),
                            unsafe_allow_html=True)
        if c.get("expertise"):
            st.caption("Expertise")
            ui.chips(c["expertise"])
        tags = [KINDS.get(c.get("contact_type"), "Other")]
        if isinstance(c.get("location"), str) and c["location"]:
            tags.append(c["location"])
        ui.quiet(", ".join(tags) + (f". Added by {c['added_by']}." if isinstance(c.get("added_by"), str) else "."))
        st.subheader("Messages")
        ui.quiet("Drafts of the connection note, follow-up and email come in the next step.")


rows.inject()
members = pipeline.member_list()
member_names = list(members["name"]) if not members.empty else []
df, cos = load()

if st.session_state.get(FOCUS) and not df.empty and (df["contact_id"] == st.session_state[FOCUS]).any():
    detail(df[df["contact_id"] == st.session_state[FOCUS]].iloc[0].to_dict())
    st.stop()

st.title("Outreach desk")
alumni = int((df["is_alumnus"] == 1).sum()) if not df.empty else 0
ui.prose(f"{len(df)} contacts, {alumni} of them MDI alumni. Add someone you've found on LinkedIn, "
         "and the desk works out who to put forward and what to ask.", "quiet")

with st.expander("Add a contact", expanded=df.empty, icon=":material/person_add:"):
    if not (st.session_state.get("member_locked") and st.session_state.get("member")):
        st.selectbox("You are", member_names or ["placecom"], key="od-me")
    url = st.text_input("Their LinkedIn profile link", placeholder="https://www.linkedin.com/in/...")
    upload = st.file_uploader("Their profile as a PDF (on LinkedIn: More, then Save to PDF)", type=["pdf"])
    pasted = st.text_area("Or paste the profile text", height=130)
    key = cp.linkedin_key(url)
    existing = cp.find(key) if key else None
    if url and not key:
        st.warning("That doesn't look like a LinkedIn profile link (linkedin.com/in/...).")
    if existing:
        st.warning("This person is already in the directory"
                   + (f", added by {existing['added_by']}." if existing.get("added_by") else "."))
    if st.button("Read profile", type="primary",
                 disabled=not key or bool(existing) or not (upload or pasted.strip())):
        text = contact_intake.text_from_upload(upload.getvalue()) if upload else pasted
        run = Run("contact_intake", mode="cheap", llm_calls=2, tokens=12000)
        try:
            with st.spinner("Reading the profile"):
                with run.step("contact_intake", "contact", key) as note:
                    prof = contact_intake.extract(get_llm(run.budget), text)
                    note["message"] = f"Read the profile of {prof.full_name}."
            st.session_state["od-intake"] = {"url": url.strip(), "profile": prof.model_dump(),
                                             "email": contact_intake.email_in(text)}
        except Exception as e:
            st.error(f"The profile couldn't be read: {ui.clean(e)}")
        finally:
            run.finish()

    intake = st.session_state.get("od-intake")
    if intake:
        p = intake["profile"]
        st.divider()
        ui.quiet("Check these details before saving. Correct anything the reading got wrong.")
        f1, f2 = st.columns(2)
        name = f1.text_input("Name", value=p.get("full_name") or "")
        title = f2.text_input("Current title", value=p.get("current_title") or "")
        from placecom import news as _n
        guess = _n.match_company(p.get("current_company"), "", _n.company_index())
        names_sorted = sorted(cos, key=lambda i: cos[i])
        default = names_sorted.index(guess[0]) if guess and guess[0] in names_sorted else 0
        f3, f4 = st.columns(2)
        company_id = f3.selectbox("Company", names_sorted, index=default, format_func=cos.get,
                                  help=f"The profile says: {p.get('current_company') or 'not stated'}. "
                                       "If it isn't tracked yet, add it on Companies first.")
        kind = f4.selectbox("Contact type", list(KINDS), format_func=KINDS.get,
                            index=list(KINDS).index(contact_intake.guess_kind(p.get("current_title"), p.get("is_mdi_alumnus"))))
        f5, f6, f7 = st.columns(3)
        alum = f5.toggle("MDI alumnus", value=bool(p.get("is_mdi_alumnus")))
        programme = f6.text_input("Programme", value=p.get("mdi_programme") or "")
        batch = f7.text_input("Batch", value=p.get("mdi_batch") or "")
        email = st.text_input("Email, if the profile showed one", value=intake.get("email") or "")
        summary = st.text_area("Summary", value=p.get("summary") or "", height=80)
        s1, s2, _ = st.columns([1, 1, 4])
        if s1.button("Save contact", type="primary", disabled=not name.strip()):
            p.update({"is_mdi_alumnus": alum, "mdi_programme": programme, "mdi_batch": batch,
                      "summary": summary})
            new_id = cp.save(company_id, name.strip(), title.strip(), kind, intake["url"], email.strip(),
                             p, who_am_i(member_names))
            st.session_state.pop("od-intake", None)
            load.clear()
            st.toast(f"Saved {name.strip()}.")
            open_contact(new_id)
            st.rerun()
        if s2.button("Discard"):
            st.session_state.pop("od-intake", None)
            st.rerun()

if df.empty:
    st.stop()

c1, c2 = st.columns([3, 2], vertical_alignment="center")
query = c1.text_input("Search", placeholder="Search people or companies", label_visibility="collapsed",
                      key="od-q")
with c2:
    pick = ui.choice("Show", ["All", "MDI alumni", "Recruiters and HR"], "All", "od-pick")
view = df
if pick == "MDI alumni":
    view = view[view["is_alumnus"] == 1]
elif pick == "Recruiters and HR":
    view = view[view["contact_type"].isin(["recruiter", "hr_leader"])]
if query:
    view = view[view[["full_name", "company", "title"]].fillna("").agg(" ".join, axis=1)
                .str.contains(query, case=False)]
view = view.sort_values("contact_id", ascending=False)

for n, r in enumerate(view.head(60).itertuples()):
    tags = []
    if r.is_alumnus == 1:
        detail_ = ", ".join(x for x in (r.programme, r.batch) if isinstance(x, str) and x)
        tags.append(("MDI alumnus" + (f", {detail_}" if detail_ else ""), "good"))
    tags.append((KINDS.get(r.contact_type, "Other"), "soft"))
    if isinstance(r.added_by, str):
        tags.append((f"Added by {r.added_by}", "soft"))
    initials = "".join(w[0] for w in str(r.full_name).split()[:2]).upper()
    rows.row(rows.date_block(initials or "?", "", "soft"),
             rows.main_block(r.full_name, f"{r.title or 'Title not recorded'} at {r.company}", tags),
             rows.facts_block([ui.esc(r.location) if isinstance(r.location, str) else ""]),
             "Open", f"od-open-{r.contact_id}-{n}", open_contact, (int(r.contact_id),),
             primary=r.is_alumnus == 1)
