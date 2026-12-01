"""Scheduled jobs, called by launchd.
hourly:    count hiring, detect changes, re-rank affected students. Costs nothing.
daily:     the same, plus company discovery and listing fetches where hiring rose.
casecomps: search for case competitions, at most every two days, under a token cap."""
import logging
import os
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ["RUN_MODE"] = "full"

KIND = sys.argv[1] if len(sys.argv) > 1 else "hourly"
SETTINGS = {
    "hourly": {"graph": "company", "discover": False, "fetch": False, "max_students": 15,
               "wait_minutes": 0,
               "limits": {"llm_calls": 0, "tokens": 0, "credits": 0.0, "steps": 100}},
    "daily": {"graph": "company", "discover": True, "fetch": True, "max_students": 44,
              "wait_minutes": 20,
              "limits": {"llm_calls": 0, "tokens": 0, "credits": 3.0, "steps": 250}},
    "casecomps": {"graph": "casecomps", "every_hours": 44, "n_queries": 1, "verify": 2,
                  "wait_minutes": 20,
                  "limits": {"llm_calls": 6, "tokens": 75000, "credits": 0.0, "steps": 40}},
}
SETTINGS["programmes"] = {"graph": "programmes", "every_hours": 44, "n_queries": 1,
                          "verify": 2, "wait_minutes": 20,
                          "limits": {"llm_calls": 6, "tokens": 75000, "credits": 0.0,
                                     "steps": 40}}
SETTINGS["news"] = {"graph": "news", "batches": 4, "wait_minutes": 0,
                    "limits": {"llm_calls": 6, "tokens": 30000, "credits": 0.0, "steps": 20}}
SETTINGS["unstop"] = {"graph": "unstop", "wait_minutes": 0, "limits": {}}
SETTINGS["finder"] = {"graph": "finder", "wait_minutes": 20,
                      "limits": {"llm_calls": 0, "tokens": 0, "credits": 1.5, "steps": 10}}
SETTINGS["adzuna"] = {"graph": "adzuna", "wait_minutes": 0, "limits": {}}
SETTINGS["onboard"] = {"graph": "onboard", "wait_minutes": 10, "limits": {}}
SETTINGS["rerank"] = {"graph": "rerank", "wait_minutes": 20, "limits": {}}
SETTINGS["shortlist"] = {"graph": "shortlist", "wait_minutes": 20,
                         "limits": {"llm_calls": 0, "tokens": 0, "credits": 1.5, "steps": 60}}
for _k in ("news", "unstop", "adzuna", "casecomps", "programmes", "rerank"):
    SETTINGS[_k]["lock"] = False   # these don't use Crustdata, so they needn't queue
SETTINGS["finder"]["wait_minutes"] = 60
if KIND not in SETTINGS:
    sys.exit(f"Use: scheduled.py {' | '.join(SETTINGS)}")
cfg = SETTINGS[KIND]

(ROOT / "logs").mkdir(exist_ok=True)
logging.basicConfig(level=logging.INFO, format="%(asctime)s  %(levelname)s  %(message)s",
                    handlers=[logging.FileHandler(ROOT / "logs" / "scheduled.log"),
                              logging.StreamHandler()])
logging.getLogger("httpx").setLevel(logging.WARNING)
log = logging.getLogger(KIND)
LOCK = ROOT / "data" / "scheduled.lock"


def _alive(pid: int) -> bool:
    if os.name == "nt":   # on Windows, os.kill(pid, 0) would send Ctrl+C, not check
        import ctypes
        k32 = ctypes.windll.kernel32
        handle = k32.OpenProcess(0x1000, False, pid)
        if not handle:
            return False
        code = ctypes.c_ulong()
        k32.GetExitCodeProcess(handle, ctypes.byref(code))
        k32.CloseHandle(handle)
        return code.value == 259
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def acquire() -> bool:
    LOCK.parent.mkdir(exist_ok=True)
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


