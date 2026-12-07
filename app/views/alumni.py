"""Alumni desk: who on the alumni roster has been emailed, who is left, and what came back.
The app sends nothing. A member approves a batch here, sends it from the placement mailbox
with Gmail's mail merge, then records bounces and replies."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common  # noqa: F401

import pandas as pd
import streamlit as st

from placecom import alumni_outreach as ao
from placecom import pipeline, ui

KINDS = {"personal": "Personal", "work": "Old work address", "institute": "MDI address",
         "legacy": "Old provider"}
NOTE = "al-note"


@st.cache_data(ttl=60, show_spinner=False)
def load():
    return ao.people(), ao.sends()


def done(message: str) -> None:
    """After any change: forget the cached numbers, reload, and say what happened."""
    load.clear()
    st.session_state[NOTE] = message
    st.rerun()


members = pipeline.member_list()
member_names = list(members["name"]) if not members.empty else []
locked = bool(st.session_state.get("member_locked")
              and st.session_state.get("member") in member_names)


def me() -> str | None:
    return st.session_state["member"] if locked else st.session_state.get("al-me")


@st.dialog("Approve this batch", width="large")
def approve_dialog(batch: pd.DataFrame, subject0: str, body0: str) -> None:
    by = me()
    ui.quiet(f"{len(batch)} people, most recent batches first. Check the names, then the "
             "email. Nothing is sent from here: approving reserves these people and gives "
             "you the sheet for Gmail's mail merge.")
    st.dataframe(batch[["batch", "full_name", "email", "organisation_then"]], hide_index=True,
                 height=220, width="stretch",
                 column_config={"batch": "Batch", "full_name": "Name", "email": "Email",
                                "organisation_then": "Organisation then"})
    subject = st.text_input("Subject", value=subject0)
    body = st.text_area("Email", value=body0, height=280)
    left = [m for m in ao.MARKS if m in body]
    if left:
        st.warning("Still to fill in before you can approve: " + ", ".join(left) + ".")
    if by is None:
        st.warning("Choose who you are at the top of the page first.")
    if st.button(f"Approve {len(batch)} emails", type="primary",
                 disabled=by is None or bool(left) or not subject.strip()):
        n = ao.approve(list(batch["roster_id"]), subject.strip(), body, by)
        done(f"Approved {n} emails. Download the sheet below, send from the mailbox, then "
             "mark the batch as sent.")


@st.dialog("Update one person")
def person_dialog(df: pd.DataFrame) -> None:
    labels = {int(p.roster_id): f"{p.full_name}, {p.programme} {p.batch}"
              for p in df.itertuples()}
    rid = st.selectbox("Person", list(labels), format_func=labels.get)
    what = st.radio("What happened", ["They replied by email", "Their email bounced",
                                      "They asked not to be contacted"])
    company = title = note = ""
    helping = "Not said"
    if what.startswith("They replied"):
        company = st.text_input("Where they work now")
        title = st.text_input("Their role")
        helping = st.selectbox("Open to helping", ["Not said", "Yes", "Maybe", "No"])
        note = st.text_area("Note", height=90)
    if st.button("Save", type="primary"):
        if what.startswith("They replied"):
            ao.record_reply(rid, "email", None if helping == "Not said" else helping,
                            note or None, company or None, title or None)
        elif what.startswith("Their email"):
            ao.bounce_person(rid)
        else:
            ao.opt_out(rid)
        done(f"Saved for {labels[rid]}.")


df, batches = load()

head, who = st.columns([4, 1.3], vertical_alignment="bottom")
head.title("Alumni desk")
if not locked:
    who.selectbox("You are", member_names, key="al-me")
if df.empty:
    ui.empty("No alumni on the roster yet. Import the batch sheets with "
             "scripts/import_alumni_roster.py.")
    st.stop()

counts = df["state"].value_counts()
emailed = int(df["msg"].isin(["sent", "bounced", "replied"]).sum())
willing = int(df["can_help"].fillna("").astype(str).str.lower().str.startswith("yes").sum())
ui.prose(f"{len(df)} alumni across {df['batch'].nunique()} batches. The desk tracks who has "
         "been emailed and what came back; the emails go out from the placement mailbox.",
         "quiet")
note = st.session_state.pop(NOTE, None)
if note:
    st.success(note)

figures = [("On the roster", len(df)), ("Not emailed yet", int(counts.get("Not emailed", 0))),
           ("Waiting to send", int(counts.get("Waiting to send", 0))), ("Emailed", emailed),
           ("Bounced", int(counts.get("Bounced", 0))), ("Replied", int(counts.get("Replied", 0))),
           ("Open to helping", willing)]
for col, (label, value) in zip(st.columns(len(figures)), figures):
    col.metric(label, value)

tabs = st.tabs(["Send", "Record what came back", "People", "By batch"])

with tabs[0]:
    st.subheader("Next batch")
    c1, c2 = st.columns([1, 3])
    size = int(c1.number_input("How many", min_value=5, max_value=100, value=30, step=5))
    kinds = c2.multiselect("Kinds of address to use", list(KINDS), default=["personal"],
                           format_func=KINDS.get)
    pool = int(((df["state"] == "Not emailed") & df["email_class"].isin(kinds)).sum())
    batch = ao.eligible(df, kinds, size)
    ui.quiet(f"{pool} people with these kinds of address have not been emailed yet.")
    if not batches.empty:
        subject0, body0 = batches.iloc[0]["subject"] or ao.SUBJECT, batches.iloc[0]["body"] or ao.BODY
    else:
        subject0, body0 = ao.SUBJECT, ao.BODY
    if st.button(f"Review and approve the next {len(batch)}", type="primary",
                 disabled=batch.empty):
        approve_dialog(batch, subject0, body0)

    st.subheader("Batches")
    if batches.empty:
        ui.empty("No batch approved yet.")
    for s in batches.itertuples():
        here = df[df["send_id"] == s.send_id]["state"].value_counts()
        waiting = pd.isna(s.sent_at)
        line = (f"Batch {s.send_id}: {s.size} people, approved by {s.approved_by} on "
                f"{s.approved_at.strftime('%d %b')}. ")
        line += ("Not sent yet." if waiting else
                 f"Sent on {s.sent_at.strftime('%d %b')}. {int(here.get('Bounced', 0))} bounced, "
                 f"{int(here.get('Replied', 0))} replied.")
        a, b, c, d = st.columns([5, 1.7, 1.4, 1.1], vertical_alignment="center")
        with a:
            ui.quiet(line)
        if waiting:
            b.download_button("Mail-merge sheet",
                              ao.sheet(int(s.send_id)).to_csv(index=False).encode("utf-8"),
                              file_name=f"alumni_batch_{s.send_id}.csv", mime="text/csv",
                              key=f"al-dl-{s.send_id}")
            if c.button("Mark as sent", key=f"al-sent-{s.send_id}", disabled=me() is None):
                ao.mark_sent(int(s.send_id), me())
                done(f"Batch {s.send_id} marked as sent.")
            if d.button("Cancel", key=f"al-cancel-{s.send_id}"):
                ao.cancel(int(s.send_id))
                done(f"Batch {s.send_id} cancelled. Those people are back in the queue.")

with tabs[1]:
    st.subheader("Bounces")
    pasted = st.text_area("Paste the bounced addresses, or the whole bounce emails",
                          height=120, key="al-bounces")
    if st.button("Record bounces", disabled=not pasted.strip()):
        marked, other = ao.record_bounces(pasted)
        done(f"Marked {marked} as bounced. {other} other addresses in the text were not "
             "ones we emailed.")

    st.subheader("Form replies")
    upload = st.file_uploader("The form's responses, downloaded as CSV", type=["csv"])
    if st.button("Import replies", disabled=upload is None):
        matched, unmatched = ao.import_form(pd.read_csv(upload, dtype=str,
                                                        keep_default_na=False))
        tail = (" Could not match: " + ", ".join(unmatched[:20]) + ".") if unmatched else ""
        done(f"Matched {matched} replies.{tail}")

    st.subheader("One person at a time")
    ui.quiet("For a reply that came by email, a bounce you spotted, or someone who asked "
             "not to be contacted.")
    if st.button("Update one person"):
        person_dialog(df)

with tabs[2]:
    f1, f2 = st.columns([3, 1])
    query = f1.text_input("Search", placeholder="Search name, organisation or email",
                          key="al-q", label_visibility="collapsed")
    batch_pick = f2.selectbox("Batch", ["All batches"] + sorted(df["batch"].unique(),
                                                               reverse=True),
                              key="al-batch", label_visibility="collapsed")
    state_pick = ui.choice("Show", ["All"] + ao.STATES, "All", "al-state")
    view = df
    if state_pick != "All":
        view = view[view["state"] == state_pick]
    if batch_pick != "All batches":
        view = view[view["batch"] == batch_pick]
    if query:
        text = view[["full_name", "organisation_then", "email", "current_company"]] \
            .fillna("").astype(str).agg(" ".join, axis=1)
        view = view[text.str.contains(query, case=False, regex=False)]
    ui.quiet(f"{len(view)} people.")
    st.dataframe(
        view.sort_values(["batch", "full_name"], ascending=[False, True]),
        hide_index=True, width="stretch", height=520,
        column_order=["batch", "full_name", "organisation_then", "state", "email",
                      "email_class", "current_company", "current_title", "can_help"],
        column_config={"batch": "Batch", "full_name": "Name",
                       "organisation_then": "Organisation then", "state": "Status",
                       "email": "Email", "email_class": "Kind of address",
                       "current_company": "Works at now", "current_title": "Role now",
                       "can_help": "Open to helping"})

with tabs[3]:
    table = pd.crosstab([df["programme"], df["batch"]], df["state"]).reset_index()
    order = [s for s in ao.STATES if s in table.columns]
    table["Total"] = table[order].sum(axis=1)
    table = table.sort_values("batch", ascending=False)
    st.dataframe(table[["programme", "batch", "Total"] + order], hide_index=True,
                 width="stretch",
                 column_config={"programme": "Programme", "batch": "Batch"})