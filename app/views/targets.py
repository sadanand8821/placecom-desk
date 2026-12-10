"""Target companies: the companies the committee is working on, highest priority first. Open
one to see its flow, from why it's worth the effort to the roles our students could get, with a
ranked list of next actions. The page recommends and logs drafts; it never sends anything."""
import json
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common  # noqa: F401  (puts the project on the path)

import pandas as pd
import streamlit as st
import streamlit.components.v1 as components

from placecom import pipeline, targets, ui

FOCUS, VERSION = "tg-company", "tg-table-version"
SHOWN = 3                # actions shown before "Show all"
MAX_CARDS = 10           # per column in the flow
DRAFTABLE = {"alert", "intro", "alumnus", "email_hr"}
HEADS = ["Why this company", "Company", "Ways in", "Students who could get roles", "Open roles"]
EMPTY = ["No peer evidence yet.", "", "No ways in yet.",
         "No students fit yet. More appear as profiles are imported.", "No open roles stored."]
txt = targets.txt

FLOW = """
<style>
body{margin:0;font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif;color:#1f1f1f}
.fl{display:grid;grid-template-columns:repeat(5,minmax(0,1fr));gap:10px;align-items:start}
.h{font-size:12px;color:#6b6b6b;margin:0 0 6px;font-weight:600}
.cd{background:#fff;border:1px solid #e3e1da;border-radius:8px;padding:7px 9px;margin-bottom:7px;font-size:12.5px;line-height:1.35;cursor:pointer;transition:opacity .15s,background .15s}
.cd b{display:block;font-weight:600;word-break:break-word}
.cd span{color:#6b6b6b;font-size:11.5px}
.cd.co{background:#f4f2ec;border-color:#d9d5c9;text-align:center;padding:12px}
.cd.on{border-color:#2f6fb3;background:#eef4fb}
.cd.dim{opacity:.28}
.empty{font-size:12px;color:#8a8a8a}
#d{margin-top:10px;border-top:1px solid #e3e1da;padding-top:8px;font-size:13px;line-height:1.5}
#d b{font-weight:600}
#d a{color:#2f6fb3}
</style>
<div class="fl" id="fl"></div>
<div id="d"></div>
<script>
const D = __DATA__;
const HINT = "Click any card to trace its connections and see its details. Click it again to reset.";
const byId = {};
const fl = document.getElementById("fl");
D.cols.forEach((col, i) => {
  const box = document.createElement("div");
  const h = document.createElement("p"); h.className = "h"; h.textContent = D.heads[i]; box.appendChild(h);
  if (!col.length && D.empty[i]) { const e = document.createElement("div"); e.className = "empty"; e.textContent = D.empty[i]; box.appendChild(e); }
  col.forEach(n => {
    const el = document.createElement("div");
    el.className = n.id === "co" ? "cd co" : "cd";
    const t = document.createElement("b"); t.textContent = n.title; el.appendChild(t);
    if (n.sub) { const s = document.createElement("span"); s.textContent = n.sub; el.appendChild(s); }
    el.addEventListener("click", () => pick(n.id));
    byId[n.id] = {n: n, el: el};
    box.appendChild(el);
  });
  fl.appendChild(box);
});
let cur = null;
function show(n) {
  const d = document.getElementById("d"); d.textContent = "";
  if (!n) { const e = document.createElement("span"); e.className = "empty"; e.textContent = HINT; d.appendChild(e); return; }
  const t = document.createElement("b"); t.textContent = n.title; d.appendChild(t);
  n.lines.forEach(l => { const p = document.createElement("div"); p.textContent = l; d.appendChild(p); });
  n.urls.forEach(u => { const p = document.createElement("div"); const a = document.createElement("a"); a.href = u.href; a.target = "_blank"; a.rel = "noopener"; a.textContent = u.label; p.appendChild(a); d.appendChild(p); });
}
function pick(id) {
  const all = Object.values(byId);
  if (cur === id) { all.forEach(x => x.el.classList.remove("on", "dim")); cur = null; show(null); return; }
  cur = id;
  const lit = new Set([id].concat(byId[id].n.links));
  all.forEach(x => { const on = lit.has(x.n.id); x.el.classList.toggle("on", on); x.el.classList.toggle("dim", !on); });
  show(byId[id].n);
}
show(null);
</script>
"""

@st.cache_data(ttl=900, show_spinner="Working out the target companies")
def load():
    _, briefs = targets.all_briefs()
    return briefs, targets.batch_profile()


@st.cache_data(ttl=300, show_spinner=False)
def load_members():
    return pipeline.member_list()


def refresh() -> None:
    load.clear()
    load_members.clear()


members = load_members()
member_names = list(members["name"]) if not members.empty else []
member_ids = dict(zip(members["name"], members["member_id"])) if member_names else {}


