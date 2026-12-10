"""Target companies worked out for the committee and student pages: why each company is worth
the effort, how winnable it is for a batch like ours, the ways in (strongest first), the
students who could get roles there, hiring-moment alerts and a ranked list of next actions.
Reads stored data only: no model, no credits. Everything for all companies is read in a few
bulk queries, because each trip to the database costs time."""
import json
import math
from datetime import date, datetime, timedelta
from itertools import count

import pandas as pd
from sqlalchemy import or_, select

from . import batch_links as bl
from . import peer_recruiters as peers
from . import pipeline, signals
from . import shortlist as sl
from . import students as student_store
from .agents.alumni_finder import PATH_ORDER
from .db import alumni, companies, contacts, engine, hiring_snapshots, job_listings
from .external_jobs import external_jobs
from .rankings import student_rankings
from .roles import domain_matches, student_terms, title_matches

# "lapsed": came for earlier batches but not recently. "new": never came.
TARGETS = {
    "genpact.com": "lapsed", "cognizant.com": "lapsed", "pwc.com": "lapsed",
    "ey.com": "lapsed", "hsbc.com": "lapsed", "mckinsey.com": "new",
    "icicibank.com": "new", "axisbank.com": "new", "persistent.com": "new",
    "rpggroup.com": "new",
}
# Average work experience of each peer batch, in years, and where the figure comes from.
# Change an estimate here when a report gives the real number.
PEER_EXPERIENCE = {
    "iimk-pgpbl": (5.3, "reports: 5.2, 4.9 and 5.7 years for 2024 to 2026"),
    "iimm-pgpex": (4.0, "estimate: the programme asks for 3+ years"),
    "iimb-epgp": (7.0, "estimate: about 7 years in its recent reports"),
    "iimi-epgp": (7.6, "report: 7.6 years for 2025-26"),
    "iima-pgpx": (7.0, "estimate: the programme asks for 4+ years"),
    "iiml-ipmx": (8.7, "report: about 8.7 years for 2022-23"),
    "iimc-mbaex": (7.0, "estimate: the programme asks for 5+ years"),
    "xlri-expgdm": (7.0, "estimate"),
}
DEFAULT_BATCH_YEARS = 4.8          # from the 44 profiles in the Batch 39 brochure
MIN_PROFILES = 20                  # use the live batch average only once this many profiles exist
ESTIMATE_CAP = 0.7                 # an estimated peer figure can't earn the full weight
RECENCY = {2026: 1.0, 2025: 0.85, 2024: 0.7, 2023: 0.55}
PRIORITY_WEIGHTS = {"winnable": 0.5, "warmth": 0.3, "demand": 0.2}
WARMTH = {1: 1.0, 2: 0.85, 3: 0.7, 4: 0.55, 5: 0.4, 6: 0.2, 7: 0.0}
FIT_RANK = 30                      # a company in a student's top 30 counts as one of their targets
ALERT_DAYS = 7
ALERT_KINDS = {"surge", "started_hiring"}
TIERS = {1: "Batch student who worked there", 2: "MDI alumnus in hiring",
         3: "Campus hiring contact", 4: "Talent acquisition contact", 5: "MDI alumnus",
         6: "Hiring contact to find or reveal", 7: "Cold approach"}
PATH_WORDS = {"hiring_contact": "Works in hiring", "same_function": "Works in a related function",
              "senior": "Senior leader", "alumnus": "MDI alumnus"}
PRIORITY = {1: "urgent", 2: "warm path", 3: "ready match", 4: "groundwork"}


def txt(v) -> str:
    return "" if v is None or (isinstance(v, float) and pd.isna(v)) else str(v)


def plural(n: int, word: str) -> str:
    return f"{n} {word}" + ("" if n == 1 else "s")


def first_name(full: str) -> str:
    parts = [p for p in txt(full).replace("Dr.", "").split() if p]
    return parts[0] if parts else txt(full)


