"""Records how long dashboard pages and ranking calculations take, in logs/page_times.csv."""
from datetime import datetime
from pathlib import Path

TIMES = Path(__file__).resolve().parents[1] / "logs" / "page_times.csv"


def record(page: str, seconds: float, outcome: str, student: str = "") -> None:
    print(f"page timing: {page} {seconds:.2f} s ({outcome})", flush=True)
    try:
        TIMES.parent.mkdir(exist_ok=True)
        new = not TIMES.exists()
        with open(TIMES, "a", encoding="utf-8") as fh:
            if new:
                fh.write("at,page,student,seconds,outcome\n")
            fh.write(f"{datetime.now():%Y-%m-%d %H:%M:%S},{page.replace(',', ' ')},"
                     f"{student},{seconds:.3f},{outcome}\n")
    except OSError:
        pass   # timing must never break a page