def me_id() -> int | None:
    name = st.session_state.get("member")
    return int(member_ids[name]) if name in member_ids else None


def open_company(cid: int) -> None:
    st.session_state[FOCUS] = cid


def back() -> None:
    st.session_state.pop(FOCUS, None)
    st.session_state[VERSION] = st.session_state.get(VERSION, 0) + 1   # clears the selection


def make_draft(a: dict, b: dict) -> None:
    """Logs the action as a draft on the Pipeline page. Nothing is sent."""
    mid = me_id()
    if mid is None:
        return
    ref, contact_id, channel = a.get("ref") or "", None, "email"
    if ref.startswith("hr:"):
        contact_id = int(ref[3:])
    elif ref.startswith("al:"):
        al = next((x for x in b["alumni"] if f"al:{x['id']}" == ref), None)
        if al:
            contact_id = pipeline.add_contact(b["company_id"], al["full_name"],
                                              txt(al["current_title"]) or None, "alumnus",
                                              txt(al["profile_url"]) or None,
                                              source="crustdata_alumni")
        channel = "linkedin"
    elif ref.startswith("link:"):
        channel = "other"
    pipeline.log_outreach(b["company_id"], mid, contact_id, channel, a["text"][:300], a["why"],
                          [], "drafted", "Write the message and send it", date.today())
    load.clear()
    st.toast("Draft added to the Pipeline page's Outreach tab.")


def short_url(u: str) -> str:
    u = u.split("//", 1)[-1]
    return u if len(u) <= 60 else u[:57] + "..."


def flow_data(b: dict) -> list[list[dict]]:
    """The five columns of cards, each with the cards it connects to."""
    nodes = {}

    def node(col, nid, title, sub="", lines=(), urls=()):
        nodes[nid] = {"col": col, "id": nid, "title": txt(title), "sub": txt(sub),
                      "lines": [txt(l) for l in lines if txt(l)],
                      "urls": [u for u in urls if txt(u["href"]).startswith(("http://", "https://"))],
                      "links": set()}

    def link(x, y):
        if x in nodes and y in nodes and x != y:
            nodes[x]["links"].add(y)
            nodes[y]["links"].add(x)

    for p in b["programmes"]:
        node(0, f"p:{p['key']}", p["label"], f"Classes of {p['seasons']}",
             [f"Its batches average about {p['peer_years']} years of experience; "
              f"weight {p['weight']}.", f"Most recent class counts {p['recency']}."],
             [{"href": u, "label": short_url(u)} for u in p["sources"]])

    lines = [("Came to MDI for earlier batches but not recently." if b["relationship"] ==
              "came before" else "Has not recruited from MDI's PGDM-BM before.")]
    if b["postings"] is not None:
        lines.append(f"{targets.plural(b['postings'], 'posting')} in India in the last 30 days.")
    lines += [a["text"] for a in b["alerts"]]
    lines.append(f"{len(b['outreach_rows'])} outreach logged so far." if b["outreach_rows"]
                 else "No outreach logged yet.")
    node(1, "co", b["name"], f"Priority {b['priority']}", lines)

    hr_by = {f"hr:{h['contact_id']}": h for h in b["hr"]}
    al_by = {f"al:{a['id']}": a for a in b["alumni"]}
    link_student = {f"link:{l['id']}": txt(l["student_id"]) for l in b["links"]}
    for path in [p for p in b["paths"] if p["tier"] <= 6][:MAX_CARDS]:
        extra, urls = [path["detail"]], []
        if path["kind"] == "batch":
            extra.append("Agreed to be named." if path.get("consent")
                         else "Not yet agreed to be named.")
        h, a = hr_by.get(path["id"]), al_by.get(path["id"])
        if h and txt(h["email"]):
            extra.append(f"Work email: {h['email']}"
                         + (f" ({h['email_status']})" if h["email_status"] else ""))
        profile = txt((h or a or {}).get("profile_url"))
        if profile:
            urls.append({"href": profile, "label": "Open profile"})
        node(2, path["id"], path["who"], path["tier_name"], extra, urls)

    for s in b["students"][:MAX_CARDS]:
        sub = ("Worked here" if s["worked_there"] else
               f"Ranks it number {s['rank']}" if s["rank"] else
               "Shortlisted" if s["shortlisted"] else
               targets.plural(len(s["role_ids"]), "matching role"))
        node(3, f"s:{s['student_id']}", s["name"], sub, s["why"])

    for r in b["roles"][:MAX_CARDS]:
        names = [n for _, n in r["students"]]
        node(4, f"r:{r['id']}", r["title"], targets.plural(len(names), "student") + " fit",
             [f"From {r['source']}."] + ([f"Matches {targets.join_names(names)}."]
                                         if names else []),
             [{"href": txt(r["url"]), "label": "Open the posting"}] if txt(r["url"]) else [])

    hiring = [p["id"] for p in b["paths"] if p["tier"] in (2, 3, 4, 6) and p["id"] in nodes]
    for s in b["students"][:MAX_CARDS]:
        sid = f"s:{s['student_id']}"
        for rid in s["role_ids"]:
            link(sid, f"r:{rid}")
        for lid, student_id in link_student.items():
            if student_id and student_id == str(s["student_id"]):
                link(sid, lid)
        if s["role_ids"]:
            for h in hiring:
                link(sid, h)
    for r in b["roles"][:MAX_CARDS]:
        if r["students"]:
            for h in hiring:
                link(f"r:{r['id']}", h)
    for nid in list(nodes):
        link("co", nid)

    cols = [[] for _ in range(5)]
    for n in nodes.values():
        cols[n["col"]].append({**n, "links": sorted(n["links"])})
    return cols


