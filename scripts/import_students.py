"""Builds a profile for every student folder in data/students/."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from placecom import students
from placecom.agents import profile_agent
from placecom.db import init_db
from placecom.tools.llm import LLM

STUDENT_DIR = ROOT / "data" / "students"
DOC_TYPES = (".pdf", ".docx", ".txt", ".md")

init_db()

if students.import_legacy():
    print("Imported the existing profile.json as a student record.\n")

if not STUDENT_DIR.exists():
    STUDENT_DIR.mkdir(parents=True)
    sys.exit(f"Created {STUDENT_DIR}. Put one folder per student inside, named "
             "like 39BM38_sadanand_singh, each holding a resume and a one-pager.")

folders = sorted(f for f in STUDENT_DIR.iterdir() if f.is_dir())
only = sys.argv[1] if len(sys.argv) > 1 else None
if only:
    folders = [f for f in folders if only.lower() in f.name.lower()]
if not folders:
    sys.exit(f"No student folders found in {STUDENT_DIR}.")

existing = set(students.listing()["student_id"]) if not students.listing().empty else set()
print(f"{len(folders)} folders found. {len(existing)} students already stored.\n")

llm = LLM()
done = skipped = failed = 0
for folder in folders:
    roll, name = students.folder_to_identity(folder)
    if roll in existing and not only:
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
    try:
        result, meta = profile_agent.build(resume, onepager, llm=llm)
        try:
            kept = students.get(roll)["role_detail"]
        except KeyError:
            kept = []
        if kept:
            meta["role_detail"] = kept   # the student's own role choices win
        students.save(roll, result.profile.model_dump(), meta,
                      [c.model_dump() for c in result.conflicts],
                      roll=roll, folder=str(folder))
        print(f"  {roll}: {result.profile.full_name} — "
              f"{result.profile.primary_function}, "
              f"{len(result.conflicts)} conflicts")
        done += 1
    except Exception as e:
        print(f"  {roll}: failed — {type(e).__name__}: {e}")
        failed += 1

print(f"\nImported {done}, skipped {skipped}, failed {failed}.")
print(f"Tokens used: {llm.tokens_used()}")

table = students.listing()
if not table.empty:
    print(f"\n{len(table)} students stored:")
    print(table[["roll_number", "full_name", "primary_function",
                 "total_experience_months"]].to_string(index=False))