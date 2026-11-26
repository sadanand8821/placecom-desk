import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from placecom.agents import profile_agent

ME = ROOT / "data" / "me"
docs = sorted(p for p in ME.iterdir()
              if p.suffix.lower() in (".pdf", ".docx", ".txt", ".md")
              and p.name != "profile.json")
if len(docs) < 2:
    sys.exit(f"Put the resume and the one-pager in {ME}. Found: {[d.name for d in docs]}")

resume = next((d for d in docs if d.suffix.lower() == ".pdf"), docs[0])
onepager = next((d for d in docs if d != resume), docs[1])
print(f"Resume:    {resume.name}\nOne-pager: {onepager.name}\n")

result, meta = profile_agent.build(resume, onepager)
p = result.profile

print(f"\n{p.full_name} — {p.headline}")
print(f"Experience: {p.total_experience_months} months")
print(f"Function: {p.primary_function}  (also: {', '.join(p.secondary_functions) or 'none'})")
print(f"Industries: {', '.join(p.industries)}")

print(f"\nEducation ({len(p.education)}):")
for e in p.education:
    years = f"{e.start_year or '?'} to {e.end_year or '?'}"
    print(f"  {e.qualification}, {e.institution}  {years}"
          f"{'  [in progress]' if e.in_progress else ''}")

print(f"\nRoles ({len(p.roles)}):")
for r in p.roles:
    print(f"  {r.title}, {r.company}  {r.start} to {r.end or 'present'}")

print(f"\nAchievements ({len(p.achievements)}):")
for a in p.achievements:
    print(f"  {a}")

print(f"\nSkills ({len(p.skills)}):")
for s in p.skills:
    mark = " [UNVERIFIED]" if s.name in meta["unverified_skills"] else ""
    print(f"  {s.name} ({s.category}){mark}")

print("\nTarget roles:")
for r in meta["role_detail"]:
    print(f"  {r['title']}  [{r['readiness']}]")
    print(f"     {r['why']}")

print(f"\nFacts compared ({len(meta['checked'])}):")
for c in meta["checked"]:
    print(f"  {c}")

print(f"\nConflicts found ({len(result.conflicts)}):")
for c in result.conflicts:
    print(f"  {c.field}")
    print(f"     resume:    {c.resume_says}")
    print(f"     one-pager: {c.onepager_says}")
    print(f"     {c.note}")

print(f"\nContacts kept locally: {meta['contacts']}")
print(f"Tokens: {meta['tokens']}")

if input("\nSave this profile? [y/N] ").strip().lower() == "y":
    print("Saved to", profile_agent.save(result, meta))
else:
    print("Not saved.")