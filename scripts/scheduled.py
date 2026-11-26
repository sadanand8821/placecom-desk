"""Scheduled company pipeline, called by launchd.
hourly: count hiring, detect changes, re-rank affected students. Costs nothing.
daily:  the same, plus company discovery and listing fetches where hiring rose."""
import logging
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ["RUN_MODE"] = "full"   # real database and clients, with the caps below

KIND = sys.argv[1] if len(sys.argv) > 1 else "hourly"
if KIND not in ("hourly", "daily"):
    sys.exit("Use: scheduled.py hourly | daily")

SETTINGS = {
    "hourly": {"discover": False, "fetch": False, "max_students": 15, "wait_minutes": 0,
               "limits": {"llm_calls": 0, "tokens": 0, "credits": 0.0, "steps": 100}},
    "daily": {"discover": True, "fetch": True, "max_students": 44, "wait_minutes": 20,
              "limits": {"llm_calls": 0, "tokens": 0, "credits": 3.0, "steps": 250}},
}
cfg = SETTINGS[KIND]

(ROOT / "logs").mkdir(exist_ok=True)
logging.basicConfig(level=logging.INFO, format="%(asctime)s  %(levelname)s  %(message)s",
                    handlers=[logging.FileHandler(ROOT / "logs" / "scheduled.log"),
                              logging.StreamHandler()])
logging.getLogger("httpx").setLevel(logging.WARNING)
log = logging.getLogger(KIND)

LOCK = ROOT / "data" / "scheduled.lock"


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def acquire() -> bool:
    deadline = time.time() + cfg["wait_minutes"] * 60
    while True:
        try:
            fd = os.open(LOCK, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            os.write(fd, str(os.getpid()).encode())
            os.close(fd)
            return True
        except FileExistsError:
            try:
                pid = int(LOCK.read_text().strip() or 0)
                stale = (not _alive(pid)) or time.time() - LOCK.stat().st_mtime > 7200
            except (ValueError, FileNotFoundError):
                stale = True
            if stale:
                LOCK.unlink(missing_ok=True)
                continue
            if time.time() >= deadline:
                return False
            time.sleep(30)


def main() -> None:
    from placecom import runlog
    from placecom.activity import Run
    from placecom.budget import BudgetExceeded
    from placecom.clients import get_crustdata, get_llm
    from placecom.config import SIGNALS_BASELINE
    from placecom.db import init_db, load_seed
    from placecom.graphs.company import build_company_graph

    init_db()
    load_seed(ROOT / "data" / "companies_seed.csv")
    with runlog.record(f"pipeline_{KIND}") as out:
        run = Run(f"scheduled_{KIND}", mode="full", **cfg["limits"])
        graph = build_company_graph(run, get_llm(run.budget), get_crustdata(run.budget))
        final = {}
        try:
            final = graph.invoke({"baseline": SIGNALS_BASELINE,
                                  "allow_fetch": cfg["fetch"],
                                  "allow_discovery": cfg["discover"],
                                  "max_students": cfg["max_students"]})
        except BudgetExceeded as e:
            log.warning("Stopped at a cap: %s", e)
        except Exception:
            log.exception("Pipeline failed.")
            run.finish()
            raise
        status = run.finish()
        rising = [s for s in final.get("signals", [])
                  if s["kind"] in ("surge", "started_hiring")]
        summary = (f"{status}; {len(rising)} rising; "
                   f"re-ranked {len(final.get('reranked', []))}; {run.budget.summary()}")
        out.update({"cells_failed": 0 if status == "ok" else 1,
                    "credits": run.budget.used["credits"], "detail": summary})
        log.info("Finished: %s", summary)


if __name__ == "__main__":
    log.info("--- %s run starting ---", KIND)
    if not acquire():
        log.info("Another scheduled run is in progress; skipping.")
        sys.exit(0)
    try:
        main()
    finally:
        LOCK.unlink(missing_ok=True)
