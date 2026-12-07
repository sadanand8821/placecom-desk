"""Works the ten target companies: who at each is worth contacting, and drafts to send.

  RUN_MODE=full python scripts/work_targets.py                              # free: where each stands
  RUN_MODE=full python scripts/work_targets.py --alumni                     # Crustdata credits, asks first
  RUN_MODE=full python scripts/work_targets.py --contacts                   # Apollo: search free, reveal asks first
  RUN_MODE=full python scripts/work_targets.py --draft --member "Your Name" # Pipeline drafts, nothing sent

Emails are never sent from here. Drafts appear on the Pipeline page's Outreach tab, where a
member edits them, attaches the brochure and sends from executiveplacements@mdi.ac.in."""
import argparse
import csv
import os
import re
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

MODE = os.environ.get("RUN_MODE")
if MODE not in ("mock", "cheap", "full"):
    sys.exit("Set the mode, e.g.: RUN_MODE=full python scripts/work_targets.py")

import pandas as pd
from sqlalchemy import func, select

from placecom import peer_recruiters as peers
from placecom import pipeline
from placecom.activity import Run
from placecom.agents import alumni_finder
from placecom.budget import BudgetExceeded
from placecom.clients import get_crustdata
from placecom.db import alumni, companies, contacts, engine, outreach

pd.set_option("display.width", 240)
pd.set_option("display.max_colwidth", 80)

# "lapsed": came for earlier batches but not recently. "new": never came.
TARGETS = {
    "genpact.com": "lapsed", "cognizant.com": "lapsed", "pwc.com": "lapsed",
    "ey.com": "lapsed", "hsbc.com": "lapsed", "mckinsey.com": "new",
    "icicibank.com": "new", "axisbank.com": "new", "persistent.com": "new",
    "rpggroup.com": "new",
}
BATCH_LINKS = ROOT / "data" / "batch_links.csv"
HIRING_TITLES = ["campus", "university relations", "talent acquisition", "recruitment",
                 "human resources"]
SENIORITIES = ["head", "director", "vp", "manager", "senior"]

BATCH_FACTS = (
    "Placements for Batch 39 are open now. The batch has 44 professionals with between three "
    "and ten years of work experience, across technology, banking and financial services, "
    "audit and consulting, supply chain and operations, and consumer businesses. They are "
    "well suited to manager and senior-associate roles.")
ASKS = (
    "Two requests:\n"
    "1. If your teams are hiring experienced managers this season, could we share profiles "
    "or set up a short call?\n"
    "2. Could MDI's PGDM-BM be included in {company}'s campus calendar for next year's "
    "experienced hiring?")
SIGN_OFF = ("I have attached our placement brochure. Happy to work around your schedule.\n\n"
            "Best regards,\n[Your name]\nExecutive Placement Committee, MDI Gurgaon\n"
            "executiveplacements@mdi.ac.in")
HR_RECONNECT = (
    "MDI Gurgaon PGDM-BM: reconnecting for experienced hires",
    "Dear {first},\n\nI am writing from the Executive Placement Committee at MDI Gurgaon. "
    "{company} has hired from our PGDM-BM programme (formerly the National Management "
    "Programme) in earlier years, and we would very much like to renew that relationship.\n\n"
    + BATCH_FACTS + "\n\n" + ASKS + "\n\n" + SIGN_OFF)
HR_NEW = (
    "MDI Gurgaon PGDM-BM: experienced managers for {company}",
    "Dear {first},\n\nI am writing from the Executive Placement Committee at MDI Gurgaon "
    "(NIRF 2025 rank 9; AACSB, AMBA and EQUIS accredited). {company} recruits from the "
    "executive programmes at several leading IIMs, and we believe our PGDM-BM batch "
    "(formerly the National Management Programme) would be a strong fit.\n\n"
    + BATCH_FACTS + "\n\n" + ASKS + "\n\n" + SIGN_OFF)
ALUMNI_NOTE = (
    "Hi {first}, I'm on the executive placement committee for MDI Gurgaon's PGDM-BM Batch 39 "
    "(formerly NMP). Our placements are open and {company} is high on our list. Would you be "
    "open to a 10-minute chat, or could you point me to whoever handles experienced-manager "
    "hiring? Thank you!")

