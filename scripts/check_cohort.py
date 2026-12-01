"""Saves, or compares, every student's readiness result, with timings.
python scripts/check_cohort.py            saves the current results
python scripts/check_cohort.py --compare  compares against the saved results"""
import pickle
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from placecom import cohort

OUT = ROOT / "data" / "cohort_check.pkl"
t0 = time.perf_counter()
df = cohort.evaluate_all()
t1 = time.perf_counter()
cohort.evaluate_all()
t2 = time.perf_counter()
print(f"evaluate_all: first {t1 - t0:.2f} s, again {t2 - t1:.2f} s, {len(df)} students")
cols = ["student_id", "status", "matching", "with_demand", "dead", "generic", "reasons",
        "top_company", "coordinator", "set_up", "conflicts"]
snap = df[cols].astype(str).sort_values("student_id").reset_index(drop=True)
if "--compare" in sys.argv:
    before = pickle.loads(OUT.read_bytes())
    if snap.equals(before):
        print("Readiness results: same for every student")
    else:
        print("Readiness results: DIFFERENT")
        print(before.compare(snap) if before.shape == snap.shape else before, snap, sep="\n")
else:
    OUT.write_bytes(pickle.dumps(snap))
    print("Saved.")
