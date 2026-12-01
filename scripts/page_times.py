"""Summarises page timings. Use: python scripts/page_times.py [--today]"""
import sys
from datetime import date
from pathlib import Path

import pandas as pd

f = Path(__file__).resolve().parents[1] / "logs" / "page_times.csv"
if not f.exists():
    sys.exit("No timings yet. Open the app, click through the pages, then run this again.")
df = pd.read_csv(f)
if "--today" in sys.argv:
    df = df[df["at"].str.startswith(date.today().isoformat())]
if df.empty:
    sys.exit("No timings for that period.")
g = df.groupby("page")["seconds"]
out = pd.DataFrame({"times": g.size(), "median s": g.median(), "slowest 10% s": g.quantile(0.9),
                    "worst s": g.max()}).round(2).sort_values("median s", ascending=False)
print(out.to_string())
print("\nTargets: open a page in under 2 s, a click in under 1 s. Lines starting 'compute:' are "
      "ranking calculations inside those pages, timed only when they actually ran.")
