"""Matches students to their @mdi.ac.in addresses for sign-in.

  RUN_MODE=full python scripts/student_emails.py --seed      # guess everyone missing, show doubts
  RUN_MODE=full python scripts/student_emails.py --set 39BM04 pgbm26abhaya_p@mdi.ac.in
  RUN_MODE=full python scripts/student_emails.py --list
"""
import argparse
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

if os.environ.get("RUN_MODE") not in ("mock", "cheap", "full"):
    sys.exit("Set the mode, e.g.: RUN_MODE=full python scripts/student_emails.py --list")

import pandas as pd

from placecom import access

pd.set_option("display.width", 200)

ap = argparse.ArgumentParser()
ap.add_argument("--seed", action="store_true")
ap.add_argument("--set", nargs=2, metavar=("STUDENT_ID", "EMAIL"))
ap.add_argument("--list", action="store_true")
args = ap.parse_args()

if args.seed:
    report = access.seed()
    if not report:
        print("Every student already has an address.")
    for r in report:
        mark = "saved" if r["saved"] else "NOT SAVED"
        note = f"  <- check: {', '.join(r['doubts'])}" if r["doubts"] else ""
        print(f"  {r['student_id']:<20} {str(r['name']):<28} {r['email'] or '-':<36} {mark}{note}")
    print("\nCheck every line marked 'check' or 'NOT SAVED', and correct it with --set.")
if args.set:
    access.set_email(args.set[0], args.set[1])
    print(f"Saved {args.set[1]} for {args.set[0]}.")
if args.list or not (args.seed or args.set):
    df = access.listing()
    print(df[["student_id", "name", "email", "source"]].to_string(index=False)
          if not df.empty else "No student addresses yet. Run with --seed.")