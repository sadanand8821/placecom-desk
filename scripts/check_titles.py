"""Checks how many postings in India use a title, overall and within its domain. Free.

  python scripts/check_titles.py "Hospital Administrator" "Program Manager, Public Health"
  RUN_MODE=cheap python scripts/check_titles.py --student 39BM_prafful_gowda --suggest
  RUN_MODE=cheap python scripts/check_titles.py --student 39BM_prafful_gowda --suggest --save
"""
import argparse
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from placecom.agents import role_advisor
from placecom.tools.crustdata import Crustdata

ap = argparse.ArgumentParser()
ap.add_argument("titles", nargs="*")
ap.add_argument("--student")
ap.add_argument("--suggest", action="store_true", help="ask the model for alternatives")
ap.add_argument("--save", action="store_true", help="add suggestions with enough demand")
ap.add_argument("--min", type=int, default=5, help="postings needed to save a suggestion")
args = ap.parse_args()

cd = Crustdata()


def show(label: str, titles: list[str]) -> list[dict]:
    print(f"\n{label}")
    print(f"  {'overall':>8} {'in domain':>10}  title")
    rows = []
    for t in titles:
        d = role_advisor.title_demand(cd, t)
        rows.append(d)
        if not d["term"]:
            print(f"  {'-':>8} {'-':>10}  {t}   (too generic to search)")
            continue
        inside = d["domain_postings"] if d["domain"] else "-"
        searched = d["term"] + (f" + '{d['domain']}' in description" if d["domain"] else "")
        who = ", ".join(d["top_companies"][:3]) or "-"
        print(f"  {d['postings']:>8} {inside:>10}  {t}   (searched as '{searched}')   {who}")
    return rows


if args.titles:
    show("Postings in India, last 90 days:", args.titles)

if args.student:
    current = [r["title"] for r in role_advisor.get_roles(args.student)]
    show(f"{args.student}'s current titles:", current)

    if args.suggest:
        mode = os.environ.get("RUN_MODE")
        if mode not in ("mock", "cheap", "full"):
            sys.exit("Suggestions use the model. Run with RUN_MODE=cheap or RUN_MODE=full.")
        from placecom import students
        from placecom.activity import Run
        from placecom.clients import get_llm

        run = Run("titles", mode=mode)
        llm = get_llm(run.budget)
        with run.step("role_advisor", "student", args.student) as note:
            ideas = role_advisor.suggest(students.get(args.student)["profile"],
                                         llm=llm, existing=current)
            note["message"] = f"Suggested {len(ideas)} titles."
        checked = show("Suggested titles:", [i["title"] for i in ideas])
        run.finish()
        print("\nBudget:", run.budget.summary())

        keep = [i for i, d in zip(ideas, checked)
                if d["term"] and (role_advisor.demand(d) or 0) >= args.min]
        if args.save and keep:
            for i in keep:
                role_advisor.add_role(args.student, i["title"], i["readiness"], i["why"])
            print(f"Saved {len(keep)} titles with {args.min}+ postings in their domain: "
                  + ", ".join(i["title"] for i in keep))
        elif keep:
            print("Worth adding (add --save to keep them): "
                  + ", ".join(i["title"] for i in keep))
        else:
            print(f"No suggestion reached {args.min} postings within its domain.")
