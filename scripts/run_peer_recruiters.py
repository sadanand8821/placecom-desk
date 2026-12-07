"""Finds which companies recruit from other top schools' one-year executive programmes, by
reading their placement reports directly, and which of them do not yet come to MDI for the NMP.

  RUN_MODE=full python scripts/run_peer_recruiters.py                   # read waiting reports, find links
  RUN_MODE=full python scripts/run_peer_recruiters.py --target "iimb-epgp 2025"
  RUN_MODE=full python scripts/run_peer_recruiters.py --target "iimb-epgp 2025" --link https://...
  RUN_MODE=full python scripts/run_peer_recruiters.py --links data/peer_links.csv --by "Name"
  RUN_MODE=full python scripts/run_peer_recruiters.py --report [--export]
  RUN_MODE=full python scripts/run_peer_recruiters.py --add data/peer_manual.csv --by "Name"

Downloading and reading reports costs no credits, only model tokens. Finding links uses web
search, which only works with RUN_MODE=full. --links reads a CSV with the columns
programme_key, season, url. --add reads a CSV with programme_key, season, company,
source_url, for reports that show recruiters only as logos."""
import argparse
import csv
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

MODE = os.environ.get("RUN_MODE")
if MODE not in ("mock", "cheap", "full"):
    sys.exit("Set the mode, e.g.: RUN_MODE=full python scripts/run_peer_recruiters.py")

import pandas as pd

from placecom import peer_recruiters as store
from placecom.activity import Run, feed
from placecom.agents import peer_reader as reader
from placecom.budget import BudgetExceeded
from placecom.clients import get_llm

pd.set_option("display.width", 240)
pd.set_option("display.max_colwidth", 90)

ap = argparse.ArgumentParser()
ap.add_argument("--target", help='a programme key and class, e.g. "iimb-epgp 2025"')
ap.add_argument("--link")
ap.add_argument("--links")
ap.add_argument("--add")
ap.add_argument("--by", default="manual")
ap.add_argument("--find", type=int, default=1, help="how many classes to search links for")
ap.add_argument("--read", type=int, default=3, help="how many waiting reports to read")
ap.add_argument("--max-tokens", type=int, default=120000)
ap.add_argument("--report", action="store_true")
ap.add_argument("--export", action="store_true")
args = ap.parse_args()


def pair(text: str) -> tuple[str, int]:
    key, season = store.target_of(text)
    if key is None or season is None or season not in store.seasons_for(key):
        sys.exit('Needs a programme key and a class, e.g. "iimb-epgp 2025". Keys: '
                 + ", ".join(store.PROGRAMMES) + f". Classes: {store.SEASONS}.")
    return key, season


def report() -> None:
    print("\nCompanies found per programme and class (0 = nothing yet, n/a = no class):")
    print(store.coverage().to_string())
    reps = store.reports()
    if not reps.empty:
        print("\nReport links:")
        print(reps.sort_values(["programme_key", "season"])[
            ["programme", "season", "status", "found", "kind", "url"]].to_string(index=False))
    df = store.by_company()
    if df.empty:
        print("\nNo recruiters stored yet.")
        return
    cols = ["company", "programmes", "schools", "seasons", "sources", "confirmed"]
    targets, have = df[~df["at_mdi_now"]], df[df["at_mdi_now"]]
    print(f"\n{len(df)} companies in all. Targets: the {len(targets)} that recruit at peer "
          "programmes but do not come to MDI for the NMP, broadest first.")
    print(targets.head(40)[cols].to_string(index=False))
    if len(targets) > 40:
        print(f"... and {len(targets) - 40} more. Use --export for the full list.")
    if not have.empty:
        print("\nAlready coming to MDI, and also at these peers:")
        print(have[cols].to_string(index=False))
    if args.export:
        out = ROOT / "data" / "peer_targets.csv"
        df.drop(columns=["company_key"]).to_csv(out, index=False)
        print(f"\nFull list written to {out}.")


seeded = store.add_seeds()
if seeded:
    print(f"Added {seeded} report links from the seed list.")

if args.link:
    if not args.target:
        sys.exit('--link needs --target, e.g. --target "iimb-epgp 2025".')
    key, season = pair(args.target)
    print("Link added." if store.add_link(key, season, args.link, args.by)
          else "Link not added: it is already there, or it is not a web address.")
if args.links:
    with open(args.links, newline="", encoding="utf-8-sig") as f:
        rows = list(csv.DictReader(f))
    n = 0
    for r in rows:
        try:
            season = int(str(r.get("season") or "").strip())
        except ValueError:
            season = None
        n += store.add_link((r.get("programme_key") or "").strip().lower(), season,
                            r.get("url") or "", args.by)
    print(f"{n} new links added from {args.links} ({len(rows)} rows).")
if args.add:
    with open(args.add, newline="", encoding="utf-8-sig") as f:
        rows = list(csv.DictReader(f))
    added, bad = store.add_manual(rows, args.by)
    print(f"Added {added} typed-in entries." + (f" Skipped: {', '.join(bad)}." if bad else ""))
    report()
    sys.exit()
if args.report:
    report()
    sys.exit()

target = pair(args.target) if args.target else None
run = Run("peer_recruiters", mode=MODE, tokens=args.max_tokens,
          llm_calls=args.find + args.read * reader.MAX_CHUNKS + 2)
print("Limits:", run.budget.limits)
llm = get_llm(run.budget)


def find(pairs) -> None:
    for key, season in pairs:
        with run.step("peer_finder", "target", f"{key} {season}") as note:
            if MODE != "full":
                note["message"] = "Finding links needs web search, which only runs in full mode."
                return
            _, urls = reader.find_links(llm, key, season)
            added = sum(store.add_link(key, season, u, "search") for u in urls)
            note["message"] = (f"{store.label(key)} class of {season}: {len(urls)} links "
                               f"found, {added} new.")


def read(limit, key=None, season=None) -> None:
    for rep in store.unread(limit, key, season):
        with run.step("peer_reader", "report", rep["id"]) as note:
            note["message"] = reader.read_one(llm, rep)


try:
    if target:
        has = store.reports()
        known = not has.empty and ((has["programme_key"] == target[0])
                                   & (has["season"] == target[1])).any()
        if not known and not args.link:
            find([target])
        read(args.read, *target)
    else:
        read(args.read)
        if args.find and not (args.link or args.links):
            find(store.needs_link(args.find))
except BudgetExceeded as e:
    print(f"\nStopped at a cap: {e}")
except Exception as e:
    print(f"\nFailed: {type(e).__name__}: {e}")
print("Status:", run.finish())
print("Budget:", run.budget.summary())
print()
print(feed(run_id=run.run_id)[["agent", "event", "message", "tokens"]].to_string(index=False))
report()