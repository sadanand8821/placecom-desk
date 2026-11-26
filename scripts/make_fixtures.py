"""Builds the fake model's saved answers from a real student's data."""
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
if os.environ.get("RUN_MODE") == "mock":
    sys.exit("Run this without RUN_MODE=mock, so it reads the real database.")

from pydantic import ValidationError

from placecom import students
from placecom.agents.role_advisor import RoleSuggestions
from placecom.models import ConflictReport, Profile

SID = sys.argv[1] if len(sys.argv) > 1 else "39BM38"
OUT = ROOT / "data" / "fixtures" / "llm"
OUT.mkdir(parents=True, exist_ok=True)

rec = students.get(SID)
checked = [c["field"] for c in rec["conflicts"]] + [
    "total experience", "job dates", "education dates", "figures and claims"]
candidates = {
    Profile: rec["profile"],
    RoleSuggestions: {"roles": rec["role_detail"][:8]},
    ConflictReport: {"conflicts": rec["conflicts"], "checked": checked},
}
for schema, data in candidates.items():
    try:
        schema.model_validate(data)
    except ValidationError as e:
        print(f"  {schema.__name__}: skipped, does not fit the schema ({str(e)[:100]})")
        continue
    (OUT / f"{schema.__name__}.json").write_text(json.dumps(data, indent=2))
    print(f"  {schema.__name__}: written")
print("Anything skipped uses synthetic data in mock mode.")