def join_names(names: list[str]) -> str:
    names = [n for n in names if n]
    if not names:
        return ""
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]


# ---------- how winnable a company is ----------

def similarity(peer_years: float, batch_years: float) -> float:
    """1.0 for a peer batch within a year of ours, falling as the gap grows."""
    gap = abs(peer_years - batch_years)
    return 1.0 if gap <= 1 else 0.7 if gap <= 2 else 0.45 if gap <= 3 else 0.25


def peer_weight(key: str, years: float) -> float:
    peer_years, source = PEER_EXPERIENCE.get(key, (7.0, "estimate"))
    weight = similarity(peer_years, years)
    return min(weight, ESTIMATE_CAP) if source.startswith("estimate") else weight


def batch_years(roster: pd.DataFrame | None = None) -> tuple[float, str]:
    roster = student_store.listing() if roster is None else roster
    n = 0
    if not roster.empty and "total_experience_months" in roster:
        months = pd.to_numeric(roster["total_experience_months"], errors="coerce").dropna()
        months = months[months > 0]
        n = len(months)
        if n >= MIN_PROFILES:
            return round(float(months.mean()) / 12, 1), f"average of {n} student profiles"
    return DEFAULT_BATCH_YEARS, (f"brochure average; only {n} student profiles in Placecom so far"
                                 if n else "brochure average")


def _programme_value(key: str, seasons: list[int], years: float) -> dict:
    peer_years = PEER_EXPERIENCE.get(key, (7.0, "estimate"))[0]
    weight = peer_weight(key, years)
    recency = max(RECENCY.get(s, 0.5) for s in seasons)
    value = weight * recency * (1 + 0.1 * (len(seasons) - 1))
    return {"weight": weight, "recency": recency, "value": value, "peer_years": peer_years}


def _max_value(years: float) -> float:
    return sum(_programme_value(k, peers.seasons_for(k), years)["value"] for k in peers.PROGRAMMES)


# ---------- bulk reads: one query per table for all companies ----------

def _roles_by(ids: list[int]) -> dict[int, list[dict]]:
    out = {c: [] for c in ids}
    with engine.connect() as conn:
        for r in conn.execute(select(job_listings.c.company_id, job_listings.c.job_id,
                                     job_listings.c.title, job_listings.c.url,
                                     job_listings.c.description, job_listings.c.first_seen)
                              .where(job_listings.c.company_id.in_(ids),
                                     job_listings.c.status == "open")):
            out[int(r.company_id)].append({
                "id": f"j{r.job_id}", "title": r.title, "url": r.url,
                "text": r.description or "", "source": "Crustdata", "first_seen": r.first_seen})
        for r in conn.execute(select(external_jobs.c.company_id, external_jobs.c.id,
                                     external_jobs.c.title, external_jobs.c.url,
                                     external_jobs.c.snippet, external_jobs.c.first_seen,
                                     external_jobs.c.source)
                              .where(external_jobs.c.company_id.in_(ids),
                                     external_jobs.c.status == "open")):
            out[int(r.company_id)].append({
                "id": f"x{r.id}", "title": r.title, "url": r.url, "text": r.snippet or "",
                "source": (r.source or "Adzuna").title(), "first_seen": r.first_seen})
    for cid, rows in out.items():        # one entry per title
        seen, kept = set(), []
        for r in rows:
            k = txt(r["title"]).strip().lower()
            if k and k not in seen:
                seen.add(k)
                kept.append(r)
        out[cid] = kept
    return out


def _alumni_by(ids: list[int]) -> dict[int, list[dict]]:
    out = {c: [] for c in ids}
    with engine.connect() as conn:
        for r in conn.execute(select(alumni.c.company_id, alumni.c.id, alumni.c.full_name,
                                     alumni.c.current_title, alumni.c.path_type,
                                     alumni.c.profile_url)
                              .where(alumni.c.company_id.in_(ids))).mappings():
            row = {k: r[k] for k in ("id", "full_name", "current_title", "path_type",
                                     "profile_url")}
            row["what"] = PATH_WORDS.get(r["path_type"], "MDI alumnus")
            out[int(r["company_id"])].append(row)
    for cid in out:
        out[cid].sort(key=lambda a: (PATH_ORDER.get(a["path_type"], 9), a["full_name"]))
    return out