def flow_html(b: dict) -> tuple[str, int]:
    cols = flow_data(b)
    data = json.dumps({"cols": cols, "heads": HEADS, "empty": EMPTY}).replace("</", "<\\/")
    tallest = max(3, max(len(c) for c in cols))
    return FLOW.replace("__DATA__", data), 90 + 66 * tallest + 160


def action_row(a: dict, b: dict, i: int) -> None:
    left, right = st.columns([5, 1.5], vertical_alignment="center")
    with left:
        st.markdown(f"**{a['text']}**")
        st.caption(f"{a['level'].capitalize()}. {a['why']}")
    kind, ref, key = a["kind"], a.get("ref") or "", f"tg-act-{b['company_id']}-{i}"
    if kind in DRAFTABLE:
        right.button("Create draft", key=key, on_click=make_draft, args=(a, b),
                     disabled=me_id() is None,
                     help="Logs a draft on the Pipeline page. Nothing is sent.")
    elif kind in ("reveal", "find_hr"):
        with right.popover("Command"):
            st.code(f"RUN_MODE=full python scripts/work_targets.py --contacts "
                    f"--only {b['domain']}", language="bash")
            st.caption("The search is free; it asks before revealing any email.")
    elif kind == "find_alumni":
        with right.popover("Command"):
            st.code(f"RUN_MODE=full python scripts/work_targets.py --alumni "
                    f"--only {b['domain']} --per-company 5", language="bash")
            st.caption("About 1.7 Crustdata credits; it asks before spending.")
    elif kind == "fetch_roles":
        right.page_link("views/companies.py", label="Companies page",
                        icon=":material/apartment:")
    elif kind == "follow_up":
        right.page_link("views/pipeline.py", label="Pipeline", icon=":material/handshake:")
    elif kind == "put_forward" and ref.startswith("job:"):
        role = next((r for r in b["roles"] if f"job:{r['id']}" == ref), None)
        if role and txt(role["url"]):
            right.link_button("Open role", role["url"], icon=":material/open_in_new:")


def overview(briefs: dict, profile: dict) -> None:
    st.title("Target companies")
    ui.prose(f"{len(briefs)} companies that recruit from peer executive programmes, highest "
             "priority first. Select one to open its flow.", "quiet")
    rows = []
    for cid, b in briefs.items():
        best = next((p for p in b["paths"] if p["tier"] <= 5), None)
        rows.append({"company_id": cid, "Company": b["name"], "Priority": b["priority"],
                     "Winnable": b["parts"]["winnable"], "Warmth": b["parts"]["warmth"],
                     "Demand": b["parts"]["demand"],
                     "Alert": "Hiring now" if b["alerts"] else "",
                     "Best way in": (f"{best['who']} ({best['tier_name'].lower()})"
                                     if best else "None yet"),
                     "Next action": b["actions"][0]["text"] if b["actions"] else ""})
        df = pd.DataFrame(rows)
    key = f"tg-table-{st.session_state.get(VERSION, 0)}"

    def chosen() -> None:
        picked = st.session_state[key]["selection"]["rows"]
        if picked:
            open_company(int(df.iloc[picked[0]]["company_id"]))

    st.dataframe(
        df, key=key, hide_index=True, width="stretch", on_select=chosen,
        selection_mode="single-row",
        column_config={"company_id": None,
                       "Priority": st.column_config.ProgressColumn(
                           "Priority", min_value=0, max_value=100, format="%d")})
    st.button("Refresh", on_click=refresh, icon=":material/refresh:",
              help="Reload after running a script. The page also refreshes on its own "
                   "every 15 minutes.")
    with st.expander("How the priority is worked out"):
        w = targets.PRIORITY_WEIGHTS
        ui.quiet(f"Priority is {round(w['winnable'] * 100)}% winnable, "
                 f"{round(w['warmth'] * 100)}% warmth and {round(w['demand'] * 100)}% demand, "
                 "each scored out of 100.")
        ui.quiet("Winnable: how much the company recruits from peer programmes whose batches "
                 "have similar experience to ours, recently. Warmth: the strongest way in, "
                 "from a batch student who worked there down to a cold approach. Demand: "
                 "students who could get roles there, and how much it is hiring.")
        ui.quiet(f"Batch 39 experience used: {profile['years']} years ({profile['source']}).")
        st.dataframe(pd.DataFrame([{"Peer programme": k, "Their batch (years)": v["years"],
                                    "Weight": v["weight"], "Source": v["source"]}
                                   for k, v in profile["peers"].items()]),
                     hide_index=True, width="stretch")


