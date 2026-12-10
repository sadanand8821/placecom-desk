"""Pipeline: who owns which company, who has been contacted, and what's due."""
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common  # noqa: F401  (puts the project on the path)

import pandas as pd
import streamlit as st
from sqlalchemy import func, select

from placecom import pipeline, students, ui
from placecom.db import alumni, companies, engine

WORDS = {"drafted": "Drafted", "approved": "Approved", "sent": "Sent",
         "replied": "Replied", "closed": "Closed"}
CHANNELS = ["linkedin", "email", "call", "meeting", "other"]
KINDS = ["recruiter", "hr_leader", "hiring_manager", "alumnus", "other"]


def txt(v) -> str:
    return "" if v is None or (isinstance(v, float) and pd.isna(v)) else str(v)


@st.cache_data(ttl=30, show_spinner=False)
def load():
    with engine.connect() as conn:
        cos = pd.read_sql(select(companies.c.company_id, companies.c.name, companies.c.grp), conn)
        al = pd.read_sql(select(alumni.c.company_id, func.count().label("n"))
                         .group_by(alumni.c.company_id), conn)
    return (cos, dict(zip(al["company_id"], al["n"])), pipeline.ownership_map(),
            pipeline.contact_list(), pipeline.outreach_list())


def changed() -> None:
    load.clear()


st.title("Pipeline")
members = pipeline.member_list()
names = list(members["name"]) if not members.empty else []
member_ids = dict(zip(members["name"], members["member_id"])) if names else {}
me_id = None
if names:
    if st.session_state.get("member") not in names:
        st.session_state["member"] = names[0]
    me_id = int(member_ids[st.selectbox("You are", names, key="member", disabled=bool(st.session_state.get("member_locked")))])
else:
    ui.empty("No placecom members yet. Add the first one at the bottom of this page.")

cos, alumni_n, owners, contacts_df, outreach_df = load()
company_names = dict(zip(cos["company_id"], cos["name"]))
open_df = (outreach_df[outreach_df["status"].isin(pipeline.OPEN_STATUSES)]
           if not outreach_df.empty else outreach_df)
due_df = pipeline.due_follow_ups()
ui.prose(f"{len(owners)} of {len(cos)} companies have an owner. {len(open_df)} "
         f"{'conversation is' if len(open_df) == 1 else 'conversations are'} open, and "
         f"{len(due_df)} {'needs' if len(due_df) == 1 else 'need'} a follow-up today.", "quiet")


def follow_ups() -> pd.DataFrame:
    rows, today = [], date.today()
    if not due_df.empty:
        for r in due_df.itertuples():
            d = pd.to_datetime(r.next_action_date).date()
            rows.append({"outreach_id": r.outreach_id, "company": r.company,
                         "contact": txt(r.contact), "owner": r.owner,
                         "why": "Due today" if d == today else f"Overdue since {d.day} {d:%b}",
                         "next": txt(r.next_action)})
    seen = {r["outreach_id"] for r in rows}
    if not outreach_df.empty:
        for r in outreach_df[outreach_df["status"] == "sent"].itertuples():
            if pd.isna(r.sent_at) or r.outreach_id in seen:
                continue
            days = (pd.Timestamp.now() - pd.to_datetime(r.sent_at)).days
            if days > 7:
                rows.append({"outreach_id": r.outreach_id, "company": r.company,
                             "contact": txt(r.contact), "owner": r.owner,
                             "why": f"Sent {days} days ago, no reply", "next": txt(r.next_action)})
    return pd.DataFrame(rows)