def _hr_by(ids: list[int]) -> dict[int, list[dict]]:
    out = {c: [] for c in ids}
    with engine.connect() as conn:
        for r in conn.execute(select(contacts.c.company_id, contacts.c.contact_id,
                                     contacts.c.full_name, contacts.c.title, contacts.c.email,
                                     contacts.c.profile_url, contacts.c.notes)
                              .where(contacts.c.company_id.in_(ids),
                                     contacts.c.contact_type.in_(["recruiter", "hr_leader",
                                                                  "hiring_manager"]),
                                     or_(contacts.c.source.is_(None),
                                         contacts.c.source != "crustdata_alumni"))
                              ).mappings():
            notes = r["notes"] or ""
            row = {k: r[k] for k in ("contact_id", "full_name", "title", "email",
                                     "profile_url", "notes")}
            row["email_status"] = notes.split(" email ", 1)[1] if " email " in notes else None
            out[int(r["company_id"])].append(row)
    return out


def _postings_by(ids: list[int]) -> dict[int, int]:
    """The latest all-roles posting count for each company."""
    t, out = hiring_snapshots, {}
    with engine.connect() as conn:
        for cid, postings in conn.execute(
                select(t.c.company_id, t.c.postings)
                .where(t.c.company_id.in_(ids), t.c.role_family == "all_roles")
                .order_by(t.c.checked_on.desc())).all():
            out.setdefault(int(cid), int(postings))
    return out


def _shared(company_ids: list[int]) -> dict:
    """Everything every company needs, read once."""
    ids = [int(c) for c in company_ids]
    pe = peers.table()
    if not pe.empty:
        pe = pe[pe["verified"] != "not_on_page"].copy()
        pe["key"] = pe["company"].map(peers.company_key)
    with engine.connect() as conn:
        ranks = pd.read_sql(select(student_rankings.c.student_id, student_rankings.c.item_id,
                                   student_rankings.c.rank, student_rankings.c.ranked_on)
                            .where(student_rankings.c.kind == "company",
                                   student_rankings.c.item_id.in_(ids)), conn)
        shortlists = pd.read_sql(select(sl.shortlist.c.student_id, sl.shortlist.c.company_id)
                                 .where(sl.shortlist.c.company_id.in_(ids)), conn)
    rank_of = {}
    if not ranks.empty:
        latest = ranks.groupby("student_id")["ranked_on"].transform("max")
        for r in ranks[ranks["ranked_on"] == latest].itertuples():
            rank_of[(str(r.student_id), int(r.item_id))] = int(r.rank)
    roster = student_store.listing()
    names = (dict(zip(roster["student_id"].astype(str), roster["full_name"]))
             if not roster.empty else {})
    recs = {str(k): v for k, v in (student_store.get_many(list(names)) if names else {}).items()}
    terms = {sid: student_terms(json.dumps(rec.get("role_detail") or []),
                                json.dumps(rec.get("profile") or {}))
             for sid, rec in recs.items()}
    years, years_source = batch_years(roster)
    od = pipeline.outreach_list()
    return {"peers": pe, "rank_of": rank_of, "names": names, "terms": terms,
            "short": {(str(r.student_id), int(r.company_id)) for r in shortlists.itertuples()},
            "outreach": od[od["company_id"].isin(ids)] if not od.empty else od,
            "links": bl.listing(ids), "signals": signals.recent(ALERT_DAYS),
            "roles": _roles_by(ids), "alumni": _alumni_by(ids), "hr": _hr_by(ids),
            "postings": _postings_by(ids), "years": years, "years_source": years_source,
            "max_value": _max_value(years)}


