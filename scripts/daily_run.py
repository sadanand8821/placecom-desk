"""Daily hiring refresh. Called by launchd. Logs to the database and to a file."""
import logging
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

LOG_DIR = ROOT / "logs"
LOG_DIR.mkdir(exist_ok=True)
logging.basicConfig(
    level=logging.INFO, format="%(asctime)s  %(levelname)s  %(message)s",
    handlers=[logging.FileHandler(LOG_DIR / "daily.log"), logging.StreamHandler()])
logging.getLogger("httpx").setLevel(logging.WARNING)
log = logging.getLogger("daily")

from placecom import runlog
from placecom.agents import hiring_monitor
from placecom.db import init_db, load_seed

log.info("--- daily run starting ---")
try:
    init_db()
    added, skipped = load_seed(ROOT / "data" / "companies_seed.csv")
    if added:
        log.info("Added %s companies from the seed file.", added)
    if skipped:
        log.info("%s seed rows still need review.", skipped)

    try:
        with runlog.record("hiring") as out:
            result = hiring_monitor.run()
            out.update(result)
    except hiring_monitor.AlreadyRunning as e:
        log.warning("Skipped: %s", e)
        sys.exit(0)

    log.info("Saved %s cells in %s requests, %s failed, %s rate-limit pauses, %s credits.",
             result["cells_done"], result["requests"], result["cells_failed"],
             result["rate_limited"], result["credits"])
    if result["detail"]:
        log.warning("Problems: %s", result["detail"])
except SystemExit:
    raise
except Exception:
    log.exception("Daily run failed.")
    sys.exit(1)
log.info("--- daily run finished ---")