def panel(oid: int) -> None:
    row = outreach_df.loc[outreach_df["outreach_id"] == oid].iloc[0]
    st.subheader(row["company"])
    who = txt(row["contact"]) or "No contact chosen"
    if txt(row["contact_title"]):
        who += f", {row['contact_title']}"
    ui.quiet(f"{who}. {WORDS[row['status']]} by {row['channel']}. Owner: {row['owner']}.")
    if txt(row["students"]):
        ui.quiet(f"Students put forward: {row['students']}.")
    if txt(row["body"]):
        st.code(row["body"], language=None, wrap_lines=True)
    with st.form(f"update-{oid}"):
        status = st.selectbox("Status", pipeline.STATUSES, format_func=WORDS.get,
                              index=pipeline.STATUSES.index(row["status"]))
        nxt = st.text_input("Next step", value=txt(row["next_action"]))
        current = (pd.to_datetime(row["next_action_date"]).date()
                   if pd.notna(row["next_action_date"]) else None)
        due = st.date_input("Due", value=current)
        note = st.text_input("Note")
        if st.form_submit_button("Update", type="primary", disabled=me_id is None):
            pipeline.update_status(oid, status, me_id, note or None, nxt or None, due)
            changed()
            st.toast("Updated.")
            st.rerun()
    hist = pipeline.history(oid)
    if not hist.empty:
        st.dataframe(hist.assign(status=hist["status"].map(WORDS)), hide_index=True,
                     width="stretch",
                     column_config={"at": st.column_config.DatetimeColumn(
                         "When", format="D MMM, HH:mm"), "status": "Status",
                         "note": "Note", "member": "By"})


def list_with_panel(df: pd.DataFrame, columns: list[str], config: dict, key: str,
                    empty_text: str) -> None:
    if df.empty:
        ui.empty(empty_text)
        return
    left, right = st.columns([3, 2], gap="large")
    with left:
        event = st.dataframe(df[columns], width="stretch", hide_index=True, height=440,
                             on_select="rerun", selection_mode="single-row", key=key,
                             column_config=config)
    with right:
        picked = event.selection.rows
        if picked:
            panel(int(df.iloc[picked[0]]["outreach_id"]))
        else:
            ui.empty("Select a conversation to see the message, update it and see its history.")


@st.dialog("Log a message", width="large")
def log_dialog() -> None:
    cid = st.selectbox("Company", sorted(company_names, key=lambda c: company_names[c]),
                       format_func=company_names.get)
    here = contacts_df[contacts_df["company_id"] == cid] if not contacts_df.empty else contacts_df
    contact_id = None
    if here.empty:
        ui.quiet("No contacts saved at this company. Add one on the Contacts tab, or log "
                 "the message without one.")
    else:
        options = {int(r.contact_id): f"{r.full_name}, {txt(r.title) or 'no title'}"
                   for r in here.itertuples()}
        contact_id = st.selectbox("Contact", list(options), format_func=options.get)
        clash = pipeline.existing_outreach(contact_id)
        if not clash.empty:
            who = ", ".join(f"{r.member} ({WORDS.get(r.status, r.status).lower()})"
                            for r in clash.itertuples())
            st.warning(f"Already in conversation with this person: {who}.")
    c1, c2 = st.columns(2)
    channel = c1.selectbox("Channel", CHANNELS, format_func=str.capitalize)
    status = c2.selectbox("Status", pipeline.STATUSES, format_func=WORDS.get)
    roster = students.listing()
    put = st.multiselect("Students put forward", list(roster["student_id"]),
                         format_func=dict(zip(roster["student_id"], roster["full_name"])).get)
    subject = st.text_input("Subject")
    body = st.text_area("Message", height=160)
    d1, d2 = st.columns(2)
    nxt = d1.text_input("Next step", placeholder="Follow up if there's no reply")
    due = d2.date_input("Due", value=None)
    if st.button("Save message", type="primary", disabled=me_id is None):
        pipeline.log_outreach(int(cid), me_id, contact_id, channel, subject or None,
                              body or None, put, status, nxt or None, due)
        changed()
        st.rerun()