# ---------- one company ----------

def _students(cid: int, company: str, roles: list[dict], links: list[dict],
              shared: dict) -> list[dict]:
    by_id = {str(l["student_id"]): l for l in links if txt(l["student_id"])}
    by_name = {l["student_name"].lower(): l for l in links}
    out = []
    for sid, name in shared["names"].items():
        rank = shared["rank_of"].get((sid, cid))
        top = rank is not None and rank <= FIT_RANK
        short = (sid, cid) in shared["short"]
        link = by_id.get(sid) or by_name.get(txt(name).lower())
        pairs = shared["terms"].get(sid, [])
        matched = [r for r in roles if any(title_matches(txt(r["title"]), t)
                                           and domain_matches(r["text"], d) for t, d in pairs)]
        if not (top or short or link or matched):
            continue
        why = []
        if link:
            why.append(f"Used to work here: {txt(link['link']) or 'former employee'}.")
        if top:
            why.append(f"{company} is number {rank} in their company ranking.")
        if short:
            why.append(f"{company} is on their shortlist.")
        if matched:
            why.append(f"{len(matched)} open "
                       + ("role here matches" if len(matched) == 1 else "roles here match")
                       + " their target roles.")
        out.append({"student_id": sid, "name": name, "rank": rank if top else None,
                    "shortlisted": short, "worked_there": bool(link),
                    "link_consent": bool(link and link["consent"]), "why": why,
                    "roles": [{k: r[k] for k in ("id", "title", "url", "source")}
                              for r in matched],
                    "role_ids": [r["id"] for r in matched]})
    out.sort(key=lambda s: (not s["worked_there"], -len(s["role_ids"]), s["rank"] or 999))
    return out


def _paths(links: list[dict], alumni_rows: list[dict], hr_rows: list[dict]) -> list[dict]:
    """Every way in, strongest first."""
    out = []
    for l in links:
        out.append({"tier": 1, "kind": "batch", "who": l["student_name"],
                    "detail": txt(l["link"]) or "Former employee", "id": f"link:{l['id']}",
                    "consent": bool(l["consent"]), "order": 0})
    for a in alumni_rows:
        out.append({"tier": 2 if a["path_type"] == "hiring_contact" else 5, "kind": "alumnus",
                    "who": a["full_name"], "detail": txt(a["current_title"]) or a["what"],
                    "id": f"al:{a['id']}", "order": PATH_ORDER.get(a["path_type"], 9)})
    for h in hr_rows:
        title = txt(h["title"]).lower()
        tier = (6 if not txt(h["email"]) else
                3 if ("campus" in title or "university" in title) else 4)
        out.append({"tier": tier, "kind": "hr", "who": h["full_name"],
                    "detail": txt(h["title"]) or "Hiring contact",
                    "id": f"hr:{h['contact_id']}", "order": 0})
    if not hr_rows:
        out.append({"tier": 6, "kind": "find_hr", "who": "Hiring contacts",
                    "detail": "Not searched yet. The search is free.", "id": "find:hr",
                    "order": 0})
    out.append({"tier": 7, "kind": "cold", "who": "Careers page",
                "detail": "Apply or write in without an introduction.", "id": "cold", "order": 0})
    out.sort(key=lambda p: (p["tier"], p["order"], p["who"]))
    for p in out:
        p["tier_name"] = TIERS[p["tier"]]
    return out


