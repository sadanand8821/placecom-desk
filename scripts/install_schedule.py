"""Installs or removes the two scheduled jobs with launchd, using this environment's Python.
  python scripts/install_schedule.py           install or refresh both
  python scripts/install_schedule.py --remove  remove both"""
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
AGENTS = Path.home() / "Library" / "LaunchAgents"

JOBS = {
    "ai.placecom.hourly": ("hourly",
                           "<key>StartInterval</key><integer>3600</integer>"),
    "ai.placecom.daily": ("daily",
                          "<key>StartCalendarInterval</key><dict>"
                          "<key>Hour</key><integer>9</integer>"
                          "<key>Minute</key><integer>15</integer></dict>"),
    "ai.placecom.casecomps": ("casecomps",
                              "<key>StartCalendarInterval</key><dict>"
                              "<key>Hour</key><integer>10</integer>"
                              "<key>Minute</key><integer>15</integer></dict>"),
    "ai.placecom.programmes": ("programmes",
                               "<key>StartCalendarInterval</key><dict>"
                               "<key>Hour</key><integer>11</integer>"
                               "<key>Minute</key><integer>15</integer></dict>"),
    "ai.placecom.news": ("news", "<key>StartInterval</key><integer>10800</integer>"),
    "ai.placecom.unstop": ("unstop", "<key>StartInterval</key><integer>21600</integer>"),
    "ai.placecom.finder": ("finder", "<key>StartCalendarInterval</key><dict>"
                          "<key>Hour</key><integer>9</integer>"
                          "<key>Minute</key><integer>45</integer></dict>"),
    "ai.placecom.adzuna": ("adzuna", "<key>StartCalendarInterval</key><dict>"
                          "<key>Hour</key><integer>8</integer>"
                          "<key>Minute</key><integer>30</integer></dict>"),
    "ai.placecom.onboard": ("onboard", "<key>StartInterval</key><integer>3600</integer>"),
    "ai.placecom.rerank": ("rerank", "<key>StartCalendarInterval</key><dict>"
                          "<key>Hour</key><integer>7</integer>"
                          "<key>Minute</key><integer>0</integer></dict>"),
}

TEMPLATE = """<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>{label}</string>
  <key>ProgramArguments</key>
  <array><string>{python}</string><string>{script}</string><string>{kind}</string></array>
  <key>WorkingDirectory</key><string>{root}</string>
  {when}
  <key>RunAtLoad</key><false/>
  <key>StandardOutPath</key><string>{root}/logs/launchd_{kind}.out</string>
  <key>StandardErrorPath</key><string>{root}/logs/launchd_{kind}.err</string>
</dict>
</plist>
"""


def launchctl(*args):
    return subprocess.run(["launchctl", *args], capture_output=True, text=True)


remove = "--remove" in sys.argv
AGENTS.mkdir(parents=True, exist_ok=True)
(ROOT / "logs").mkdir(exist_ok=True)

for label, (kind, when) in JOBS.items():
    plist = AGENTS / f"{label}.plist"
    if plist.exists():
        launchctl("unload", str(plist))
    if remove:
        plist.unlink(missing_ok=True)
        print(f"removed {label}")
        continue
    plist.write_text(TEMPLATE.format(label=label, python=sys.executable,
                                     script=ROOT / "scripts" / "scheduled.py",
                                     kind=kind, root=ROOT, when=when))
    r = launchctl("load", str(plist))
    print(f"installed {label}" + (f"  ({r.stderr.strip()})" if r.stderr.strip() else ""))

print("\nLoaded jobs:")
for line in launchctl("list").stdout.splitlines():
    if "placecom" in line:
        print(" ", line)