@st.dialog("Add a contact")
def contact_dialog() -> None:
    cid = st.selectbox("Company", sorted(company_names, key=lambda c: company_names[c]),
                       format_func=company_names.get)
    name = st.text_input("Full name")
    title = st.text_input("Title")
    kind = st.selectbox("Type", KINDS, format_func=lambda k: k.replace("_", " ").capitalize())
    url = st.text_input("Profile link")
    email = st.text_input("Work email")
    if st.button("Add contact", type="primary", disabled=not name.strip()):
        pipeline.add_contact(int(cid), name.strip(), title or None, kind, url or None,
                             email or None, source="manual")
        changed()
        st.rerun()


tabs = st.tabs(["Follow-ups", "Outreach", "Companies", "Contacts"])

with tabs[0]:
    fu = follow_ups()
    if names and not fu.empty and st.toggle("Only mine", key="fu-mine"):
        fu = fu[fu["owner"] == st.session_state["member"]].reset_index(drop=True)
    list_with_panel(fu, ["why", "company", "contact", "owner", "next"],
                    {"why": "When", "company": "Company", "contact": "Contact",
                     "owner": "Owner", "next": "Next step"}, "fu-table",
                    "Nothing is due. A conversation appears here when its next step's date "
                    "arrives, or when a sent message gets no reply for a week.")

with tabs[1]:
    if st.button("Log a message", type="primary", disabled=me_id is None):
        log_dialog()
    if outreach_df.empty:
        ui.empty("No conversations logged yet.")
    else:
        f1, f2, f3 = st.columns([2, 3, 1])
        query = f1.text_input("Search", placeholder="Search company or contact",
                              key="out-q", label_visibility="collapsed")
        if hasattr(st, "pills"):
            chosen = f2.pills("Status", pipeline.STATUSES, selection_mode="multi",
                              default=pipeline.OPEN_STATUSES, format_func=WORDS.get,
                              key="out-status", label_visibility="collapsed")
        else:
            chosen = f2.multiselect("Status", pipeline.STATUSES, default=pipeline.OPEN_STATUSES,
                                    format_func=WORDS.get, label_visibility="collapsed")
        mine = f3.toggle("Only mine", key="out-mine") if names else False
        view = outreach_df[outreach_df["status"].isin(chosen or pipeline.STATUSES)]
        if query:
            view = view[view["company"].str.contains(query, case=False, na=False)
                        | view["contact"].fillna("").str.contains(query, case=False)]
        if mine:
            view = view[view["owner"] == st.session_state["member"]]
        view = view.assign(state=view["status"].map(WORDS)).reset_index(drop=True)
        list_with_panel(view, ["company", "contact", "state", "owner", "next_action_date"],
                        {"company": "Company", "contact": "Contact", "state": "Status",
                         "owner": "Owner", "next_action_date": st.column_config.DateColumn(
                             "Next step due", format="D MMM")},
                        "out-table", "No conversations match these filters.")

with tabs[2]:
    view = cos.copy()
    contact_counts = (contacts_df.groupby("company_id").size()
                      if not contacts_df.empty else pd.Series(dtype=int))
    open_counts = open_df.groupby("company_id").size() if not open_df.empty else pd.Series(dtype=int)
    view["owner"] = [owners.get(int(c), "Unassigned") for c in view["company_id"]]
    view["alumni"] = [int(alumni_n.get(c, 0)) for c in view["company_id"]]
    view["contacts"] = [int(contact_counts.get(c, 0)) for c in view["company_id"]]
    view["open"] = [int(open_counts.get(c, 0)) for c in view["company_id"]]

    c1, c2, c3 = st.columns([2, 1, 1])
    query = c1.text_input("Search", placeholder="Search companies", key="own-q",
                          label_visibility="collapsed")
    sector = c2.selectbox("Sector", ["All sectors"] + sorted(view["grp"].dropna().unique()),
                          key="own-sector", label_visibility="collapsed")
    mine = c3.toggle("Only mine", key="own-mine") if names else False
    if query:
        view = view[view["name"].str.contains(query, case=False, na=False)]
    if sector != "All sectors":
        view = view[view["grp"] == sector]
    if mine:
        view = view[view["owner"] == st.session_state["member"]]
    view = view.sort_values("name").reset_index(drop=True)

    edited = st.data_editor(
        view, key=f"owners-{query}-{sector}-{mine}", width="stretch", hide_index=True,
        height=520, column_order=["name", "grp", "owner", "alumni", "contacts", "open"],
        disabled=["name", "grp", "alumni", "contacts", "open"],
        column_config={"name": "Company", "grp": "Sector",
                       "owner": st.column_config.SelectboxColumn(
                           "Owner", options=["Unassigned"] + names),
                       "alumni": "Alumni", "contacts": "Contacts",
                       "open": "Open conversations"})
    if st.button("Save owners", type="primary", disabled=not names):
        diff = edited[edited["owner"] != view["owner"]]
        for r in diff.itertuples():
            if r.owner == "Unassigned":
                pipeline.unassign(int(r.company_id))
            else:
                pipeline.assign(int(r.company_id), int(member_ids[r.owner]))
        changed()
        st.toast(f"Updated {len(diff)} {'owner' if len(diff) == 1 else 'owners'}.")
        st.rerun()