def _alerts(name: str, roles: list[dict], shared: dict) -> list[dict]:
    out = []
    sig = shared["signals"]
    if not sig.empty:
        for r in sig[(sig["company"] == name) & sig["kind"].isin(ALERT_KINDS)].itertuples():
            fam = txt(r.role_family).replace("_", " ")
            out.append({"kind": "hiring", "on": r.detected_on,
                        "text": (f"Started hiring for {fam}: {plural(int(r.current), 'posting')}."
                                 if r.kind == "started_hiring" else
                                 f"Hiring for {fam} jumped from {r.previous} to "
                                 f"{plural(int(r.current), 'posting')}.")})
    since = pd.Timestamp(datetime.now() - timedelta(days=ALERT_DAYS))
    fresh = [r for r in roles if r["students"] and r.get("first_seen") is not None
             and pd.Timestamp(r["first_seen"]) >= since]
    if fresh:
        out.append({"kind": "roles", "on": None,
                    "text": f"{len(fresh)} new open "
                            + ("role matches" if len(fresh) == 1 else "roles match")
                            + " students this week."})
    return out


def _actions(b: dict) -> list[dict]:
    """Every action that applies to this company, ranked. Nothing here sends anything."""
    acts, order, today = [], count(), date.today()

    def act(priority, kind, text, why, ref=None):
        acts.append({"priority": priority, "level": PRIORITY[priority], "kind": kind,
                     "text": text, "why": why, "ref": ref, "order": next(order)})

    for o in b["outreach_rows"]:
        if o["status"] in pipeline.OPEN_STATUSES and o["due"] and o["due"] <= today:
            act(1, "follow_up", f"Follow up with {o['contact'] or 'your contact'}",
                f"The next step was due on {o['due']:%d %b}: {o['next_action'] or 'no note'}.",
                f"out:{o['id']}")
    usable = [p for p in b["paths"] if p["tier"] <= 5 and p["who"] not in b["contacted"]]
    best = usable[0] if usable else None
    if b["alerts"]:
        act(1, "alert", "Act on this week's hiring",
            b["alerts"][0]["text"] + (f" Best way in: {best['who']} ({best['tier_name']})."
                                      if best else ""),
            best["id"] if best else None)
    skip = best["id"] if (b["alerts"] and best) else None
    warm = [p for p in b["paths"] if p["kind"] in ("batch", "alumnus", "hr")
            and p["who"] not in b["contacted"] and p["id"] != skip]
    for p in warm[:2]:
        if p["kind"] == "batch":
            act(2, "intro", f"Ask {first_name(p['who'])} for an introduction to their "
                            "former team",
                p["detail"] + ("." if p["consent"] else
                               ". They haven't agreed to be named yet, so ask them first."),
                p["id"])
        elif p["kind"] == "alumnus":
            act(2, "alumnus", f"Message {p['who']} on LinkedIn",
                f"MDI alumnus working here: {p['detail']}.", p["id"])
        elif p["tier"] == 6:
            act(2, "reveal", f"Reveal {p['who']}'s work email",
                f"{p['detail']}. Revealing costs about 1 Apollo credit.", p["id"])
        else:
            act(2, "email_hr", f"Email {p['who']}", f"{p['detail']}.", p["id"])
    matched = [r for r in b["roles"] if r["students"]]
    if matched:
        r = matched[0]
        act(3, "put_forward",
            f"Put forward {join_names([first_name(n) for _, n in r['students'][:3]])} "
            f"for {r['title']}",
            "Their target roles match this open role.", f"job:{r['id']}")
    elif b["students"]:
        act(3, "put_forward",
            f"Introduce {join_names([first_name(s['name']) for s in b['students'][:3]])} "
            f"to {b['name']}",
            "They rank or shortlisted it, but no stored open role matches them yet.",
            f"stu:{b['students'][0]['student_id']}")
    if not b["hr"]:
        act(4, "find_hr", "Find hiring contacts",
            f"Free Apollo search: scripts/work_targets.py --contacts --only {b['domain']}",
            "find:hr")
    if not b["alumni"]:
        act(4, "find_alumni", "Find MDI alumni working here",
            f"About 1.7 Crustdata credits for five people: scripts/work_targets.py --alumni "
            f"--only {b['domain']} --per-company 5", "find:alumni")
    if not b["roles"]:
        act(4, "fetch_roles", "Fetch this company's open roles",
            "Uses Crustdata credits; run it from the Companies page.", "find:roles")
    acts.sort(key=lambda a: (a["priority"], a["order"]))
    return acts


