"""One student's own paths: the companies where they could get a role (the committee's target
companies, their shortlist and their top-ranked companies) and the ways in at each. Shows only
what this student should see: batchmates who agreed to be named, MDI alumni, and whether the
committee has a contact. Contact details and other students' fit stay with the committee."""
from sqlalchemy import func, select

from . import shortlist, targets
from .db import engine
from .rankings import student_rankings

TOP_RANKED = 10
MAX_ALUMNI = 6
WAY_WORDS = {1: "Batchmate who worked here", 2: "MDI alumnus in hiring",
             3: "Placement committee", 5: "MDI alumnus"}
txt = targets.txt


def companies_for(sid: str, top: int = TOP_RANKED) -> dict[int, set]:
    """{company_id: {"target", "shortlist", "ranked"}} for this student."""
    tags = {}
    for cid in targets.target_companies()["company_id"]:
        tags.setdefault(int(cid), set()).add("target")
    for cid in shortlist.get(sid):
        tags.setdefault(int(cid), set()).add("shortlist")
    r = student_rankings
    with engine.connect() as conn:
        latest = conn.execute(select(func.max(r.c.ranked_on)).where(
            r.c.student_id == str(sid), r.c.kind == "company")).scalar()
        if latest:
            for cid, _ in conn.execute(select(r.c.item_id, r.c.rank).where(
                    r.c.student_id == str(sid), r.c.kind == "company",
                    r.c.ranked_on == latest, r.c.rank <= top)).all():
                tags.setdefault(int(cid), set()).add("ranked")
    return tags


def paths(sid: str) -> list[dict]:
    """Every company where this student fits, with their own ways in, best first."""
    tags = companies_for(sid)
    if not tags:
        return []
    out = []
    for cid, b in targets.briefs_for(list(tags)).items():
        me = next((s for s in b["students"] if str(s["student_id"]) == str(sid)), None)
        if me is None:
            continue
        ways = []
        for l in b["links"]:
            if not l["consent"] or txt(l["student_id"]) == str(sid) \
                    or l["student_name"].lower() == txt(me["name"]).lower():
                continue
            ways.append({"tier": 1, "who": l["student_name"],
                         "detail": txt(l["link"]) or "Former employee", "url": ""})
        for a in b["alumni"]:
            ways.append({"tier": 2 if a["path_type"] == "hiring_contact" else 5,
                         "who": a["full_name"], "detail": txt(a["current_title"]) or a["what"],
                         "url": txt(a["profile_url"])})
        if any(txt(h["email"]) for h in b["hr"]):
            ways.append({"tier": 3, "who": "Placement committee",
                         "detail": "Has a hiring contact here. Ask them to put you forward.",
                         "url": ""})
        ways.sort(key=lambda w: (w["tier"], w["who"]))
        alumni_kept = 0
        kept = []
        for w in ways:                    # cap the alumni so the list stays readable
            if w["tier"] == 5:
                alumni_kept += 1
                if alumni_kept > MAX_ALUMNI:
                    continue
            kept.append(w | {"kind": WAY_WORDS[w["tier"]]})
        out.append({
            "company_id": cid, "name": b["name"], "tags": tags.get(cid, set()),
            "worked_there": me["worked_there"], "rank": me["rank"],
            "shortlisted": me["shortlisted"], "roles": me["roles"], "ways": kept,
            "postings": b["postings"], "peer_programmes": b["peer_programmes"],
            "programmes": [p["label"] for p in b["programmes"]],
            "hiring": [a["text"] for a in b["alerts"] if a["kind"] == "hiring"]})
    out.sort(key=lambda c: (-len(c["roles"]), min((w["tier"] for w in c["ways"]), default=9),
                            c["name"]))
    return out