with tabs[3]:
    if st.button("Add a contact"):
        contact_dialog()
    if contacts_df.empty:
        ui.empty("No contacts yet. Add one, or import alumni with scripts/setup_members.py.")
    else:
        has_url = contacts_df["profile_url"].fillna("").astype(str).str.strip() != ""
        has_mail = contacts_df["email"].fillna("").astype(str).str.strip() != ""
        reachable = int((has_url | has_mail).sum())
        ui.prose(f"{reachable} of {len(contacts_df)} contacts have a profile link or email. "
                 "Add one here as you look people up, and they become reachable.", "quiet")
        k1, k2 = st.columns([2, 1])
        query = k1.text_input("Search", placeholder="Search name, title or company",
                              key="con-q", label_visibility="collapsed")
        kind = k2.selectbox("Type", ["All types"] + KINDS, key="con-kind",
                            format_func=lambda k: k.replace("_", " ").capitalize(),
                            label_visibility="collapsed")
        cview = contacts_df
        if query:
            cview = cview[cview[["full_name", "title", "company"]].fillna("").agg(" ".join, axis=1)
                          .str.contains(query, case=False)]
        if kind != "All types":
            cview = cview[cview["contact_type"] == kind]
        cview = cview.reset_index(drop=True)
        edited = st.data_editor(
            cview, key=f"contacts-{query}-{kind}", width="stretch", hide_index=True, height=480,
            column_order=["company", "full_name", "title", "contact_type", "profile_url", "email"],
            disabled=["company", "full_name"],
            column_config={"company": "Company", "full_name": "Name", "title": "Title",
                           "contact_type": st.column_config.SelectboxColumn("Type", options=KINDS),
                           "profile_url": st.column_config.LinkColumn("Profile link"),
                           "email": st.column_config.TextColumn("Work email")})
        if st.button("Save contact changes", type="primary"):
            n = 0
            for (_, before), (_, after) in zip(cview.iterrows(), edited.iterrows()):
                fields = {k: (txt(after[k]).strip() or None)
                          for k in ("title", "contact_type", "profile_url", "email")
                          if txt(after[k]) != txt(before[k])}
                if fields:
                    pipeline.update_contact(int(after["contact_id"]), **fields)
                    n += 1
            changed()
            st.toast(f"Saved {n} {'contact' if n == 1 else 'contacts'}.")
            st.rerun()

with st.expander("Placecom members"):
    m1, m2 = st.columns([3, 1])
    new = m1.text_input("Name", key="new-member", placeholder="Full name",
                        label_visibility="collapsed")
    if m2.button("Add member") and new.strip():
        pipeline.add_member(new.strip())
        st.session_state.pop("new-member", None)
        st.toast(f"Added {new.strip()}.")
        st.rerun()
    for r in members.itertuples():
        a, b = st.columns([4, 1])
        a.write(r.name)
        if b.button("Remove", key=f"rm-member-{r.member_id}"):
            pipeline.set_member_active(int(r.member_id), False)
            st.rerun()