def _priority(b: dict, cohort: int) -> tuple[dict, int]:
    """Winnable, warmth and demand, each out of 100, and the combined priority."""
    warmth = WARMTH[min((p["tier"] for p in b["paths"]), default=7)]
    students = min(1.0, len(b["students"]) / max(5, round(0.1 * cohort)))
    hiring = min(1.0, math.log10((b["postings"] or 0) + 1) / 3)
    demand = 0.6 * students + 0.4 * hiring
    parts = {"winnable": b["score"], "warmth": round(100 * warmth),
             "demand": round(100 * demand)}
    w = PRIORITY_WEIGHTS
    total = w["winnable"] * b["score"] + w["warmth"] * 100 * warmth + w["demand"] * 100 * demand
    return parts, round(total)


def _brief(cid: int, name: str, domain: str, relationship: str, shared: dict) -> dict:
    programmes, total = [], 0.0
    pe = shared["peers"]
    if not pe.empty:
        for key, g in pe[pe["key"] == peers.company_key(name)].groupby("programme_key"):
            if key not in peers.PROGRAMMES:
                continue
            seasons = sorted({int(s) for s in g["season"]})
            v = _programme_value(key, seasons, shared["years"])
            total += v["value"]
            programmes.append({
                "key": key, "label": peers.label(key), "short": peers.PROGRAMMES[key][0],
                "seasons": ", ".join(str(s) for s in seasons), "season_list": seasons,
                "sources": sorted(set(g["source_url"])), **v})
    programmes.sort(key=lambda p: -p["value"])
    raw_roles = shared["roles"].get(cid, [])
    lk = shared["links"]
    links = lk[lk["company_id"] == cid].to_dict("records") if not lk.empty else []
    studs = _students(cid, name, raw_roles, links, shared)
    who = {}
    for s in studs:
        for rid in s["role_ids"]:
            who.setdefault(rid, []).append((s["student_id"], s["name"]))
    roles = sorted(({k: r[k] for k in ("id", "title", "url", "source", "first_seen")}
                    | {"students": who.get(r["id"], [])} for r in raw_roles),
                   key=lambda r: (-len(r["students"]), txt(r["title"])))
    matched_ids = {s["student_id"] for s in studs if s["worked_there"]}
    matched_names = {txt(s["name"]).lower() for s in studs if s["worked_there"]}
    unmatched = [l for l in links if txt(l["student_id"]) not in matched_ids
                 and l["student_name"].lower() not in matched_names]
    od = shared["outreach"]
    rows = []
    if not od.empty:
        for r in od[od["company_id"] == cid].itertuples():
            due = pd.to_datetime(r.next_action_date, errors="coerce")
            rows.append({"id": int(r.outreach_id), "contact": txt(r.contact) or None,
                         "status": r.status, "channel": txt(r.channel) or None,
                         "next_action": txt(r.next_action) or None,
                         "due": due.date() if pd.notna(due) else None})
    alumni_rows, hr_rows = shared["alumni"].get(cid, []), shared["hr"].get(cid, [])
    b = {"company_id": cid, "name": name, "domain": domain, "relationship": relationship,
         "score": round(100 * total / shared["max_value"]) if shared["max_value"] else 0,
         "peer_programmes": len(programmes), "programmes": programmes,
         "postings": shared["postings"].get(cid), "roles": roles, "students": studs,
         "links": links, "former": [{"student": l["student_name"], "link": txt(l["link"])}
                                    for l in links],
         "unmatched_links": [{"student": l["student_name"], "link": txt(l["link"])}
                             for l in unmatched],
         "alumni": alumni_rows, "hr": hr_rows, "outreach_rows": rows,
         "outreach": [{"contact": o["contact"], "status": o["status"],
                       "channel": o["channel"]} for o in rows],
         "contacted": {o["contact"] for o in rows if o["contact"]}}
    b["paths"] = _paths(links, alumni_rows, hr_rows)
    b["alerts"] = _alerts(name, roles, shared)
    b["actions"] = _actions(b)
    b["parts"], b["priority"] = _priority(b, len(shared["names"]))
    return b


