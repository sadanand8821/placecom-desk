"""Builds a profile for every student folder in data/students/, with Gemini by default.

  python scripts/import_students.py                   # every folder not yet imported
  python scripts/import_students.py 39BM38            # only folders matching this (rebuilds them)
  python scripts/import_students.py --provider groq   # use Groq instead of Gemini

Each student is saved as soon as their profile is built, so stopping half-way loses nothing:
run it again and it carries on with the rest. Gemini stops at the spend caps set in .env
(GEMINI_DAILY_USD, GEMINI_TOTAL_USD) or placecom/config.py."""
import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from placecom import students, usage
from placecom.agents import profile_agent
from placecom.config import GEMINI_CHAIN, GEMINI_DAILY_USD, GEMINI_TOTAL_USD
from placecom.db import init_db
from placecom.tools.llm import LLM

STUDENT_DIR = ROOT / "data" / "students"
DOC_TYPES = (".pdf", ".docx", ".txt", ".md")

ap = argparse.ArgumentParser()
ap.add_argument("only", nargs="?", help="part of a folder name, to import just those")
ap.add_argument("--provider", choices=["gemini", "groq"], default="gemini")
ap.add_argument("--rebuild", action="store_true",
                help="rebuild students already stored, with fresh profiles and roles")
ap.add_argument("--keep-roles", action="store_true",
                help="keep each student's existing target roles instead of new ones")
args = ap.parse_args()

init_db()

if students.import_legacy():
    print("Imported the existing profile.json as a student record.\n")

if not STUDENT_DIR.exists():
    STUDENT_DIR.mkdir(parents=True)
    sys.exit(f"Created {STUDENT_DIR}. Put one folder per student inside, named "
             "like 39BM38_sadanand_singh, each holding a resume and a one-pager.")

folders = sorted(f for f in STUDENT_DIR.iterdir() if f.is_dir())
if args.only:
    folders = [f for f in folders if args.only.lower() in f.name.lower()]
if not folders:
    sys.exit(f"No student folders found in {STUDENT_DIR}.")

listing = students.listing()
existing = set(listing["student_id"]) if not listing.empty else set()
print(f"{len(folders)} folders found. {len(existing)} students already stored.")

llm = LLM(chain=GEMINI_CHAIN) if args.provider == "gemini" else LLM()
if args.provider == "gemini":
    s = usage.gemini_spend()
    print(f"Gemini so far: ${s['today_usd']:.2f} today of ${GEMINI_DAILY_USD:.2f}, "
          f"${s['total_usd']:.2f} in total of ${GEMINI_TOTAL_USD:.2f}.")
print()


def spent(calls) -> float:
    return sum(usage.cost(c["model"], c["in"], c["out"]) for c in calls)


done = skipped = failed = 0
for folder in folders:
    roll, name = students.folder_to_identity(folder)
    if roll in existing and not (args.only or args.rebuild):
        print(f"  {roll}: already stored, skipping")
        skipped += 1
        continue

    docs = sorted(p for p in folder.iterdir() if p.suffix.lower() in DOC_TYPES)
    if len(docs) < 2:
        print(f"  {roll}: needs two documents, found {len(docs)}")
        failed += 1
        continue

    resume = next((d for d in docs if d.suffix.lower() == ".pdf"), docs[0])
    onepager = next((d for d in docs if d != resume), docs[1])
    before = len(llm.calls)
    try:
        result, meta = profile_agent.build(resume, onepager, llm=llm)
        kept = []
        if args.keep_roles:
            try:
                kept = students.get(roll)["role_detail"]
            except KeyError:
                pass
        if kept:
            meta["role_detail"] = kept   # kept on request
        students.save(roll, result.profile.model_dump(), meta,
                      [c.model_dump() for c in result.conflicts],
                      roll=roll, folder=str(folder))
        print(f"  {roll}: {result.profile.full_name}, "
              f"{result.profile.primary_function}, "
              f"{len(result.conflicts)} conflicts, "
              f"${spent(llm.calls[before:]):.3f}")
        for r in meta["role_detail"]:
            print(f"      {r.get('move', '-')}: {r['title']} ({r.get('readiness', '')})")
        done += 1
    except Exception as e:
        if "cap reached" in str(e):
            print(f"\n  Stopped before {roll}: {str(e).split('today. ', 1)[-1]}")
            print("  Everyone imported so far is saved. Run this again tomorrow, or raise "
                  "the cap in .env, and it carries on from here.")
            break
        print(f"  {roll}: failed, {type(e).__name__}: {e}")
        failed += 1

print(f"\nImported {done}, skipped {skipped}, failed {failed}.")
print(f"Tokens used: {llm.tokens_used()}, about ${spent(llm.calls):.2f}.")
if args.provider == "gemini":
    s = usage.gemini_spend()
    print(f"Gemini now: ${s['today_usd']:.2f} today, ${s['total_usd']:.2f} in total.")

table = students.listing()
if not table.empty:
    print(f"\n{len(table)} students stored:")
    print(table[["roll_number", "full_name", "primary_function",
                 "total_experience_months"]].to_string(index=False))