def run_company() -> None:
    from placecom import runlog
    from placecom.activity import Run
    from placecom.budget import BudgetExceeded
    from placecom.clients import get_crustdata, get_llm
    from placecom.config import SIGNALS_BASELINE
    from placecom.db import init_db, load_seed
    from placecom.graphs.company import build_company_graph

    init_db()
    seed = ROOT / "data" / "companies_seed.csv"
    if seed.exists():
        load_seed(seed)
    with runlog.record(f"pipeline_{KIND}") as out:
        run = Run(f"scheduled_{KIND}", mode="full", **cfg["limits"])
        graph = build_company_graph(run, get_llm(run.budget), get_crustdata(run.budget))
        final = {}
        try:
            final = graph.invoke({"baseline": SIGNALS_BASELINE, "allow_fetch": cfg["fetch"],
                                  "allow_discovery": cfg["discover"],
                                  "max_students": cfg["max_students"]})
        except BudgetExceeded as e:
            log.warning("Stopped at a cap: %s", e)
        except Exception:
            log.exception("Pipeline failed.")
            run.finish()
            raise
        status = run.finish()
        rising = [s for s in final.get("signals", []) if s["kind"] in ("surge", "started_hiring")]
        summary = (f"{status}; {len(rising)} rising; re-ranked {len(final.get('reranked', []))}; "
                   f"{run.budget.summary()}")
        out.update({"cells_failed": 0 if status == "ok" else 1,
                    "credits": run.budget.used["credits"], "detail": summary})
        log.info("Finished: %s", summary)


def run_casecomps() -> None:
    from sqlalchemy import select

    from placecom import runlog
    from placecom.activity import Run, agent_events
    from placecom.budget import BudgetExceeded
    from placecom.clients import get_llm
    from placecom.db import engine, init_db
    from placecom.graphs.casecomps import build_casecomp_graph

    init_db()
    since = datetime.now() - timedelta(hours=cfg["every_hours"])
    with engine.connect() as conn:
        recent = conn.execute(select(agent_events.c.id).where(
            agent_events.c.agent == "run", agent_events.c.event == "ok",
            agent_events.c.pipeline.in_(["casecomps", "scheduled_casecomps"]),
            agent_events.c.at >= since)).first()
    if recent:
        log.info("Case competitions were searched in the last %s hours; skipping.",
                 cfg["every_hours"])
        return
    with runlog.record("casecomps") as out:
        run = Run("scheduled_casecomps", mode="full", **cfg["limits"])
        final = {}
        try:
            final = build_casecomp_graph(run, get_llm(run.budget)).invoke(
                {"n_queries": cfg["n_queries"], "verify_limit": cfg["verify"]})
        except BudgetExceeded as e:
            log.warning("Stopped at a cap: %s", e)
        except Exception:
            log.exception("Case competition search failed.")
            run.finish()
            raise
        status = run.finish()
        s = final.get("summary", {})
        summary = (f"{status}; {s.get('added', 0)} new, {s.get('updated', 0)} updated, "
                   f"{s.get('checked', 0)} checked; {run.budget.summary()}")
        out.update({"cells_failed": 0 if status == "ok" else 1, "credits": 0, "detail": summary})
        log.info("Finished: %s", summary)



def run_programmes() -> None:
    from sqlalchemy import select

    from placecom import programmes, runlog
    from placecom.activity import Run, agent_events
    from placecom.agents import programme_scout
    from placecom.budget import BudgetExceeded
    from placecom.clients import get_llm
    from placecom.db import engine, init_db
    from placecom.graphs.scout import build_scout_graph

    init_db()
    since = datetime.now() - timedelta(hours=cfg["every_hours"])
    with engine.connect() as conn:
        recent = conn.execute(select(agent_events.c.id).where(
            agent_events.c.agent == "run", agent_events.c.event == "ok",
            agent_events.c.pipeline.in_(["programmes", "scheduled_programmes"]),
            agent_events.c.at >= since)).first()
    if recent:
        log.info("Programmes were searched in the last %s hours; skipping.", cfg["every_hours"])
        return
    with runlog.record("programmes") as out:
        run = Run("scheduled_programmes", mode="full", **cfg["limits"])
        final = {}
        try:
            final = build_scout_graph(run, get_llm(run.budget), programme_scout, programmes,
                                      "programme").invoke(
                {"n_queries": cfg["n_queries"], "verify_limit": cfg["verify"]})
        except BudgetExceeded as e:
            log.warning("Stopped at a cap: %s", e)
        except Exception:
            log.exception("Programme search failed.")
            run.finish()
            raise
        status = run.finish()
        s = final.get("summary", {})
        summary = (f"{status}; {s.get('added', 0)} new, {s.get('updated', 0)} updated, "
                   f"{s.get('checked', 0)} checked; {run.budget.summary()}")
        out.update({"cells_failed": 0 if status == "ok" else 1, "credits": 0, "detail": summary})
        log.info("Finished: %s", summary)