ap = argparse.ArgumentParser()
ap.add_argument("--alumni", action="store_true")
ap.add_argument("--contacts", action="store_true")
ap.add_argument("--draft", action="store_true")
ap.add_argument("--member")
ap.add_argument("--per-company", type=int, default=15, help="alumni to fetch per company")
ap.add_argument("--max-credits", type=float, default=20.0, help="Crustdata cap for --alumni")
ap.add_argument("--contacts-per-company", type=int, default=3)
args = ap.parse_args()


def load_targets():
    with engine.connect() as conn:
        rows = conn.execute(select(companies.c.company_id, companies.c.name,
                                   companies.c.domain)
                            .where(companies.c.domain.in_(list(TARGETS)))).all()
    found = {d: (int(cid), name) for cid, name, d in rows}
    return found, [d for d in TARGETS if d not in found]


def batch_links() -> dict:
    out = {}
    if BATCH_LINKS.exists():
        with open(BATCH_LINKS, newline="", encoding="utf-8-sig") as f:
            for r in csv.DictReader(f):
                d = (r.get("company_domain") or "").strip().lower()
                out.setdefault(d, []).append(
                    f"{(r.get('student') or '').strip()} ({(r.get('link') or '').strip()})")
    return out


def status(found) -> None:
    peer = peers.by_company()
    peer = {} if peer.empty else {r.company_key: r for r in peer.itertuples()}
    links = batch_links()
    ids = [cid for cid, _ in found.values()]

    def counts(table, *where):
        with engine.connect() as conn:
            return dict(conn.execute(select(table.c.company_id, func.count())
                                     .where(table.c.company_id.in_(ids), *where)
                                     .group_by(table.c.company_id)).all())

    al, hc = counts(alumni), counts(alumni, alumni.c.path_type == "hiring_contact")
    hr = counts(contacts, contacts.c.source == "apollo", contacts.c.email.isnot(None))
    out = counts(outreach)
    rows = []
    for d, (cid, name) in found.items():
        p = peer.get(peers.company_key(name))
        rows.append({
            "company": name,
            "relationship": "came before" if TARGETS[d] == "lapsed" else "new",
            "peer programmes": int(p.programmes) if p is not None else 0,
            "classes": p.seasons if p is not None else "",
            "MDI alumni": int(al.get(cid, 0)), "in hiring roles": int(hc.get(cid, 0)),
            "HR contacts": int(hr.get(cid, 0)),
            "batch links": "; ".join(links.get(d, [])) or "-",
            "outreach logged": int(out.get(cid, 0)),
        })
    print("\n" + pd.DataFrame(rows).to_string(index=False))


def find_alumni(found) -> None:
    ids = [cid for cid, _ in found.values()]
    print(f"Looking for MDI alumni now working at {len(ids)} companies, up to "
          f"{args.per_company} each. This finds alumni of any MDI programme.")
    print(f"Worst case about {len(ids) * args.per_company * 0.13:.0f} Crustdata credits; "
          f"this run stops at {args.max_credits}.")
    if input("Proceed? [y/N] ").strip().lower() != "y":
        sys.exit("Cancelled. Nothing spent.")
    run = Run("target_alumni", mode=MODE, credits=args.max_credits)
    try:
        result = alumni_finder.run(ids, "", client=get_crustdata(run.budget),
                                   per_company=args.per_company, credit_cap=args.max_credits)
        print(f"\nAlumni saved: {result['found']}. Credits used: {result['credits']}.")
        for e in result["errors"]:
            print("  error:", e)
    except BudgetExceeded as e:
        print(f"\nStopped at the credit cap: {e}")
    print("Status:", run.finish())
    print(f"{pipeline.import_alumni_as_contacts()} alumni added to the Pipeline contacts.")
    df = alumni_finder.report(ids)
    if not df.empty:
        print(df[["company", "full_name", "current_title", "path_type"]].to_string(index=False))


def rank(title: str) -> int:
    t = (title or "").lower()
    for i, words in enumerate((("campus", "university"), ("talent acquisition", "recruit"),
                               ("human resources", "hr ", "people"))):
        if any(w in t for w in words):
            return i
    return 9