# ---------- entry points ----------

def target_companies() -> pd.DataFrame:
    with engine.connect() as conn:
        df = pd.read_sql(select(companies.c.company_id, companies.c.name, companies.c.domain)
                         .where(companies.c.domain.in_(list(TARGETS))), conn)
    df["relationship"] = ["came before" if TARGETS.get(d) == "lapsed" else "new"
                          for d in df["domain"]]
    return df.sort_values("name").reset_index(drop=True)


def briefs_for(company_ids: list[int]) -> dict:
    """Briefs for any tracked companies, not only the ten. Used by the student view."""
    with engine.connect() as conn:
        rows = conn.execute(select(companies.c.company_id, companies.c.name,
                                   companies.c.domain)
                            .where(companies.c.company_id.in_([int(c) for c in company_ids]))
                            ).all()
    shared = _shared([int(r[0]) for r in rows])
    return {int(cid): _brief(int(cid), name, txt(domain),
                             {"lapsed": "came before", "new": "new"}.get(
                                 TARGETS.get(txt(domain)), "other"), shared)
            for cid, name, domain in rows}


def all_briefs() -> tuple[pd.DataFrame, dict]:
    """The ten target companies, as (companies, {company_id: brief}), highest priority first."""
    cos = target_companies()
    shared = _shared([int(c) for c in cos["company_id"]])
    briefs = {int(r.company_id): _brief(int(r.company_id), r.name, r.domain, r.relationship,
                                        shared)
              for r in cos.itertuples()}
    briefs = dict(sorted(briefs.items(), key=lambda kv: -kv[1]["priority"]))
    return cos, briefs


def batch_profile() -> dict:
    """How the score's experience comparison was made, for showing on the page."""
    years, source = batch_years()
    return {"years": years, "source": source,
            "peers": {peers.label(k): {"years": v[0], "source": v[1],
                                       "weight": peer_weight(k, years)}
                      for k, v in PEER_EXPERIENCE.items() if k in peers.PROGRAMMES}}



def week_alerts(days: int = ALERT_DAYS) -> list[dict]:
    """Hiring jumps and overdue follow-ups at the target companies, from three quick queries.
    For the Today page; matching roles to students stays on the Target companies page."""
    cos = target_companies()
    if cos.empty:
        return []
    ids = dict(zip(cos["name"], cos["company_id"].astype(int)))
    out = []
    sig = signals.recent(days)
    if not sig.empty:
        for r in sig[sig["company"].isin(ids) & sig["kind"].isin(ALERT_KINDS)].itertuples():
            fam = txt(r.role_family).replace("_", " ")
            out.append({"company_id": ids[r.company], "company": r.company, "kind": "hiring",
                        "on": r.detected_on,
                        "text": (f"Started hiring for {fam}: {plural(int(r.current), 'posting')}."
                                 if r.kind == "started_hiring" else
                                 f"Hiring for {fam} jumped from {r.previous} to "
                                 f"{plural(int(r.current), 'posting')}.")})
    due = pipeline.due_follow_ups()
    if not due.empty:
        for r in due[due["company_id"].isin(list(ids.values()))].itertuples():
            d = pd.to_datetime(r.next_action_date, errors="coerce")
            out.append({"company_id": int(r.company_id), "company": r.company,
                        "kind": "follow_up", "on": d.date() if pd.notna(d) else None,
                        "text": f"Follow up with {txt(r.contact) or 'your contact'}: "
                                f"{txt(r.next_action) or 'the next step is due'}."})
    out.sort(key=lambda a: (a["kind"] != "follow_up",
                            -(a["on"].toordinal() if a["on"] else 0)))
    return out