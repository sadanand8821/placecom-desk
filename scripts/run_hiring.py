import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from placecom.agents import hiring_monitor
from placecom.db import init_db, load_seed

init_db()
added, skipped = load_seed(ROOT / "data" / "companies_seed.csv")
print(f"Companies added: {added}. Awaiting review: {skipped}.")
print("Checking hiring. This takes about 8 minutes.\n")

result = hiring_monitor.run()
print(f"\nCells saved: {result['cells_done']}. Failed: {result['cells_failed']}.")
print(f"Rate-limit pauses: {result['rate_limited']}. Credits used: {result['credits']}.")
if result["stopped_early"]:
    print("Stopped early: credit cap reached.")
for name, family in result["failed_cells"][:10]:
    print(f"   still missing: {name} / {family}")

print("\nPostings in India, last 30 days (blank = check failed):")
print(hiring_monitor.report().to_string())