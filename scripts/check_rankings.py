"""Saves, or compares, every student's rankings and timings.
python scripts/check_rankings.py            saves the current results
python scripts/check_rankings.py --compare  compares against the saved results"""
import pickle
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from placecom import students
from placecom.agents import job_matcher, matcher

OUT = ROOT / "data" / "ranking_check.pkl"
results = {}
for sid in students.listing()["student_id"]:
    prof = students.get(sid)["profile"]
    t0 = time.perf_counter()
    co = matcher.rank(prof, student_id=sid)
    t1 = time.perf_counter()
    jobs = job_matcher.rank(prof, dict(zip(co["company_id"].astype(int), co["score"])),
                            student_id=sid)
    t2 = time.perf_counter()
    c = co[["company_id", "score"]].sort_values("company_id").reset_index(drop=True)
    j = (jobs[["job_id", "score", "raw_score"]].sort_values("job_id").reset_index(drop=True)
         if not jobs.empty else jobs)
    results[sid] = (c, j)
    print(f"{sid}: companies {t1 - t0:.2f} s, roles {t2 - t1:.2f} s "
          f"({len(co)} companies, {len(jobs)} roles)")

if "--compare" in sys.argv:
    before = pickle.loads(OUT.read_bytes())
    for sid, (c, j) in results.items():
        if sid not in before:
            print(f"{sid}: nothing saved to compare with")
            continue
        bc, bj = before[sid]
        print(f"{sid}: companies {'same' if c.equals(bc) else 'DIFFERENT'}, "
              f"roles {'same' if j.equals(bj) else 'DIFFERENT'}")
else:
    OUT.write_bytes(pickle.dumps(results))
    print("Saved. Now apply the patch and run with --compare.")