def run_news() -> None:
    from placecom import news, runlog
    from placecom.activity import Run
    from placecom.budget import BudgetExceeded
    from placecom.clients import get_llm
    from placecom.db import init_db
    from placecom.graphs.news import build_news_graph

    init_db()
    with runlog.record("news") as out:
        run = Run("scheduled_news", mode="cheap", **cfg["limits"])
        final = {}
        try:
            final = build_news_graph(run, get_llm(run.budget)).invoke({"max_batches": cfg["batches"]})
        except BudgetExceeded as e:
            log.warning("Stopped at a cap: %s", e)
        except Exception:
            log.exception("News run failed.")
            run.finish()
            raise
        status = run.finish()
        summary = (f"{status}; {final.get('new', 0)} new headlines, {final.get('scored', 0)} "
                   f"sorted; {run.budget.summary()}")
        out.update({"cells_failed": 0 if status == "ok" else 1, "credits": 0, "detail": summary})
        log.info("Finished: %s", summary)



def run_unstop() -> None:
    from placecom import runlog
    from placecom.activity import Run
    from placecom.agents import unstop_reader
    from placecom.db import init_db

    init_db()
    with runlog.record("unstop") as out:
        run = Run("scheduled_unstop", mode="cheap", llm_calls=0, tokens=0, credits=0.0, steps=10)
        try:
            s = unstop_reader.run(run)
        except Exception:
            log.exception("Unstop read failed.")
            run.finish()
            raise
        status = run.finish()
        summary = (f"{status}; {s['kept']} business competitions read, {s['added']} new, "
                   f"{s['updated']} updated, {s['ppo']} with a PPO or PPI")
        out.update({"cells_failed": 0 if status == "ok" else 1, "credits": 0, "detail": summary})
        log.info("Finished: %s", summary)



def run_finder() -> None:
    from placecom import runlog
    from placecom.activity import Run
    from placecom.agents import programme_finder
    from placecom.clients import get_crustdata
    from placecom.db import init_db

    init_db()
    with runlog.record("programme_finder") as out:
        run = Run("scheduled_programme_finder", mode="full", **cfg["limits"])
        try:
            s = programme_finder.run(run, get_crustdata(run.budget))
        except Exception:
            log.exception("Programme finder failed.")
            run.finish()
            raise
        status = run.finish()
        summary = (f"{status}; {s['found']} programmes posted, {s['added']} new, "
                   f"{s['updated']} updated, {s['closed']} closed; {run.budget.summary()}")
        out.update({"cells_failed": 0 if status == "ok" else 1,
                    "credits": run.budget.used["credits"], "detail": summary})
        log.info("Finished: %s", summary)



def run_adzuna() -> None:
    from placecom import runlog
    from placecom.activity import Run
    from placecom.agents import adzuna_reader
    from placecom.db import init_db

    init_db()
    with runlog.record("adzuna") as out:
        run = Run("scheduled_adzuna", mode="cheap", llm_calls=0, tokens=0, credits=0.0, steps=10)
        try:
            s = adzuna_reader.run(run)
        except Exception:
            log.exception("Adzuna read failed.")
            run.finish()
            raise
        status = run.finish()
        summary = f"{status}; {s['jobs']} jobs, {s['added']} new, {s['closed']} closed"
        out.update({"cells_failed": 0 if status == "ok" else 1, "credits": 0, "detail": summary})
        log.info("Finished: %s", summary)