def find_contacts(found) -> None:
    if MODE != "full":
        sys.exit("Finding contacts uses Apollo, which only runs with RUN_MODE=full.")
    from placecom.tools.apollo import Apollo, ApolloError
    client = Apollo()
    with engine.connect() as conn:
        seen = " ".join(n for (n,) in conn.execute(
            select(contacts.c.notes).where(contacts.c.source == "apollo")).all() if n)
    picks = []
    for d, (cid, name) in found.items():
        try:
            people = client.search_people(d, HIRING_TITLES, SENIORITIES, ["India"])
        except ApolloError as e:
            print(f"\n{name}: {e}")
            continue
        fresh = sorted((p for p in people if p.get("has_email")
                        and f"apollo:{p.get('id')}" not in seen),
                       key=lambda p: rank(p.get("title")))
        chosen = fresh[:args.contacts_per_company]
        print(f"\n{name}: {len(people)} found, {len(fresh)} new with an email on file.")
        for p in chosen:
            print(f"   {p.get('first_name', '')} {p.get('last_name_obfuscated', '')}: "
                  f"{p.get('title', '')}")
        picks += [(cid, name, p["id"]) for p in chosen]
    if not picks:
        sys.exit("\nNothing new to reveal.")
    print(f"\nRevealing these {len(picks)} work emails costs about {len(picks)} Apollo credits.")
    if input("Proceed? [y/N] ").strip().lower() != "y":
        sys.exit("Cancelled. The searches were free; nothing spent.")
    by_id = {pid: (cid, name) for cid, name, pid in picks}
    saved = 0
    for m in client.reveal(list(by_id)):
        cid, name = by_id.get(m.get("id"), (None, None))
        if cid is None or not m.get("name"):
            continue
        title = m.get("title") or ""
        kind = ("hr_leader" if re.search(r"\b(head|director|vp|vice president|chief|lead)\b",
                                         title, re.I) else "recruiter")
        pipeline.add_contact(cid, m["name"], title or None, kind, m.get("linkedin_url"),
                             m.get("email"), source="apollo",
                             notes=f"apollo:{m['id']} email {m.get('email_status') or 'unknown'}")
        saved += 1
        print(f"  {name}: {m['name']}, {title}, {m.get('email') or 'no email returned'}")
    print(f"\nSaved {saved} contacts. They show on the Pipeline page under each company.")


def draft(found) -> None:
    members = pipeline.member_list()
    hit = (members[members["name"].str.lower() == (args.member or "").strip().lower()]
           if not members.empty else members)
    if hit.empty:
        sys.exit('Pass your committee name, e.g. --member "Your Name". Add yourself first '
                 "with scripts/setup_members.py.")
    mid, n = int(hit.iloc[0]["member_id"]), 0
    for d, (cid, name) in found.items():
        for c in pipeline.contact_list(cid).itertuples():
            if not pipeline.existing_outreach(int(c.contact_id)).empty:
                continue
            first = (c.full_name or "there").split()[0]
            has_email = isinstance(c.email, str) and c.email.strip()
            if has_email and c.contact_type in ("recruiter", "hr_leader"):
                subject, body = HR_RECONNECT if TARGETS[d] == "lapsed" else HR_NEW
                subject, body = subject.format(company=name), body.format(first=first,
                                                                          company=name)
                channel = "email"
            elif c.contact_type in ("alumnus", "recruiter"):
                subject, body, channel = None, ALUMNI_NOTE.format(first=first, company=name), \
                    "linkedin"
            else:
                continue
            pipeline.log_outreach(cid, mid, int(c.contact_id), channel, subject, body, [],
                                  "drafted", "Review, attach the brochure and send",
                                  date.today())
            n += 1
    print(f"{n} drafts added to the Pipeline page's Outreach tab. Nothing has been sent.")


found, missing = load_targets()
if missing:
    print("Not tracked yet:", ", ".join(missing), "(run the add-companies step first).")
if not found:
    sys.exit()
if args.alumni:
    find_alumni(found)
if args.contacts:
    find_contacts(found)
if args.draft:
    draft(found)
status(found)