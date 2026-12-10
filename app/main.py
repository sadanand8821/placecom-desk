"""Placement desk. Run with: streamlit run app/main.py

Sign-in: when the app's secrets have an [auth] section, everyone signs in with Google. Only
@mdi.ac.in accounts get in; placecom members see everything and each student sees only their
own pages. Without [auth], the old shared password (APP_PASSWORD) still works."""
import hmac
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import streamlit as st
from packaging.version import Version

try:   # on Community Cloud, reading st.secrets also puts its top-level keys into os.environ,
    len(st.secrets)   # where config.py looks for them; locally there may be no secrets file
except Exception:
    pass

from placecom import access, students, timing, ui
from placecom.db import init_db

st.set_page_config(page_title="Placement desk", layout="wide",
                   initial_sidebar_state="expanded")
if Version(st.__version__) < Version("1.45"):
    st.error(f"This dashboard needs Streamlit 1.45 or newer; you have {st.__version__}. "
             "Run: pip install -U streamlit")
    st.stop()

init_db()
ui.inject_css()


def auth_configured() -> bool:
    try:
        return "auth" in st.secrets
    except Exception:
        return False


def turn_away(message: str) -> None:
    st.title("Placement desk")
    ui.empty(message)
    st.button("Sign out", on_click=st.logout)
    st.stop()


signed_in = None
if auth_configured():
    if not st.user.is_logged_in:
        st.title("Placement desk")
        ui.prose(f"Sign in with your @{access.DOMAIN} Google account.", "quiet")
        st.button("Sign in with Google", on_click=st.login, type="primary",
                  icon=":material/login:")
        st.stop()
    signed_in = str(st.user.get("email") or "").strip().lower()
    if not signed_in.endswith("@" + access.DOMAIN) or st.user.get("email_verified") is False:
        turn_away(f"This desk is only for @{access.DOMAIN} accounts. You signed in as "
                  f"{signed_in or 'an account without an email'}.")
    if st.session_state.get("auth_email") != signed_in:      # look up once per session
        me = access.who(signed_in)
        if me is None:
            turn_away(f"{signed_in} isn't on the placement desk yet. Ask the placement "
                      "committee to add it.")
        st.session_state["auth_email"] = signed_in
        st.session_state["role"] = me["role"]
        st.session_state["auth_name"] = me["name"]
        if me["role"] == "placecom":
            st.session_state["member"] = me["name"]
            st.session_state["member_locked"] = True
            st.session_state.pop("locked_student_id", None)
        else:
            st.session_state["student_id"] = me["student_id"]
            st.session_state["locked_student_id"] = me["student_id"]
            st.session_state.pop("member_locked", None)
else:
    # Temporary shared password, used only where APP_PASSWORD is set and sign-in isn't.
    password = os.environ.get("APP_PASSWORD")
    if password and not st.session_state.get("signed_in"):
        st.title("Placement desk")
        entered = st.text_input("Password", type="password")
        if entered:
            if hmac.compare_digest(entered, password):
                st.session_state["signed_in"] = True
                st.rerun()
            st.error("That password isn't right.")
        st.stop()
    st.session_state["role"] = "placecom"

role = st.session_state.get("role", "placecom")
views = Path(__file__).parent / "views"
student_pages = [
    st.Page(views / "student_today.py", title="My day", icon=":material/wb_sunny:",
            default=(role == "student")),
    st.Page(views / "plan.py", title="My plan", icon=":material/person:"),
    st.Page(views / "companies.py", title="Companies", icon=":material/apartment:"),
    st.Page(views / "roles.py", title="Roles", icon=":material/work:"),
    st.Page(views / "casecomps.py", title="Case competitions", icon=":material/emoji_events:"),
    st.Page(views / "programmes.py", title="Programmes", icon=":material/school:"),
    st.Page(views / "news.py", title="Hiring news", icon=":material/newspaper:"),
    st.Page(views / "my_paths.py", title="My paths", icon=":material/route:"),
]
if role == "student":
    nav = st.navigation({"Students": student_pages})
else:
    nav = st.navigation({
        "Placecom": [
            st.Page(views / "today.py", title="Today", icon=":material/event_note:",
                    default=True),
            st.Page(views / "pipeline.py", title="Pipeline", icon=":material/handshake:"),
            st.Page(views / "outreach.py", title="Outreach desk",
                    icon=":material/forward_to_inbox:"),
            st.Page(views / "cohort.py", title="Cohort", icon=":material/groups:"),
            st.Page(views / "alumni.py", title="Alumni desk", icon=":material/contact_mail:"),
            st.Page(views / "agents.py", title="Agents", icon=":material/memory:"),
            st.Page(views / "targets.py", title="Target companies", icon=":material/hub:"),
        ],
        "Students": student_pages,
    })

with st.sidebar:
    if role == "student":
        st.caption(f"Signed in as {st.session_state.get('auth_name', '')}")
    else:
        roster = students.listing()
        if not roster.empty:
            ids = list(roster["student_id"])
            names = dict(zip(roster["student_id"], roster["full_name"]))
            current = st.session_state.get("student_id", ids[0])
            sid = st.selectbox("Viewing as", ids,
                               index=ids.index(current) if current in ids else 0,
                               format_func=lambda s: names[s])
            st.session_state["student_id"] = sid
        if signed_in:
            st.caption(f"Signed in as {st.session_state.get('auth_name', signed_in)}")
    if signed_in:
        st.button("Sign out", on_click=st.logout, icon=":material/logout:")
    st.toggle("Show page timings", key="show_timings")

_start = time.perf_counter()
try:
    nav.run()
    _outcome = "done"
except BaseException as e:   # st.stop, reruns and page switches arrive as exceptions
    _outcome = type(e).__name__
    raise
finally:
    _secs = time.perf_counter() - _start
    timing.record(nav.title, _secs, _outcome if "_outcome" in globals() else "error",
                  str(st.session_state.get("student_id", "")))
if st.session_state.get("show_timings"):
    st.caption(f"{nav.title} built in {_secs:.2f} seconds.")