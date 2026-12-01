"""Shows where ranking time goes for one student. python scripts/profile_ranking.py [student_id]"""
import cProfile
import pstats
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from placecom import students
from placecom.agents import job_matcher, matcher

sid = sys.argv[1] if len(sys.argv) > 1 else students.listing()["student_id"].iloc[0]
prof = students.get(sid)["profile"]


def once():
    co = matcher.rank(prof, student_id=sid)
    job_matcher.rank(prof, dict(zip(co["company_id"].astype(int), co["score"])), student_id=sid)


once()   # warm the shared data first, as a running app would have it
pr = cProfile.Profile()
pr.enable()
once()
pr.disable()
stats = pstats.Stats(pr)
print(f"\n===== {sid}: by total time, including everything each function calls =====")
stats.sort_stats("cumulative").print_stats(25)
print("\n===== by time spent inside each function itself =====")
stats.sort_stats("tottime").print_stats(15)
