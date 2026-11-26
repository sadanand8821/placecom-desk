import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
src, dst = ROOT / "data" / "placecom.db", ROOT / "data" / "placecom_mock.db"
if not src.exists():
    sys.exit(f"{src} not found.")
shutil.copy2(src, dst)
print(f"Mock database refreshed from the real one ({dst.stat().st_size // 1024} KB).")
