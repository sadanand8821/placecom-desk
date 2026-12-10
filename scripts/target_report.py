"""Prints the target-company picture the pages will show: priority and how winnable each
company is, the ways in (strongest first), hiring-moment alerts and the ranked next actions.
Reads stored data only: no model, no credits.

  RUN_MODE=full python scripts/target_report.py
  RUN_MODE=full python scripts/target_report.py --company cognizant.com
  RUN_MODE=full python scripts/target_report.py --import-links data/batch_links.csv --by "Name"
  RUN_MODE=full python scripts/target_report.py --links
"""
import argparse
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

MODE = os.environ.get("RUN_MODE")
if MODE not in ("mock", "cheap", "full"):
    sys.exit("Set the mode, e.g.: RUN_MODE=full python scripts/target_report.py")

import pandas as pd

from placecom import batch_links as bl
from placecom import targets

pd.set_option("display.width", 240)
pd.set_option("display.max_colwidth", 70)

ap = argparse.ArgumentParser()
ap.add_argument("--company", help="one company's domain, e.g. cognizant.com")
ap.add_argument("--import-links")
ap.add_argument("--by", default="manual")
ap.add_argument("--links", action="store_true")
args = ap.parse_args()

if args.import_links:
    counts, problems = bl.import_csv(args.import_links, args.by)
    print(f"Batch links: {counts['added']} added, {counts['updated']} updated.")
    for p in problems:
        print("  skipped", p)
if args.links or args.import_links:
    df = bl.listing()
    if df.empty:
        print("No batch links yet.")
    else:
        df["matched to a profile"] = df["student_id"].notna().map({True: "yes", False: "no"})
        df["agreed"] = df["consent"].map({1: "yes", 0: "no"})
        print(df[["company", "student_name", "link", "agreed", "matched to a profile"]]
              .to_string(index=False))
    if not args.company:
        sys.exit()

profile = targets.batch_profile()
print(f"\nBatch 39 experience used for the score: {profile['years']} years "
      f"({profile['source']}).")
for label, p in profile["peers"].items():
    print(f"  {label}: {p['years']} years, weight {p['weight']} ({p['source']})")
w = targets.PRIORITY_WEIGHTS
print(f"Priority = {int(w['winnable'] * 100)}% winnable + {int(w['warmth'] * 100)}% warmth "
      f"+ {int(w['demand'] * 100)}% demand.")

cos, briefs = targets.all_briefs()
if not briefs:
    sys.exit("None of the ten target companies is tracked yet.")
if args.company:
    briefs = {c: b for c, b in briefs.items() if b["domain"] == args.company.strip().lower()}
    if not briefs:
        sys.exit(f"{args.company} is not one of the ten.")

rows = []
for b in briefs.values():
    best = next((p for p in b["paths"] if p["tier"] <= 5), b["paths"][0])
    rows.append({"company": b["name"], "priority": b["priority"],
                 "winnable": b["parts"]["winnable"], "warmth": b["parts"]["warmth"],
                 "demand": b["parts"]["demand"], "relationship": b["relationship"],
                 "students": len(b["students"]), "alerts": len(b["alerts"]),
                 "best way in": f"{best['who']} ({best['tier_name']})",
                 "top action": b["actions"][0]["text"] if b["actions"] else "-"})
print("\nHighest priority first:")
print(pd.DataFrame(rows).to_string(index=False))

for b in briefs.values():
    p = b["parts"]
    print(f"\n=== {b['name']}: priority {b['priority']} (winnable {p['winnable']}, "
          f"warmth {p['warmth']}, demand {p['demand']}), {b['relationship']}")
    for g in b["programmes"]:
        print(f"  Why: {g['label']}, classes of {g['seasons']} "
              f"(experience weight {g['weight']}, recency {g['recency']})")
    if b["postings"] is not None:
        print(f"  Hiring: {targets.plural(b['postings'], 'posting')} in India in the last "
              "30 days.")
    for a in b["alerts"]:
        print(f"  Alert: {a['text']}")
    print("  Ways in:")
    for i, path in enumerate([x for x in b["paths"] if x["tier"] < 7][:8], 1):
        note = "" if path["kind"] != "batch" or path.get("consent") else "  (not yet agreed)"
        print(f"    {i}. {path['tier_name']}: {path['who']}, {path['detail']}{note}")
    print(f"  Students who could get roles here: {len(b['students'])}"
          + (": " + ", ".join(s["name"] for s in b["students"][:6]) if b["students"] else ""))
    matched = [r for r in b["roles"] if r["students"]]
    print(f"  Open roles: {len(b['roles'])}, of which {len(matched)} match students.")
    print("  Next actions:")
    for i, a in enumerate(b["actions"], 1):
        print(f"    {i}. [{a['level']}] {a['text']}. {a['why']}")