def company(b: dict) -> None:
    st.button("Back to all companies", on_click=back, icon=":material/arrow_back:")
    st.title(b["name"])
    ui.prose("Came to MDI for earlier batches but not recently." if b["relationship"] ==
             "came before" else "Has not recruited from MDI's PGDM-BM before.", "quiet")
    p = b["parts"]
    for col, (label, value) in zip(st.columns(4), [
            ("Priority", b["priority"]), ("Winnable", p["winnable"]),
            ("Warmth", p["warmth"]), ("Demand", p["demand"])]):
        col.metric(label, value)

    head, who = st.columns([3, 1.2], vertical_alignment="bottom")
    head.subheader("Next actions")
    if member_names:
        if st.session_state.get("member") not in member_names:
            st.session_state["member"] = member_names[0]
        who.selectbox("You are", member_names, key="member", disabled=bool(st.session_state.get("member_locked")))
    else:
        ui.quiet("Add yourself as a placecom member on the Pipeline page to create drafts.")
    acts = b["actions"]
    if not acts:
        ui.quiet("Nothing to do here right now.")
    for i, a in enumerate(acts[:SHOWN]):
        action_row(a, b, i)
    if len(acts) > SHOWN:
        with st.expander(f"Show all {len(acts)} actions"):
            for i, a in enumerate(acts[SHOWN:], SHOWN):
                action_row(a, b, i)

    st.subheader("Flow")
    html, height = flow_html(b)
    components.html(html, height=height, scrolling=False)

    t1, t2, t3, t4 = st.tabs(["Ways in", "Students", "Open roles", "Why this company"])
    with t1:
        hr_by = {f"hr:{h['contact_id']}": h for h in b["hr"]}
        al_by = {f"al:{a['id']}": a for a in b["alumni"]}
        rows = []
        for path in b["paths"]:
            if path["tier"] == 7:
                continue
            h, a = hr_by.get(path["id"]), al_by.get(path["id"])
            rows.append({"Tier": path["tier"], "Way in": path["tier_name"], "Who": path["who"],
                         "Detail": path["detail"], "Email": txt(h["email"]) if h else "",
                         "Profile": txt((h or a or {}).get("profile_url")) or None})
        st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch",
                     column_config={"Profile": st.column_config.LinkColumn(
                         "Profile", display_text="Open")})
    with t2:
        if b["students"]:
            st.dataframe(pd.DataFrame([{
                "Student": s["name"], "Why": " ".join(s["why"]),
                "Matching roles": len(s["role_ids"]), "Ranking": s["rank"],
                "Shortlisted": s["shortlisted"], "Worked there": s["worked_there"]}
                for s in b["students"]]), hide_index=True, width="stretch")
        else:
            ui.empty("No student fits yet. More will appear as Batch 39 profiles are imported.")
    with t3:
        if b["roles"]:
            st.dataframe(pd.DataFrame([{
                "Role": r["title"], "Source": r["source"],
                "Students who fit": ", ".join(n for _, n in r["students"]),
                "Posting": txt(r["url"]) or None} for r in b["roles"]]),
                hide_index=True, width="stretch",
                column_config={"Posting": st.column_config.LinkColumn(
                    "Posting", display_text="Open")})
        else:
            ui.empty("No open roles stored for this company yet.")
    with t4:
        if b["programmes"]:
            st.dataframe(pd.DataFrame([{
                "Peer programme": g["label"], "Classes": g["seasons"],
                "Their batch (years)": g["peer_years"], "Weight": g["weight"],
                "Recency": g["recency"], "Source": g["sources"][0] if g["sources"] else None}
                for g in b["programmes"]]), hide_index=True, width="stretch",
                column_config={"Source": st.column_config.LinkColumn("Source")})
        else:
            ui.empty("No peer evidence stored for this company.")


briefs, profile = load()
if not briefs:
    st.title("Target companies")
    ui.empty("None of the ten target companies is tracked yet. Add them with "
             "scripts/work_targets.py.")
    st.stop()

focus = st.session_state.get(FOCUS)
if focus in briefs:
    company(briefs[focus])
else:
    overview(briefs, profile)