def run_onboard() -> None:
    from placecom import onboarding, runlog
    from placecom.activity import Run
    from placecom.clients import get_crustdata, get_llm
    from placecom.db import init_db

    init_db()
    waiting = onboarding.pending()
    if not waiting:
        log.info("No new students to set up.")
        return
    with runlog.record("onboard") as out:
        done, failed = [], []
        for sid in waiting[:3]:
            run = Run("scheduled_onboarding", mode="full", llm_calls=0, tokens=0,
                      credits=1.5, steps=40)
            try:
                onboarding.onboard(sid, run, get_llm(run.budget), get_crustdata(run.budget))
                done.append(sid)
            except Exception:
                log.exception("Onboarding failed for %s.", sid)
                failed.append(sid)
            finally:
                run.finish()
        summary = (f"set up {', '.join(done) or 'nobody'}"
                   + (f"; failed: {', '.join(failed)}" if failed else "")
                   + (f"; {len(waiting) - 3} still waiting" if len(waiting) > 3 else ""))
        out.update({"cells_failed": len(failed), "credits": 0, "detail": summary})
        log.info("Finished: %s", summary)


def run_rerank() -> None:
    from placecom import onboarding, runlog
    from placecom.activity import Run
    from placecom.clients import get_crustdata, get_llm
    from placecom.db import init_db

    init_db()
    with runlog.record("rerank") as out:
        run = Run("scheduled_rerank", mode="full", llm_calls=0, tokens=0, credits=0.0, steps=400)
        try:
            n = onboarding.rerank_all(run, get_llm(run.budget), get_crustdata(run.budget))
        except Exception:
            log.exception("Daily re-rank failed.")
            run.finish()
            raise
        status = run.finish()
        out.update({"cells_failed": 0 if status == "ok" else 1, "credits": 0,
                    "detail": f"{status}; saved rankings for {n} students"})
        log.info("Finished: saved rankings for %s students", n)


def run_shortlist() -> None:
    from placecom import runlog
    from placecom.activity import Run
    from placecom.agents import shortlist_fetcher
    from placecom.clients import get_crustdata
    from placecom.db import init_db

    init_db()
    limits = SETTINGS["shortlist"]["limits"]
    with runlog.record("shortlist_fetch") as out:
        run = Run("scheduled_shortlist", mode="full", **limits)
        try:
            s = shortlist_fetcher.run(get_crustdata(run.budget), credit_cap=limits["credits"])
        except Exception:
            log.exception("Shortlist fetch failed.")
            run.finish()
            raise
        status = run.finish()
        summary = (f"{status}; fetched {s['fetched']} of {s['planned']} shortlisted companies due, "
                   f"{s['added']} new roles, {s['closed']} closed"
                   + (f"; problems: {'; '.join(s['errors'])[:300]}" if s["errors"] else "")
                   + f"; {run.budget.summary()}")
        out.update({"cells_failed": 0 if status == "ok" and not s["errors"] else 1,
                    "credits": run.budget.used["credits"], "detail": summary})
        log.info("Finished: %s", summary)


if __name__ == "__main__":
    log.info("--- %s run starting ---", KIND)
    locked = cfg.get("lock", True)
    if locked and not acquire():
        log.info("Another scheduled run is in progress; skipping.")
        sys.exit(0)
    try:
        job = {"casecomps": run_casecomps, "programmes": run_programmes, "news": run_news,
         "unstop": run_unstop, "finder": run_finder, "adzuna": run_adzuna,
         "onboard": run_onboard, "rerank": run_rerank, "shortlist": run_shortlist}.get(
            cfg["graph"], run_company)
        try:
            job()
        except Exception as e:
            if "OperationalError" not in type(e).__name__ and "server closed" not in str(e):
                raise
            log.warning("The database connection dropped (%s); retrying once in 30 seconds.",
                        type(e).__name__)
            time.sleep(30)
            from placecom.db import engine
            engine.dispose()
            job()
        if KIND == "daily":
            try:
                run_shortlist()
            except Exception:
                log.exception("Shortlist fetch after the daily run failed.")
    finally:
        if locked:
            LOCK.unlink(missing_ok=True)
